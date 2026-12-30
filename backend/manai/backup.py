"""Create a complete backup in private storage and rehearse recovery."""
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory, mkdtemp
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4
from zipfile import is_zipfile

from . import archive, backup_format as fmt, delivery
from .backup_format import BackupError

_PRIVATE_DIRECTORIES = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
trap { [Console]::Write($raw); exit 1 }
$user = [Security.Principal.WindowsIdentity]::GetCurrent().User
$sid = [Security.Principal.SecurityIdentifier]
$modify = [Security.AccessControl.FileSystemRights]::Modify
$create = $env:MANAI_PRIVATE_CREATE -eq '1'
foreach ($raw in ($env:MANAI_PRIVATE_DIRS -split "`n")) {
    if (!$raw) { continue }
    $dir = [IO.DirectoryInfo]::new($raw)
    if (!$dir.Exists) {
        if (!$create) { throw 'Missing directory' }
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetOwner($user)
        $acl.SetAccessRuleProtection($true, $false)
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $user, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
        $dir.Create($acl)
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


def _private_directories(paths, *, create=False):
    paths = [Path(path) for path in paths]
    for path in paths:
        if fmt._is_reparse(path):
            raise BackupError(f"存储目录不能是符号链接或联接 {path}")
    if os.name == "nt":
        env = {**os.environ, "MANAI_PRIVATE_DIRS": "\n".join(str(path) for path in paths),
               "MANAI_PRIVATE_CREATE": "1" if create else "0"}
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


def _git(root, *args):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True,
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
        _private_directories([stage], create=True)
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
