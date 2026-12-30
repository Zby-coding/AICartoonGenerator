"""Create, verify, restore and list complete backups."""
from contextlib import ExitStack
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory, mkdtemp
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4
from zipfile import is_zipfile

from . import archive, backup_format as fmt, delivery
from .backup_format import BackupError

_STORAGE_METADATA = (".index.lock", fmt.INDEX_NAME)

_PRIVATE_DIRECTORIES = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
trap { [Console]::Write($raw); exit 1 }
$user = [Security.Principal.WindowsIdentity]::GetCurrent().User
$sid = [Security.Principal.SecurityIdentifier]
$modify = [Security.AccessControl.FileSystemRights]::Modify
$create = $env:MANAI_PRIVATE_CREATE -eq '1'
$fresh = $env:MANAI_PRIVATE_FRESH -eq '1'
foreach ($raw in ($env:MANAI_PRIVATE_DIRS -split "`n")) {
    if (!$raw) { continue }
    $dir = [IO.DirectoryInfo]::new($raw)
    if ($fresh -or !$dir.Exists) {
        if (!$dir.Exists -and !$create) { throw 'Missing directory' }
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetOwner($user)
        $acl.SetAccessRuleProtection($true, $false)
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $user, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
        if ($fresh) {
            if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected link' }
            $dir.SetAccessControl($acl)
        } else {
            $dir.Create($acl)
        }
    }
    $acl = $dir.GetAccessControl()
    if ($acl.GetOwner($sid) -ne $user) { throw 'Unexpected owner' }
    $inherit = $false
    foreach ($rule in $acl.GetAccessRules($true, $true, $sid)) {
        if ($rule.AccessControlType -eq 'Allow') {
            if ($rule.IdentityReference -ne $user) { throw 'Unexpected access' }
            if ($rule.InheritanceFlags -eq 3 -and $rule.PropagationFlags -eq 0 -and
                ($rule.FileSystemRights -band $modify) -eq $modify) { $inherit = $true }
        }
    }
    if (!$inherit) { throw 'Missing inherited access' }
}
"""

_PROHIBITED_SUFFIXES = {".safetensors", ".ckpt", ".pth", ".pt", ".gguf", ".onnx", ".h5",
                        ".keras", ".weights", ".tflite", ".bin", ".dll", ".exe", ".pyd", ".so", ".dylib"}
_PROHIBITED_NAMES = {"cookies", "signons.sqlite", "logins.json", "logins-backup.json",
                     "key4.db", "local state", "flax_model.msgpack", "sessionstore.jsonlz4"}


def _prohibited(name):
    filename = name.rsplit("/", 1)[-1].lower()
    return (Path(filename).suffix in _PROHIBITED_SUFFIXES
            or ".ckpt." in filename
            or re.search(r"\.data-[0-9]+-of-[0-9]+$", filename) is not None
            or ".so." in filename
            or filename.startswith(("login data", "cookies-", "cookies.sqlite", "signons.sqlite", "libpython"))
            or filename in _PROHIBITED_NAMES)


def _check_history(root):
    result = subprocess.run(
        ["git", "-c", "core.quotePath=false", "log", "--no-renames", "--root", "-m",
         "--format=", "--name-only", "-z", "HEAD"],
        cwd=root, capture_output=True, text=True, encoding="utf8", errors="replace")
    if result.returncode:
        raise BackupError(f"无法检查 Git 历史 {root}: {result.stderr.strip()}")
    for path in result.stdout.split("\0"):
        if path and _prohibited(path):
            raise BackupError(f"Git 历史包含禁止入库的模型权重、运行库或浏览器凭据 {path}")


def _private_directories(paths, *, create=False, fresh=False):
    paths = [Path(path) for path in paths]
    for path in paths:
        if fmt._is_reparse(path):
            raise BackupError(f"存储目录不能是符号链接或联接 {path}")
    if os.name == "nt":
        env = {**os.environ, "MANAI_PRIVATE_DIRS": "\n".join(str(path) for path in paths),
               "MANAI_PRIVATE_CREATE": "1" if create else "0",
               "MANAI_PRIVATE_FRESH": "1" if fresh else "0"}
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PRIVATE_DIRECTORIES],
            env=env, capture_output=True)
        if result.returncode:
            failed = result.stdout.decode("utf8", errors="replace") or paths[0]
            raise BackupError(f"无法创建或验证目录权限，仅允许当前用户访问 {failed}")
    else:
        for path in paths:
            if create:
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not path.is_dir():
                raise BackupError(f"目录不存在 {path}")
            info = path.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise BackupError(f"目录权限必须仅允许当前用户访问 {path}")


def _version_directories(root):
    if not root.is_dir():
        return [root]
    found = [root]
    stack = [root]
    while stack:
        current = stack.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    path = Path(entry.path)
                    found.append(path)
                    if not fmt._is_reparse(path):
                        stack.append(path)
    return found


def _git(root, *args, env=None):
    result = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True,
                            text=True, encoding="utf8", errors="replace")
    if result.returncode:
        raise BackupError(f"git {args[0]} 失败 {root}: {result.stderr.strip()}")
    return result.stdout.strip()


def _clean_head(root):
    if _git(root, "status", "--porcelain", "--untracked-files=no"):
        raise BackupError(f"已跟踪工作树有改动，请先提交 {root}")
    return _git(root, "rev-parse", "HEAD")


def _check_delivery(package, *, verify_hashes):
    paths = {p.relative_to(package).as_posix(): p for p in fmt._scan_tree(package)}
    for name, path in paths.items():
        if _prohibited(name):
            raise BackupError(f"交付包不能包含模型权重、运行库或浏览器凭据 delivery/{name}")
    manifest = fmt._read_json(package / "manifest.json", "delivery/manifest.json")
    if (not isinstance(manifest, dict) or manifest.get("version") != 1
            or not isinstance(manifest.get("files"), list) or manifest.get("missing")):
        raise BackupError("交付清单无效 delivery/manifest.json")
    expected = {name for name, path in paths.items() if path.name != "manifest.json"}
    for key in ("entry", "launcher"):
        if not isinstance(manifest.get(key), str) or manifest[key] not in expected:
            raise BackupError(f"交付清单缺少 {key} 文件 {manifest.get(key)}")
    if manifest["entry"] == manifest["launcher"]:
        raise BackupError("交付清单 entry 和 launcher 必须指向不同文件")
    for record in manifest["files"]:
        name = fmt._safe_path(record.get("path") if isinstance(record, dict) else None)
        if name not in expected:
            raise BackupError(f"交付文件缺失或重复 delivery/{name}")
        expected.remove(name)
        path = paths[name]
        if path.stat().st_size != record.get("size") or (
                verify_hashes and delivery.sha256(path) != record.get("sha256")):
            raise BackupError(f"交付文件大小或 SHA-256 不符 delivery/{name}")
    if expected:
        raise BackupError(f"交付清单未登记 delivery/{min(expected)}")


def _check_image_sources(root):
    art = root / "frontend/src/studio/art"
    for path in (*reversed(art.parents), art, *(art / f"{name}.png" for name in fmt.IMAGE_NAMES)):
        if fmt._is_reparse(path):
            raise BackupError(f"前端图路径不能是符号链接或联接 {path}")


def _smoke(stage, head):
    with TemporaryDirectory(dir=stage.parent) as temp:
        restored = Path(temp) / "restore"
        shutil.copytree(stage, restored, copy_function=shutil.copyfile)
        fmt.read_manifest(restored)
        jobs = SimpleNamespace(root=Path(temp), jobs={}, lock=Lock())
        try:
            with (restored / fmt.LIBRARY_FILE).open("rb") as stream:
                archive.restore(jobs, stream)
        except Exception as error:
            raise BackupError(f"无法恢复 {fmt.LIBRARY_FILE}: {error}") from error
        clone = Path(temp) / "repo"
        _git(temp, "clone", "--quiet", str(restored / fmt.CODE_FILE), str(clone))
        if _git(clone, "rev-parse", "HEAD") != head:
            raise BackupError(f"{fmt.CODE_FILE} 恢复提交不符")


def create(library: Path, package: Path, storage: Path, *, root=delivery.REPO) -> Path:
    head = _clean_head(root)
    if (_prohibited(library.name) or fmt._is_reparse(library) or not library.is_file()
            or _prohibited(library.resolve(strict=True).name)
            or library.stat().st_size > archive.MAX_ARCHIVE or not is_zipfile(library)):
        raise BackupError(f"项目库 ZIP 无效或超过 1 GiB {library}")
    if not package.is_dir():
        raise BackupError(f"交付目录不存在 {package}")
    resolved = storage.resolve()
    if resolved.is_relative_to(root.resolve()) or resolved.is_relative_to(package.resolve()):
        raise BackupError(f"独立存储必须位于仓库和交付目录之外 {storage}")
    for directory in (resolved, *resolved.parents):
        if fmt._present(directory / fmt.MANIFEST_NAME):
            raise BackupError(f"独立存储不能位于已有版本目录内 {directory}")
    _check_delivery(package, verify_hashes=False)
    _check_history(root)
    storage = storage.absolute()
    versions = storage / "versions"
    _private_directories([storage, versions], create=True)
    index = fmt.read_index(storage) if fmt._present(storage / fmt.INDEX_NAME) else fmt.new_index()
    for version in index["versions"]:
        _private_directories(_version_directories(versions / version), create=False)
    now = datetime.now(timezone.utc)
    version = now.strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex
    target = versions / version
    stage = Path(mkdtemp(dir=storage, prefix=".stage-"))
    try:
        _private_directories([stage], fresh=True)
        (stage / fmt.LIBRARY_FILE).parent.mkdir()
        shutil.copyfile(library, stage / fmt.LIBRARY_FILE)
        if delivery.sha256(library) != delivery.sha256(stage / fmt.LIBRARY_FILE):
            raise BackupError(f"项目库复制后 SHA-256 不符 {library}")
        shutil.copytree(package, stage / fmt.DELIVERY_DIR, copy_function=shutil.copyfile)
        if delivery.sha256(package / "manifest.json") != delivery.sha256(stage / fmt.DELIVERY_MANIFEST):
            raise BackupError(f"交付清单复制后 SHA-256 不符 {fmt.DELIVERY_MANIFEST}")
        _check_delivery(stage / fmt.DELIVERY_DIR, verify_hashes=True)
        bundle = stage / fmt.CODE_FILE
        bundle.parent.mkdir()
        _git(root, "bundle", "create", str(bundle), "HEAD")
        _git(root, "bundle", "verify", str(bundle))
        with TemporaryDirectory(dir=storage) as temp:
            _check_image_sources(root)
            env = delivery.build_manifest(Path(temp), root=root)
            commit = env["commit"]
            if commit["head"] != head or _clean_head(root) != head:
                raise BackupError("备份期间 HEAD 已改变")
            # P2.3 also counts untracked files. Only tracked changes block a backup.
            commit["dirty"] = False
            dest = stage / fmt.ENVIRONMENT_FILE
            dest.parent.mkdir()
            fmt._write_json(dest, env)
        _check_image_sources(root)
        for image in env["images"]:
            dest = stage / "frontend/art" / Path(image["path"]).name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / image["path"], dest)
            if delivery.sha256(dest) != image["sha256"]:
                raise BackupError(f"前端图 SHA-256 不符 {image['path']}")
        fmt.build_manifest(stage, version_id=version, created_at=now.isoformat(), commit=commit)
        fmt.read_manifest(stage)
        if os.name == "nt":
            _private_directories(_version_directories(stage)[1:], fresh=True)
        _smoke(stage, head)
        if _clean_head(root) != head:
            raise BackupError("恢复演练期间 HEAD 已改变")
        record = fmt.write_verification(stage, verified_at=datetime.now(timezone.utc).isoformat(),
                                        checks=list(fmt.REQUIRED_CHECKS))
        updated = fmt.promote_success(index, version, record)
        stage.rename(target)
        try:
            fmt.write_index(storage, updated)
        except Exception:
            # Lock release can fail after replacement, even after another writer advances current.
            if not fmt._present(storage / fmt.INDEX_NAME) or version not in fmt.read_index(storage)["versions"]:
                target.rename(stage)
                raise
        return target
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def _check_file(root, name, record):
    path = root / name
    with fmt._file_errors(name):
        if type(record.get("size")) is not int or path.stat().st_size != record["size"]:
            raise BackupError(f"{name} 大小不一致")
        if delivery.sha256(path) != record.get("sha256"):
            raise BackupError(f"{name} SHA-256 不一致")


def _check_environment(root):
    label = fmt.ENVIRONMENT_FILE
    env = fmt._read_json(root / label, label)
    if (not isinstance(env, dict) or type(env.get("version")) is not int or env["version"] != 1
            or not isinstance(env.get("commit"), dict)
            or not isinstance(env["commit"].get("head"), str)
            or not fmt.COMMIT_RE.fullmatch(env["commit"]["head"])
            or not isinstance(env.get("images"), list)):
        raise BackupError(f"{label} 格式或提交不符")
    remaining = set(fmt.IMAGE_NAMES)
    for image in env["images"]:
        name = image.get("name") if isinstance(image, dict) else None
        if (not isinstance(name, str) or name not in remaining or image.get("exists") is not True
                or image.get("path") != f"frontend/src/studio/art/{name}.png"):
            raise BackupError(f"{label} 图片记录无效 {name}")
        remaining.remove(name)
        _check_file(root, f"frontend/art/{name}.png", image)
    if remaining:
        raise BackupError(f"{label} 缺少图片 {min(remaining)}")
    return env["commit"]["head"]


def _recovery_git(root, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), os.curdir))
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=os.devnull)
    return _git(root, *args, env=env)


def _check_head(repo, head):
    try:
        actual = _recovery_git(repo, "rev-parse", "--verify", "HEAD")
        expected = _recovery_git(repo, "rev-parse", "--verify", f"{head}^{{commit}}")
    except BackupError as error:
        raise BackupError(f"{fmt.CODE_FILE} 无法解析提交 {head}: {error}") from error
    if len(actual) != 40 or actual != expected or not expected.startswith(head.lower()):
        raise BackupError(f"{fmt.CODE_FILE} 恢复提交不符 {actual} != {expected}")


def _clone(bundle, repo):
    if bundle.is_relative_to(repo.parent):
        bundle = bundle.relative_to(repo.parent)
    try:
        _recovery_git(repo.parent, "clone", "--quiet", "--origin", "origin", str(bundle), repo.name)
    except BackupError as error:
        raise BackupError(f"{fmt.CODE_FILE} 克隆失败: {error}") from error


def _version_storage(directory, *, require_marker=True):
    if directory.parent.name.casefold() != "versions":
        return None
    storage = directory.parent.parent
    if not require_marker or any(fmt._present(storage / name) for name in _STORAGE_METADATA):
        return storage
    return None


def _verification_temp(root, excluded=()):
    # gettempdir() probes candidates with a file before returning a path.
    source = root.resolve()
    storage = _version_storage(source)
    excluded = tuple(Path(path).resolve() for path in excluded)
    default = Path.home() / "AppData/Local/Temp" if os.name == "nt" else Path("/tmp")
    for candidate in (os.getenv("TMPDIR"), os.getenv("TEMP"), os.getenv("TMP"), default):
        if not candidate:
            continue
        try:
            directory = Path(candidate).resolve()
            if (not directory.is_dir() or (storage and directory.is_relative_to(storage))
                    or any(directory.is_relative_to(path) for path in excluded)
                    or _backup_version_ancestor(directory, source) is not None):
                continue
            return TemporaryDirectory(dir=directory)
        except (OSError, BackupError):
            continue
    raise BackupError("备份存储外没有可用的系统临时目录")


def _verify(root: Path, *, excluded=()) -> dict:
    root = root.absolute()
    try:
        manifest = fmt.validate_version(root)
    except BackupError as error:
        # Only retrace validation on failure to identify which metadata file failed.
        try:
            manifest = fmt.read_manifest(root)
        except BackupError:
            raise BackupError(f"{fmt.MANIFEST_NAME}: {error}") from error
        name = (fmt.VERIFICATION_NAME if root.name == manifest["version"] and not manifest["commit"]["dirty"]
                else fmt.MANIFEST_NAME)
        raise BackupError(f"{name}: {error}") from error
    head = manifest["commit"]["head"]
    try:
        _check_delivery(root / fmt.DELIVERY_DIR, verify_hashes=True)
    except BackupError as error:
        raise BackupError(f"{fmt.DELIVERY_MANIFEST}: {error}") from error
    environment_head = _check_environment(root)
    with _verification_temp(root, excluded) as temp:
        work = Path(temp)
        jobs = SimpleNamespace(root=work / "jobs", jobs={}, lock=Lock())
        jobs.root.mkdir()
        try:
            with (root / fmt.LIBRARY_FILE).open("rb") as stream:
                archive.restore(jobs, stream)
        except Exception as error:
            raise BackupError(f"{fmt.LIBRARY_FILE} 恢复失败: {error}") from error
        bundle = root / fmt.CODE_FILE
        # Verify prerequisites against an empty repository, independent of the caller's Git history.
        _recovery_git(work, "init", "--quiet", "--bare")
        try:
            _recovery_git(work, "bundle", "verify", str(bundle))
        except BackupError as error:
            raise BackupError(f"{fmt.CODE_FILE} 校验失败: {error}") from error
        _clone(bundle, work / "repo")
        _check_head(work / "repo", head)
        if environment_head != head:
            try:
                _check_head(work / "repo", environment_head)
            except BackupError as error:
                raise BackupError(f"{fmt.ENVIRONMENT_FILE} 提交不符: {error}") from error
    return manifest


def verify(root: Path) -> dict:
    return _verify(root)


def _check_restored(directory, manifest, directories=()):
    for name in directories:
        path = directory / name
        if fmt._is_reparse(path) or not path.is_dir():
            raise BackupError(f"恢复目录缺失 {name}")
    for record in manifest["files"]:
        _check_file(directory, record["path"], record)
    _check_head(directory / "repo", manifest["commit"]["head"])


def _restore_layout(root, stage):
    directories = []
    for current, _, _ in os.walk(root):
        relative = Path(current).relative_to(root)
        if relative == Path("."):
            continue
        (stage / relative).mkdir(parents=True, exist_ok=True)
        directories.append(relative.as_posix())
    return tuple(directories)


def _empty_target(out):
    exists = out.exists()
    if fmt._is_reparse(out) or (exists and (not out.is_dir() or any(out.iterdir()))):
        raise BackupError(f"恢复目标必须是不存在的路径或普通空目录 {out}")
    if not exists:
        return False, None
    return True, _directory_identity(out)


def _directory_identity(out):
    info = out.lstat()
    return info.st_dev, info.st_ino


def _restore_tree(path):
    info = path.lstat()
    children = None
    if stat.S_ISDIR(info.st_mode) and not fmt._is_reparse(path):
        children = {child.name: _restore_tree(child) for child in path.iterdir()}
    return info.st_dev, info.st_ino, children


def _windows_final_path(value):
    if value.startswith("\\\\?\\UNC\\"):
        return "\\\\" + value[8:]
    if value.startswith("\\\\?\\") and re.match(r"[A-Za-z]:\\", value[4:]):
        return value[4:]
    return value


class _DirectoryAnchor:
    """Keep rollback attached to a directory even when its path is replaced."""

    def __init__(self, path, *, allow_rename=False, delete=False):
        path = Path(path) if delete or os.name != "nt" else Path(path).resolve()
        self._path = path
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateFileW.argtypes = [
                wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
            ]
            kernel32.CreateFileW.restype = wintypes.HANDLE
            kernel32.GetFinalPathNameByHandleW.argtypes = [
                wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
            ]
            kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            # Read access plus sharing without DELETE pins an existing destination.
            handle = kernel32.CreateFileW(
                str(path), 0x10080 if delete else 0x80100000, 7 if allow_rename else 3,
                None, 3, 0x02200000 if delete else 0x02000000, None)
            if handle == ctypes.c_void_p(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            self._ctypes = ctypes
            self._kernel32 = kernel32
            self._handle = handle
            self._fd = None
        else:
            self._handle = None
            self._fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))

    def location(self):
        if self._handle is not None:
            buffer = self._ctypes.create_unicode_buffer(32768)
            length = self._kernel32.GetFinalPathNameByHandleW(
                self._handle, buffer, len(buffer), 0)
            if not length:
                length = self._kernel32.GetFinalPathNameByHandleW(
                    self._handle, buffer, len(buffer), 1)
            if not length or length >= len(buffer):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            self._path = Path(_windows_final_path(buffer.value))
        else:
            for base in ("/proc/self/fd", "/dev/fd"):
                try:
                    value = os.readlink(f"{base}/{self._fd}")
                except OSError:
                    continue
                if not value.startswith(("/proc/", "/dev/fd/")):
                    self._path = Path(value)
                    break
        return self._path

    def identity(self):
        if self._fd is not None:
            info = os.fstat(self._fd)
        else:
            info = self.location().lstat()
        return info.st_dev, info.st_ino

    def close(self):
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None
        elif self._fd is not None:
            os.close(self._fd)
            self._fd = None


def _rename_exclusive(src_fd, src, dst_fd, dst):
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if hasattr(libc, "renameat2"):
        rename, flag = libc.renameat2, 1  # RENAME_NOREPLACE
    elif hasattr(libc, "renameatx_np"):
        rename, flag = libc.renameatx_np, 4  # RENAME_EXCL
    else:
        raise BackupError("文件系统不支持无覆盖恢复")
    if rename(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), flag):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), dst)


def _publish_entry(source, target, name):
    if os.name == "nt":
        return (source / name).rename(target.location() / name)
    _rename_exclusive(source._fd, name, target._fd, name)


def _publish_directory(stage, out, parent):
    if os.name == "nt":
        return stage.rename(out)
    _rename_exclusive(parent._fd, Path(stage.parent.name) / stage.name, parent._fd, out.name)


def _remove_entry(parent, name, tree, quarantine):
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        # Pin the exact object through both identity verification and disposition.
        entry = _DirectoryAnchor(parent / name, delete=True)
        try:
            fd = msvcrt.open_osfhandle(entry._handle, os.O_RDONLY)
            entry._handle = None  # fd now owns the handle
            try:
                info = os.fstat(fd)
                if (info.st_dev, info.st_ino) != tree[:2]:
                    return
                dispose = entry._kernel32.SetFileInformationByHandle
                dispose.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
                flags = wintypes.DWORD(0x11)  # FileDispositionInfoEx: delete, ignore read-only
                if not dispose(msvcrt.get_osfhandle(fd), 21, ctypes.byref(flags), ctypes.sizeof(flags)):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                os.close(fd)
        finally:
            entry.close()
        return

    # POSIX has no unlink-by-fd. Claim the name privately before checking its identity.
    slot = uuid4().hex
    _rename_exclusive(parent, name, quarantine, slot)
    try:
        info = os.stat(slot, dir_fd=quarantine, follow_symlinks=False)
        if (info.st_dev, info.st_ino) == tree[:2]:
            remove = os.unlink if tree[2] is None else os.rmdir
            remove(slot, dir_fd=quarantine)
            return
    except OSError:
        _rename_exclusive(quarantine, slot, parent, name)
        raise
    _rename_exclusive(quarantine, slot, parent, name)


def _unpublish_anchored(anchor, tree, quarantine, *, remove_self, parent=None, name=None):
    errors = []

    def clean(directory, key, recorded):
        try:
            path = directory / key if os.name == "nt" else key
            info = os.stat(path, dir_fd=None if os.name == "nt" else directory, follow_symlinks=False)
            if (info.st_dev, info.st_ino) != recorded[:2]:
                return
            if recorded[2] is not None:
                if os.name == "nt":
                    child = _DirectoryAnchor(path)
                    try:
                        if child.identity() != recorded[:2] or not sweep(path, recorded):
                            return
                    finally:
                        child.close()
                else:
                    fd = os.open(key, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                    try:
                        if not os.path.samestat(info, os.fstat(fd)) or not sweep(fd, recorded):
                            return
                    finally:
                        os.close(fd)
            _remove_entry(directory, key, recorded, quarantine)
        except FileNotFoundError:
            pass
        except (OSError, BackupError) as error:
            errors.append(f"{key}: {error}")

    def sweep(directory, recorded):
        for key, child in recorded[2].items():
            clean(directory, key, child)
        with os.scandir(directory) as entries:
            return next(entries, None) is None

    if os.name == "nt":
        location = anchor.location()
        if remove_self:
            clean(location.parent, location.name, tree)
        elif anchor.identity() == tree[:2]:
            sweep(location, tree)
    elif sweep(anchor._fd, tree) and remove_self:
        try:
            _remove_entry(parent._fd, name, tree, quarantine)
        except FileNotFoundError:
            pass
        except OSError as error:
            errors.append(f"{name}: {error}")
    if errors:
        raise BackupError("恢复目标回退失败 " + "；".join(errors))


def _backup_version_ancestor(out, source):
    if out.is_relative_to(source):
        return source
    for directory in (out, *out.parents):
        if _version_storage(directory) is not None:
            return directory
        if directory.name.lower().startswith(".stage-") and (
                directory.parent == source.parent.parent or (directory.parent / "versions").is_dir()):
            return directory
        manifest_path = directory / fmt.MANIFEST_NAME
        if not fmt._present(manifest_path):
            continue
        try:
            data = fmt._read_json(manifest_path, fmt.MANIFEST_NAME)
            fmt._fields(data, {"format", "version", "created_at", "commit", "inputs", "counts", "files"},
                        fmt.MANIFEST_NAME)
            fmt._format(data["format"], fmt.MANIFEST_NAME)
            if fmt._version_id(data["version"]) != directory.name:
                continue
            fmt._timestamp(data["created_at"], "创建时间")
            fmt._validate_commit(data["commit"])
            fmt._validate_inputs(data["inputs"])
        except BackupError:
            continue
        return directory
    return None


def _mount_points():
    try:
        with open("/proc/self/mountinfo", "rb") as mounts:
            return {re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)),
                           os.fsdecode(line.split(b" ", 5)[4])) for line in mounts}
    except FileNotFoundError:
        return set()


def restore(root: Path, out: Path) -> Path:
    manifest = _verify(root, excluded=(Path(out).resolve(),))
    existed, identity = _empty_target(out)
    out = out.resolve()
    source = root.resolve()
    storage = _version_storage(source, require_marker=False)
    if storage and any(out.is_relative_to(storage / name) for name in _STORAGE_METADATA):
        raise BackupError(f"恢复目标与存储索引或锁冲突 {out}")
    ancestor = _backup_version_ancestor(out, source)
    if ancestor is not None:
        raise BackupError(f"恢复目标不能位于备份版本目录内 {ancestor}")
    out.parent.mkdir(parents=True, exist_ok=True)
    anchors = ExitStack()
    try:
        with ExitStack() as reserve, ExitStack() as rollback:
            mounted = existed and (os.path.ismount(out) or identity[0] != out.parent.stat().st_dev
                                   or (os.name != "nt" and str(out) in _mount_points()))
            base = out if mounted else out.parent
            parent = _DirectoryAnchor(base)
            anchors.callback(parent.close)
            anchored = parent.location() if os.name == "nt" else (
                Path("/proc/self/fd" if Path("/proc/self/fd").exists() else "/dev/fd") / str(parent._fd))
            with TemporaryDirectory(dir=anchored) as temp:
                workspace = Path(temp)
                stage = workspace / "restore"
                stage.mkdir()
                directories = _restore_layout(root, stage)
                for record in manifest["files"]:
                    name = record["path"]
                    dest = stage / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(root / name, dest)
                _clone(stage / fmt.CODE_FILE, stage / "repo")
                _recovery_git(stage / "repo", "remote", "set-url", "origin", str(out / fmt.CODE_FILE))
                _check_restored(stage, manifest, directories)
                stage_device, stage_inode, children = _restore_tree(stage)
                if (not base.is_dir() or _directory_identity(base) != parent.identity()
                        or (not mounted and _empty_target(out) != (existed, identity))):
                    raise BackupError(f"恢复目标已改变 {out}")
                # Reserve rollback space before publishing, even if a later move fills the disk.
                quarantine = None
                allowed = {out / workspace.name} if mounted else set()
                if os.name != "nt":
                    private = ".rollback-" + uuid4().hex
                    os.mkdir(private, 0o700, dir_fd=parent._fd)
                    reserve.callback(os.rmdir, private, dir_fd=parent._fd)
                    quarantine = os.open(private, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent._fd)
                    anchors.callback(os.close, quarantine)
                    if mounted:
                        allowed.add(out / private)
                if existed:
                    stage_anchor = stage
                    if os.name != "nt":
                        stage_anchor = _DirectoryAnchor(stage)
                        anchors.callback(stage_anchor.close)
                    target = _DirectoryAnchor(out)
                    anchors.callback(target.close)
                    if (target.identity() != identity or fmt._is_reparse(out)
                            or set(out.iterdir()) != allowed):
                        raise BackupError(f"恢复目标已改变 {out}")
                    rollback.callback(_unpublish_anchored, target,
                                      (identity[0], identity[1], children), quarantine, remove_self=False)
                    for name in children:
                        _publish_entry(stage_anchor, target, name)
                else:
                    target = _DirectoryAnchor(stage, allow_rename=True)
                    anchors.callback(target.close)
                    _publish_directory(stage, out, parent)
                    rollback.callback(_unpublish_anchored, target,
                                      (stage_device, stage_inode, children), quarantine, remove_self=True,
                                      parent=parent, name=out.name)
                expected = ((identity[0], identity[1], children) if existed
                            else (stage_device, stage_inode, children))
            if _directory_identity(out) != expected[:2]:
                raise BackupError(f"恢复目标已改变 {out}")
            _check_restored(out, manifest, directories)
            if mounted and quarantine is not None:
                info = os.fstat(quarantine)
                expected = (*expected[:2], {**children, private: (info.st_dev, info.st_ino, {})})
            if _restore_tree(out) != expected:
                raise BackupError(f"恢复目标已改变 {out}")
            reserve.close()
            rollback.pop_all()
    finally:
        anchors.close()
    return out


def list_versions(storage: Path) -> str:
    index = fmt.read_index(storage)
    roles = {index["current"]: "current", index["previous"]: "previous"}
    lines = [f"current: {index['current'] or 'null'}", f"previous: {index['previous'] or 'null'}", "versions:"]
    for version in index["versions"]:
        lines.append(f"versions/{version} [{roles.get(version, 'older')}]")
    return "\n".join(lines)
