"""P2.4 complete-backup layout, version manifests and success-version index."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile
from urllib.parse import urlsplit

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from .metrics import checksum


FORMAT = 1
MANIFEST_NAME = "backup-manifest.json"
VERIFICATION_NAME = "verification.json"
INDEX_NAME = "index.json"
IMAGE_NAMES = ("anime", "cards", "film", "keyart")
LIBRARY_FILE = "library/项目库.zip"
DELIVERY_DIR = "delivery"
DELIVERY_MANIFEST = "delivery/manifest.json"
CODE_FILE = "code/repo.bundle"
ENVIRONMENT_FILE = "environment/delivery-manifest.json"
IMAGE_FILES = tuple(f"frontend/art/{name}.png" for name in IMAGE_NAMES)
EXACT_FILES = (LIBRARY_FILE, CODE_FILE, ENVIRONMENT_FILE, *IMAGE_FILES)
REQUIRED_FILES = (LIBRARY_FILE, DELIVERY_MANIFEST, CODE_FILE, ENVIRONMENT_FILE, *IMAGE_FILES)
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
COMMIT_RE = re.compile(r"[0-9a-fA-F]{7,64}")
REQUIRED_CHECKS = ("manifest", "files", "restore")


class BackupError(ValueError):
    pass


def _check(condition, message):
    if not condition:
        raise BackupError(message)


def _fields(value, expected, label):
    _check(isinstance(value, dict), f"{label}不是对象")
    _check(value.keys() == expected, f"{label}字段不完整或包含未知字段")


def _format(value, label):
    _check(type(value) is int and value == FORMAT, f"{label} 格式版本无效 {value!r}")


@contextmanager
def _file_errors(path):
    try:
        yield
    except OSError as error:
        raise BackupError(f"无法访问 {path}: {error}") from error


def _is_reparse(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    except OSError as error:
        raise BackupError(f"无法检查 {path}: {error}") from error
    attributes = getattr(metadata, "st_file_attributes", 0)
    marker = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(metadata.st_mode) or bool(attributes & marker)


def _present(path: Path) -> bool:
    with _file_errors(path):
        return path.exists() or _is_reparse(path)


def _text(value, name):
    _check(
        isinstance(value, str) and value.strip() and "\n" not in value and "\r" not in value,
        f"{name} 必须是非空单行文本",
    )
    return value.strip()


def _timestamp(value, name):
    text = _text(value, name)
    normalized = text[:-1] + "+00:00" if text[-1] in ("Z", "z") else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise BackupError(f"{name} 不是有效 ISO 8601 时间 {text}") from error
    _check(parsed.tzinfo is not None, f"{name} 必须包含时区 {text}")
    return text


def _version_id(value):
    _check(
        isinstance(value, str) and VERSION_RE.fullmatch(value) and not PureWindowsPath(value).is_reserved(),
        f"备份版本号无效 {value!r}",
    )
    return value


def _safe_path(value):
    _check(isinstance(value, str) and value, f"备份路径无效 {value!r}")
    _check(
        value == value.strip()
        and "\\" not in value
        and ":" not in value
        and not value.startswith("/")
        and all(ord(character) >= 32 for character in value),
        f"备份路径必须是相对路径 {value}",
    )
    parts = value.split("/")
    _check(
        all(part not in ("", ".", "..") for part in parts),
        f"备份路径不能包含 ..、. 或空路径段 {value}",
    )
    _check(
        all(not part.endswith((".", " ")) and not PureWindowsPath(part).is_reserved() for part in parts),
        f"备份路径包含 Windows 别名或保留设备名 {value}",
    )
    return value


def _read_json(path: Path, label: str):
    _check(not _is_reparse(path), f"{label} 不能是符号链接或联接")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BackupError(f"{label} 无法读取或不是有效 JSON") from error


def _write_json(path: Path, data) -> None:
    _write_json_file(path, data, replace=True)


def _write_json_file(path: Path, data, *, replace: bool) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _check(not _is_reparse(path), f"{path.name} 不能是符号链接或联接")
        handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(handle, "w", encoding="utf8", newline="\n") as stream:
            stream.write(text)
        if replace:
            os.replace(temporary, path)
        else:
            try:
                os.link(temporary, path)
            except FileExistsError as error:
                raise BackupError(f"{path.name} 已存在，不能覆盖") from error
        temporary_path = Path(temporary)
        temporary_path.unlink(missing_ok=True)
        temporary = None
    except OSError as error:
        raise BackupError(f"无法写入 {path.name}: {error}") from error
    finally:
        if temporary:
            with _file_errors(temporary):
                Path(temporary).unlink(missing_ok=True)


@contextmanager
def _storage_lock(storage: Path):
    storage = Path(storage)
    lock_path = storage / ".index.lock"
    handle = None
    try:
        with _file_errors(lock_path):
            storage.mkdir(parents=True, exist_ok=True)
            _check(not _is_reparse(storage), f"存储目录不能是符号链接或联接 {storage}")
            _check(not _is_reparse(lock_path), f"{lock_path.name} 不能是符号链接或联接")
            handle = lock_path.open("a+b")
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    except OSError as error:
        if handle is not None:
            handle.close()
        raise BackupError(f"无法锁定 {lock_path}: {error}") from error
    except BaseException:
        if handle is not None:
            handle.close()
        raise

    try:
        yield
    finally:
        if handle is not None:
            try:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()


def _check_root(root: Path) -> None:
    with _file_errors(root):
        _check(not _is_reparse(root) and root.is_dir(), f"版本目录无效 {root}")


def _scan_tree(root: Path) -> list[Path]:
    _check_root(root)
    with _file_errors(root):
        resolved_root = root.resolve(strict=True)
    found = []

    def visit(directory: Path):
        with _file_errors(directory), os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                relative = path.relative_to(root).as_posix()
                if _is_reparse(path):
                    raise BackupError(f"版本目录包含符号链接或联接 {relative}")
                _check(path.resolve(strict=True).is_relative_to(resolved_root), f"路径超出版本目录 {relative}")
                if entry.is_dir(follow_symlinks=False):
                    visit(path)
                elif entry.is_file(follow_symlinks=False):
                    found.append(path)
                else:
                    raise BackupError(f"版本目录包含非普通文件 {relative}")

    visit(root)
    return sorted(found, key=lambda path: path.relative_to(root).as_posix())


def _payload_paths(root: Path) -> list[str]:
    return [
        path.relative_to(root).as_posix()
        for path in _scan_tree(root)
        if path.relative_to(root).as_posix() not in (MANIFEST_NAME, VERIFICATION_NAME)
    ]


def _expected_inputs() -> dict:
    return {
        "library": LIBRARY_FILE,
        "delivery": DELIVERY_DIR,
        "code": CODE_FILE,
        "environment": ENVIRONMENT_FILE,
        "images": list(IMAGE_FILES),
    }


def _counts(paths: list[str]) -> dict:
    images = set(IMAGE_FILES)
    return {
        "files": len(paths),
        "library": sum(path == LIBRARY_FILE for path in paths),
        "delivery": sum(path.startswith(DELIVERY_DIR + "/") for path in paths),
        "code": sum(path == CODE_FILE for path in paths),
        "environment": sum(path == ENVIRONMENT_FILE for path in paths),
        "images": sum(path in images for path in paths),
    }


def _validate_counts(value, expected: dict) -> None:
    _fields(value, expected.keys(), "备份文件计数")
    for key, number in expected.items():
        _check(
            type(value.get(key)) is int and value.get(key) == number,
            f"备份文件计数不一致 {key}",
        )


def _validate_commit(value) -> dict:
    _fields(value, {"head", "branch", "remote", "dirty"}, "提交信息")
    head = value.get("head")
    _check(isinstance(head, str) and COMMIT_RE.fullmatch(head), f"提交号无效 {head!r}")
    branch = _text(value.get("branch"), "分支")
    remote = value.get("remote")
    _check(remote is None or isinstance(remote, str), "远端必须是文本或空值")
    if isinstance(remote, str):
        remote = _text(remote, "远端")
        try:
            parsed = urlsplit(remote)
        except ValueError as error:
            raise BackupError(f"远端地址无效 {remote}") from error
        _check(
            parsed.password is None
            and not (parsed.scheme.lower() in {"http", "https", "ftp"} and parsed.username is not None),
            "远端地址不能包含凭据",
        )
    dirty = value.get("dirty")
    _check(type(dirty) is bool, "工作树状态必须是布尔值")
    return {"head": head, "branch": branch, "remote": remote, "dirty": dirty}


def _validate_inputs(value) -> dict:
    expected = _expected_inputs()
    _fields(value, expected.keys(), "输入来源")
    for key, expected_value in expected.items():
        _check(value.get(key) == expected_value, f"输入来源 {key} 无效")
    return deepcopy(expected)


def _validate_file_record(value, index: int) -> dict:
    _fields(value, {"path", "size", "sha256"}, f"第 {index} 个文件记录")
    path = _safe_path(value.get("path"))
    size = value.get("size")
    _check(type(size) is int and size >= 0, f"{path} 大小无效")
    digest = value.get("sha256")
    _check(isinstance(digest, str) and SHA256_RE.fullmatch(digest), f"{path} 摘要格式无效")
    return {"path": path, "size": size, "sha256": digest}


def _validate_allowed(paths: list[str]) -> None:
    exact = set(EXACT_FILES)
    for path in paths:
        _check(
            path in exact or path.startswith(DELIVERY_DIR + "/"),
            f"备份包含不允许的文件 {path}",
        )


def validate_manifest(manifest, root: Path) -> dict:
    root = Path(root)
    _fields(manifest, {"format", "version", "created_at", "commit", "inputs", "counts", "files"}, "备份清单")
    _format(manifest.get("format"), "备份清单")
    version_id = _version_id(manifest.get("version"))
    created_at = _timestamp(manifest.get("created_at"), "创建时间")
    commit = _validate_commit(manifest.get("commit"))
    inputs = _validate_inputs(manifest.get("inputs"))

    raw_files = manifest.get("files")
    _check(isinstance(raw_files, list), "备份文件清单不是数组")
    files = []
    seen = set()
    for index, value in enumerate(raw_files, 1):
        record = _validate_file_record(value, index)
        path = record["path"]
        _check(path not in seen, f"备份路径重复 {path}")
        _check(path not in (MANIFEST_NAME, VERIFICATION_NAME), f"文件清单不能包含 {path}")
        seen.add(path)
        files.append(record)

    paths = [record["path"] for record in files]
    _validate_allowed(paths)
    for required in REQUIRED_FILES:
        _check(required in seen, f"备份缺少文件 {required}")

    counts = _counts(paths)
    _validate_counts(manifest.get("counts"), counts)

    actual = set(_payload_paths(root))
    missing = sorted(seen - actual)
    _check(not missing, f"备份缺少文件 {missing[0] if missing else ''}")
    extra = sorted(actual - seen)
    _check(not extra, f"备份包含清单未登记的文件 {extra[0] if extra else ''}")

    for record in files:
        path = root / record["path"]
        with _file_errors(record["path"]):
            _check(not _is_reparse(path), f"备份包含符号链接或联接 {record['path']}")
            _check(path.stat().st_size == record["size"], f"{record['path']} 大小不一致")
            _check(checksum(path) == record["sha256"], f"{record['path']} 摘要不一致")

    return {
        "format": FORMAT,
        "version": version_id,
        "created_at": created_at,
        "commit": commit,
        "inputs": inputs,
        "counts": counts,
        "files": files,
    }


def build_manifest(root: Path, *, version_id: str, created_at: str, commit: dict) -> dict:
    root = Path(root)
    _check_root(root)
    _check(
        not _present(root / MANIFEST_NAME),
        f"备份清单已存在 {MANIFEST_NAME}",
    )
    _check(
        not _present(root / VERIFICATION_NAME),
        f"验证记录已存在 {VERIFICATION_NAME}",
    )
    version_id = _version_id(version_id)
    created_at = _timestamp(created_at, "创建时间")
    commit = _validate_commit(commit)

    paths = _payload_paths(root)
    for relative in paths:
        _safe_path(relative)
    _validate_allowed(paths)
    for required in REQUIRED_FILES:
        _check(required in paths, f"备份缺少文件 {required}")

    files = []
    for relative in paths:
        path = root / relative
        with _file_errors(relative):
            files.append({"path": relative, "size": path.stat().st_size, "sha256": checksum(path)})
    manifest = {
        "format": FORMAT,
        "version": version_id,
        "created_at": created_at,
        "commit": commit,
        "inputs": _expected_inputs(),
        "counts": _counts(paths),
        "files": files,
    }
    _write_json_file(root / MANIFEST_NAME, manifest, replace=False)
    return manifest


def read_manifest(root: Path) -> dict:
    root = Path(root)
    _check_root(root)
    return validate_manifest(_read_json(root / MANIFEST_NAME, MANIFEST_NAME), root)


def validate_verification(value, version_id: str | None = None) -> dict:
    _fields(value, {"format", "version", "verified_at", "status", "checks"}, VERIFICATION_NAME)
    _format(value.get("format"), "verification.json")
    version = _version_id(value.get("version"))
    if version_id is not None:
        _check(version == _version_id(version_id), "verification.json 版本与备份不一致")
    verified_at = _timestamp(value.get("verified_at"), "验证时间")
    _check(value.get("status") == "success", "verification.json 不是成功状态")
    raw_checks = value.get("checks")
    _check(isinstance(raw_checks, list) and raw_checks, "verification.json 缺少检查项")
    checks = []
    for item in raw_checks:
        check = _text(item, "检查项")
        _check(check not in checks, f"verification.json 检查项重复 {check}")
        checks.append(check)
    for required in REQUIRED_CHECKS:
        _check(required in checks, f"verification.json 缺少检查项 {required}")
    return {
        "format": FORMAT,
        "version": version,
        "verified_at": verified_at,
        "status": "success",
        "checks": checks,
    }


def write_verification(root: Path, *, verified_at: str, checks: list[str]) -> dict:
    root = Path(root)
    manifest = read_manifest(root)
    _check(manifest["commit"]["dirty"] is False, "成功版本不能来自有改动的工作树")
    _check(
        not _present(root / VERIFICATION_NAME),
        f"验证记录已存在 {VERIFICATION_NAME}",
    )
    record = validate_verification(
        {
            "format": FORMAT,
            "version": manifest["version"],
            "verified_at": verified_at,
            "status": "success",
            "checks": checks,
        },
        manifest["version"],
    )
    _write_json_file(root / VERIFICATION_NAME, record, replace=False)
    return record


def _read_verification(root: Path, manifest: dict) -> dict:
    _check(root.name == manifest["version"], f"版本目录名与清单版本不一致 {root.name} != {manifest['version']}")
    _check(manifest["commit"]["dirty"] is False, "成功版本不能来自有改动的工作树")
    value = _read_json(root / VERIFICATION_NAME, VERIFICATION_NAME)
    return validate_verification(value, manifest["version"])


def read_verification(root: Path) -> dict:
    root = Path(root)
    return _read_verification(root, read_manifest(root))


def validate_version(root: Path) -> dict:
    root = Path(root)
    manifest = read_manifest(root)
    _read_verification(root, manifest)
    return manifest


def new_index() -> dict:
    return {"format": FORMAT, "current": None, "previous": None, "versions": []}


def validate_index(value) -> dict:
    _fields(value, new_index().keys(), INDEX_NAME)
    _format(value.get("format"), "index.json")
    raw_versions = value.get("versions")
    _check(isinstance(raw_versions, list), "index.json versions 不是数组")
    versions = []
    seen = set()
    for item in raw_versions:
        version = _version_id(item)
        folded = version.casefold()
        _check(folded not in seen, f"index.json 版本重复（不区分大小写） {version}")
        seen.add(folded)
        versions.append(version)

    current = value.get("current")
    previous = value.get("previous")
    if current is not None:
        current = _version_id(current)
    if previous is not None:
        previous = _version_id(previous)

    if not versions:
        _check(current is None and previous is None, "空索引不能包含成功版本")
    else:
        _check(current == versions[-1], "当前成功版本不是最新成功版本")
        expected_previous = versions[-2] if len(versions) > 1 else None
        _check(previous == expected_previous, "上一成功版本不是前一个成功版本")
    return {
        "format": FORMAT,
        "current": current,
        "previous": previous,
        "versions": versions,
    }


def read_index(storage: Path) -> dict:
    storage = Path(storage)
    _check(not _is_reparse(storage), f"存储目录不能是符号链接或联接 {storage}")
    return validate_index(_read_json(storage / INDEX_NAME, INDEX_NAME))


def write_index(storage: Path, index: dict) -> dict:
    storage = Path(storage)
    with _storage_lock(storage):
        normalized = validate_index(index)
        for version in normalized["versions"]:
            validate_version(storage / "versions" / version)
        if _present(storage / INDEX_NAME):
            history = read_index(storage)["versions"]
            _check(normalized["versions"][:len(history)] == history, "index.json 必须按原顺序保留全部成功版本")
        _write_json(storage / INDEX_NAME, normalized)
        return normalized


def promote_success(index: dict, version_id: str, verification: dict) -> dict:
    normalized = validate_index(index)
    version_id = _version_id(version_id)
    validate_verification(verification, version_id)
    _check(
        version_id.casefold() not in {item.casefold() for item in normalized["versions"]},
        f"成功版本重复 {version_id}",
    )
    return {
        "format": FORMAT,
        "current": version_id,
        "previous": normalized["current"],
        "versions": [*normalized["versions"], version_id],
    }
