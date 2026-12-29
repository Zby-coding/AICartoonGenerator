"""P2.4 complete-backup layout, version manifests and success-version index."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import tempfile

from .metrics import checksum


FORMAT = 1
MANIFEST_NAME = "backup-manifest.json"
VERIFICATION_NAME = "verification.json"
INDEX_NAME = "index.json"
IMAGE_NAMES = ("anime", "cards", "film", "keyart")
REQUIRED_FILES = (
    "library/项目库.zip",
    "delivery/manifest.json",
    "code/repo.bundle",
    "environment/delivery-manifest.json",
    *(f"frontend/art/{name}.png" for name in IMAGE_NAMES),
)
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
COMMIT_RE = re.compile(r"[0-9a-fA-F]{7,64}")


class BackupError(ValueError):
    pass


def _check(condition, message):
    if not condition:
        raise BackupError(message)


def _text(value, name):
    _check(
        isinstance(value, str) and value.strip() and "\n" not in value and "\r" not in value,
        f"{name} 必须是非空单行文本",
    )
    return value.strip()


def _version_id(value):
    _check(
        isinstance(value, str) and VERSION_RE.fullmatch(value),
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
    _check(
        all(part not in ("", ".", "..") for part in value.split("/")),
        f"备份路径不能包含 ..、. 或空路径段 {value}",
    )
    return value


def _read_json(path: Path, label: str):
    _check(not path.is_symlink(), f"{label} 不能是符号链接")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BackupError(f"{label} 无法读取或不是有效 JSON") from error


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _check(not path.is_symlink(), f"{path.name} 不能是符号链接")
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temporary = None
    try:
        handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(handle, "w", encoding="utf8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, path)
    except OSError as error:
        raise BackupError(f"无法写入 {path.name}: {error}") from error
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _scan_tree(root: Path) -> list[Path]:
    _check(root.is_dir() and not root.is_symlink(), f"版本目录无效 {root}")
    found = []

    def visit(directory: Path):
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                relative = path.relative_to(root).as_posix()
                if entry.is_symlink():
                    raise BackupError(f"版本目录包含符号链接 {relative}")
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
        "library": "library/项目库.zip",
        "delivery": "delivery",
        "code": "code/repo.bundle",
        "environment": "environment/delivery-manifest.json",
        "images": [f"frontend/art/{name}.png" for name in IMAGE_NAMES],
    }


def _counts(paths: list[str]) -> dict:
    images = {f"frontend/art/{name}.png" for name in IMAGE_NAMES}
    return {
        "files": len(paths),
        "library": sum(path == "library/项目库.zip" for path in paths),
        "delivery": sum(path.startswith("delivery/") for path in paths),
        "code": sum(path == "code/repo.bundle" for path in paths),
        "environment": sum(path == "environment/delivery-manifest.json" for path in paths),
        "images": sum(path in images for path in paths),
    }


def _validate_counts(value, expected: dict) -> None:
    _check(isinstance(value, dict), "备份文件计数不是对象")
    _check(set(value) == set(expected), "备份文件计数字段不完整或包含未知字段")
    for key, number in expected.items():
        _check(
            type(value.get(key)) is int and value.get(key) == number,
            f"备份文件计数不一致 {key}",
        )


def _validate_commit(value) -> dict:
    _check(isinstance(value, dict), "提交信息不是对象")
    head = value.get("head")
    _check(isinstance(head, str) and COMMIT_RE.fullmatch(head), f"提交号无效 {head!r}")
    branch = _text(value.get("branch"), "分支")
    remote = value.get("remote")
    _check(remote is None or isinstance(remote, str), "远端必须是文本或空值")
    if isinstance(remote, str):
        remote = _text(remote, "远端")
    dirty = value.get("dirty")
    _check(type(dirty) is bool, "工作树状态必须是布尔值")
    return {"head": head, "branch": branch, "remote": remote, "dirty": dirty}


def _validate_inputs(value) -> dict:
    _check(isinstance(value, dict), "输入来源不是对象")
    expected = _expected_inputs()
    _check(set(value) == set(expected), "输入来源字段不完整或包含未知字段")
    for key, expected_value in expected.items():
        _check(value.get(key) == expected_value, f"输入来源 {key} 无效")
    return deepcopy(expected)


def _validate_file_record(value, index: int) -> dict:
    _check(isinstance(value, dict), f"第 {index} 个文件记录不是对象")
    path = _safe_path(value.get("path"))
    size = value.get("size")
    _check(type(size) is int and size >= 0, f"{path} 大小无效")
    digest = value.get("sha256")
    _check(isinstance(digest, str) and SHA256_RE.fullmatch(digest), f"{path} 摘要格式无效")
    return {"path": path, "size": size, "sha256": digest}


def _validate_allowed(paths: list[str]) -> None:
    exact = {
        "library/项目库.zip",
        "code/repo.bundle",
        "environment/delivery-manifest.json",
        *(f"frontend/art/{name}.png" for name in IMAGE_NAMES),
    }
    for path in paths:
        _check(
            path in exact or path.startswith("delivery/"),
            f"备份包含不允许的文件 {path}",
        )


def validate_manifest(manifest, root: Path) -> dict:
    root = Path(root)
    _check(root.is_dir() and not root.is_symlink(), f"版本目录无效 {root}")
    _check(isinstance(manifest, dict), "备份清单不是对象")
    _check(
        type(manifest.get("format")) is int and manifest.get("format") == FORMAT,
        f"备份清单格式版本无效 {manifest.get('format')!r}",
    )
    version_id = _version_id(manifest.get("version"))
    created_at = _text(manifest.get("created_at"), "创建时间")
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

    actual = _payload_paths(root)
    for record in files:
        path = root / record["path"]
        _check(path.is_file() and not path.is_symlink(), f"备份缺少文件 {record['path']}")
        _check(path.stat().st_size == record["size"], f"{record['path']} 大小不一致")
        _check(checksum(path) == record["sha256"], f"{record['path']} 摘要不一致")

    extra = sorted(set(actual) - seen)
    _check(not extra, f"备份包含清单未登记的文件 {extra[0] if extra else ''}")
    missing = sorted(seen - set(actual))
    _check(not missing, f"备份缺少文件 {missing[0] if missing else ''}")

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
    _check(root.is_dir() and not root.is_symlink(), f"版本目录无效 {root}")
    _check(
        not (root / MANIFEST_NAME).exists() and not (root / MANIFEST_NAME).is_symlink(),
        f"备份清单已存在 {MANIFEST_NAME}",
    )
    _check(
        not (root / VERIFICATION_NAME).exists() and not (root / VERIFICATION_NAME).is_symlink(),
        f"验证记录已存在 {VERIFICATION_NAME}",
    )
    version_id = _version_id(version_id)
    created_at = _text(created_at, "创建时间")
    commit = _validate_commit(commit)

    paths = _payload_paths(root)
    _validate_allowed(paths)
    for required in REQUIRED_FILES:
        _check(required in paths, f"备份缺少文件 {required}")

    files = [
        {
            "path": relative,
            "size": (root / relative).stat().st_size,
            "sha256": checksum(root / relative),
        }
        for relative in paths
    ]
    manifest = {
        "format": FORMAT,
        "version": version_id,
        "created_at": created_at,
        "commit": commit,
        "inputs": _expected_inputs(),
        "counts": _counts(paths),
        "files": files,
    }
    manifest = validate_manifest(manifest, root)
    _write_json(root / MANIFEST_NAME, manifest)
    return manifest


def read_manifest(root: Path) -> dict:
    root = Path(root)
    _check(root.is_dir() and not root.is_symlink(), f"版本目录无效 {root}")
    return validate_manifest(_read_json(root / MANIFEST_NAME, MANIFEST_NAME), root)


def validate_verification(value, version_id: str | None = None) -> dict:
    _check(isinstance(value, dict), "verification.json 不是对象")
    _check(
        type(value.get("format")) is int and value.get("format") == FORMAT,
        f"verification.json 格式版本无效 {value.get('format')!r}",
    )
    version = _version_id(value.get("version"))
    if version_id is not None:
        _check(version == _version_id(version_id), "verification.json 版本与备份不一致")
    verified_at = _text(value.get("verified_at"), "验证时间")
    _check(value.get("status") == "success", "verification.json 不是成功状态")
    raw_checks = value.get("checks")
    _check(isinstance(raw_checks, list) and raw_checks, "verification.json 缺少检查项")
    checks = []
    for item in raw_checks:
        check = _text(item, "检查项")
        _check(check not in checks, f"verification.json 检查项重复 {check}")
        checks.append(check)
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
        not (root / VERIFICATION_NAME).exists() and not (root / VERIFICATION_NAME).is_symlink(),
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
    _write_json(root / VERIFICATION_NAME, record)
    return record


def _read_verification(root: Path, manifest: dict) -> dict:
    value = _read_json(root / VERIFICATION_NAME, VERIFICATION_NAME)
    return validate_verification(value, manifest["version"])


def read_verification(root: Path) -> dict:
    root = Path(root)
    manifest = read_manifest(root)
    return _read_verification(root, manifest)


def validate_version(root: Path) -> dict:
    root = Path(root)
    manifest = read_manifest(root)
    _check(manifest["commit"]["dirty"] is False, "成功版本不能来自有改动的工作树")
    _read_verification(root, manifest)
    return manifest


def new_index() -> dict:
    return {"format": FORMAT, "current": None, "previous": None, "versions": []}


def validate_index(value) -> dict:
    _check(isinstance(value, dict), "index.json 不是对象")
    _check(
        type(value.get("format")) is int and value.get("format") == FORMAT,
        f"index.json 格式版本无效 {value.get('format')!r}",
    )
    raw_versions = value.get("versions")
    _check(isinstance(raw_versions, list), "index.json versions 不是数组")
    versions = []
    for item in raw_versions:
        version = _version_id(item)
        _check(version not in versions, f"index.json 版本重复 {version}")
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
    _check(not storage.is_symlink(), f"存储目录不能是符号链接 {storage}")
    return validate_index(_read_json(storage / INDEX_NAME, INDEX_NAME))


def write_index(storage: Path, index: dict) -> dict:
    storage = Path(storage)
    _check(not storage.is_symlink(), f"存储目录不能是符号链接 {storage}")
    if storage.exists():
        _check(storage.is_dir(), f"存储目录无效 {storage}")
    else:
        storage.mkdir(parents=True, exist_ok=True)
    _check(storage.is_dir(), f"存储目录无效 {storage}")
    normalized = validate_index(index)
    _write_json(storage / INDEX_NAME, normalized)
    return normalized


def promote_success(index: dict, version_id: str, verification: dict) -> dict:
    normalized = validate_index(index)
    version_id = _version_id(version_id)
    validate_verification(verification, version_id)
    _check(version_id not in normalized["versions"], f"成功版本重复 {version_id}")
    return {
        "format": FORMAT,
        "current": version_id,
        "previous": normalized["current"],
        "versions": [*normalized["versions"], version_id],
    }
