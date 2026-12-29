"""Validate the P2.4 backup format, version manifest and success-version index."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from manai.backup_format import (  # noqa: E402
    BackupError,
    build_manifest,
    new_index,
    promote_success,
    read_verification,
    read_index,
    validate_index,
    validate_manifest,
    validate_version,
    write_index,
    write_verification,
)
import manai.backup_format as backup_format  # noqa: E402


IMAGE_NAMES = ("anime", "cards", "film", "keyart")
COMMIT = {
    "head": "7090adcfd2a29afda6eda943ed3bad93123c3b16",
    "branch": "master",
    "remote": "origin",
    "dirty": False,
}


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data, encoding="utf8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")


def make_version(root: Path, version_id: str = "v1", *, dirty: bool = False, verify: bool = True):
    root.mkdir(parents=True, exist_ok=True)
    write(root / "library/项目库.zip", b"library")
    write(root / "delivery/manifest.json", {"entry": "backend/runs/story-polish/index.html"})
    write(root / "delivery/backend/runs/story-polish/index.html", b"<html>")
    write(root / "code/repo.bundle", b"bundle")
    write(root / "environment/delivery-manifest.json", {"commit": {"head": COMMIT["head"]}})
    for name in IMAGE_NAMES:
        write(root / f"frontend/art/{name}.png", name.encode())
    commit = dict(COMMIT, dirty=dirty)
    manifest = build_manifest(
        root,
        version_id=version_id,
        created_at="2026-12-29T06:45:52Z",
        commit=commit,
    )
    verification = None
    if verify:
        verification = write_verification(
            root,
            verified_at="2026-12-29T06:46:00Z",
            checks=["manifest", "files", "restore"],
        )
    return manifest, verification


class BackupManifestTest(unittest.TestCase):
    def test_rejects_unscanned_paths_before_reading_payloads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            manifest["files"].append(dict(manifest["files"][0], path="delivery/missing"))
            manifest["counts"]["files"] += 1
            manifest["counts"]["delivery"] += 1
            with patch.object(Path, "open", side_effect=AssertionError("提前读取载荷")):
                with self.assertRaisesRegex(BackupError, "delivery/missing"):
                    validate_manifest(manifest, root)

    def test_build_reads_each_payload_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            opened = []
            original = Path.open

            def track_open(path, mode="r", *args, **kwargs):
                if mode == "rb":
                    opened.append(path.relative_to(root).as_posix())
                return original(path, mode, *args, **kwargs)

            with patch.object(Path, "open", track_open):
                manifest, _ = make_version(root, verify=False)
            self.assertCountEqual(opened, [record["path"] for record in manifest["files"]])

    def test_existing_manifest_and_verification_are_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, verification = make_version(root)
            record = root / "verification.json"
            metadata = root / "backup-manifest.json"
            before = record.read_bytes()
            with self.assertRaisesRegex(BackupError, "已存在"):
                write_verification(root, verified_at=manifest["created_at"], checks=verification["checks"])
            self.assertEqual(record.read_bytes(), before)
            for existing in (metadata, record):
                before = existing.read_bytes()
                with self.assertRaisesRegex(BackupError, "已存在"):
                    build_manifest(root, version_id="v2", created_at=manifest["created_at"], commit=COMMIT)
                self.assertEqual(existing.read_bytes(), before)
                existing.unlink()

    def test_existing_metadata_cannot_be_overwritten_after_presence_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, verification = make_version(root)
            metadata = root / "backup-manifest.json"
            record = root / "verification.json"
            manifest_before = metadata.read_bytes()
            record_before = record.read_bytes()
            with patch.object(backup_format, "_present", return_value=False):
                with self.assertRaisesRegex(BackupError, "已存在"):
                    build_manifest(
                        root,
                        version_id="v2",
                        created_at=manifest["created_at"],
                        commit=COMMIT,
                    )
                with self.assertRaisesRegex(BackupError, "已存在"):
                    write_verification(
                        root,
                        verified_at=verification["verified_at"],
                        checks=verification["checks"],
                    )
            self.assertEqual(metadata.read_bytes(), manifest_before)
            self.assertEqual(record.read_bytes(), record_before)

    def test_rejects_credential_bearing_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            for number, remote in enumerate((
                "https://token@example.com/repo.git",
                "https://user:secret@example.com/repo.git",
                "ssh://user:secret@example.com/repo.git",
            ), 1):
                root = Path(tmp) / f"v{number}"
                with self.subTest(remote=remote), patch.dict(COMMIT, {"remote": remote}):
                    with self.assertRaisesRegex(BackupError, "凭据"):
                        make_version(root, verify=False)
                    self.assertFalse((root / "backup-manifest.json").exists())

    def test_builds_fixed_version_layout_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, verification = make_version(root)

            self.assertTrue((root / "backup-manifest.json").is_file())
            self.assertTrue((root / "verification.json").is_file())
            self.assertEqual(manifest["format"], 1)
            self.assertEqual(manifest["version"], "v1")
            self.assertEqual(manifest["commit"], COMMIT)
            self.assertEqual(manifest["inputs"]["library"], "library/项目库.zip")
            self.assertEqual(manifest["inputs"]["delivery"], "delivery")
            self.assertEqual(manifest["inputs"]["code"], "code/repo.bundle")
            self.assertEqual(manifest["inputs"]["environment"], "environment/delivery-manifest.json")
            self.assertEqual(
                manifest["inputs"]["images"],
                [f"frontend/art/{name}.png" for name in IMAGE_NAMES],
            )
            paths = {item["path"] for item in manifest["files"]}
            self.assertIn("library/项目库.zip", paths)
            self.assertIn("delivery/manifest.json", paths)
            self.assertIn("code/repo.bundle", paths)
            self.assertIn("environment/delivery-manifest.json", paths)
            self.assertNotIn("backup-manifest.json", paths)
            self.assertNotIn("verification.json", paths)
            self.assertEqual(manifest["counts"]["files"], len(manifest["files"]))
            self.assertEqual(manifest["counts"]["delivery"], 2)
            self.assertEqual(manifest["counts"]["images"], 4)
            library = next(item for item in manifest["files"] if item["path"] == "library/项目库.zip")
            self.assertEqual(library["size"], len(b"library"))
            self.assertEqual(library["sha256"], hashlib.sha256(b"library").hexdigest())
            self.assertEqual(verification["status"], "success")
            self.assertEqual(read_verification(root), verification)
            self.assertEqual(validate_version(root)["version"], "v1")

    def test_windows_aliases_are_rejected_before_disk_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            for alias in ("foo.", "foo./bar", "foo /bar", "NUL.txt", "com1/file", "AUX"):
                manifest["files"][0]["path"] = "delivery/" + alias
                with self.subTest(alias=alias), self.assertRaisesRegex(BackupError, "Windows"):
                    validate_manifest(manifest, root)

    def test_rejects_absolute_parent_duplicate_and_platform_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            for bad_path in ("../escape.txt", "/absolute.txt", "C:/escape.txt", "library\\..\\x"):
                changed = deepcopy(manifest)
                changed["files"][0]["path"] = bad_path
                with self.assertRaises(BackupError) as caught:
                    validate_manifest(changed, root)
                self.assertIn(bad_path, str(caught.exception))

            duplicate = deepcopy(manifest)
            duplicate["files"].append(deepcopy(duplicate["files"][0]))
            with self.assertRaises(BackupError) as caught:
                validate_manifest(duplicate, root)
            self.assertIn("重复", str(caught.exception))

    def test_rejects_missing_changed_and_count_mismatched_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            (root / "library/项目库.zip").unlink()
            with self.assertRaises(BackupError) as caught:
                validate_manifest(manifest, root)
            self.assertIn("library/项目库.zip", str(caught.exception))

            write(root / "library/项目库.zip", b"changed")
            with self.assertRaises(BackupError) as caught:
                validate_manifest(manifest, root)
            self.assertIn("library/项目库.zip", str(caught.exception))
            self.assertIn("摘要", str(caught.exception))

            write(root / "library/项目库.zip", b"library")
            changed = deepcopy(manifest)
            changed["files"][0]["size"] += 1
            with self.assertRaises(BackupError) as caught:
                validate_manifest(changed, root)
            self.assertIn("大小", str(caught.exception))

            changed = deepcopy(manifest)
            changed["counts"]["images"] = 3
            with self.assertRaises(BackupError) as caught:
                validate_manifest(changed, root)
            self.assertIn("计数", str(caught.exception))

            changed = deepcopy(manifest)
            changed["counts"]["library"] = True
            with self.assertRaises(BackupError) as caught:
                validate_manifest(changed, root)
            self.assertIn("计数", str(caught.exception))

    def test_rejects_unknown_fields_and_requires_explicit_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, verification = make_version(root)
            for record in (manifest, manifest["commit"], manifest["files"][0]):
                record["weights"] = "unexpected"
                with self.subTest(fields=list(record)), self.assertRaises(BackupError):
                    validate_manifest(manifest, root)
                del record["weights"]
            del manifest["commit"]["remote"]
            with self.assertRaises(BackupError):
                validate_manifest(manifest, root)
            manifest["commit"]["remote"] = None
            validate_manifest(manifest, root)
            write(root / "verification.json", dict(verification, credentials="unexpected"))
            with self.assertRaises(BackupError):
                read_verification(root)
            with self.assertRaises(BackupError):
                validate_index(dict(new_index(), credentials="unexpected"))

    def test_rejects_unknown_format_and_unlisted_model_weight_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            changed = deepcopy(manifest)
            changed["format"] = 2
            with self.assertRaises(BackupError) as caught:
                validate_manifest(changed, root)
            self.assertIn("格式", str(caught.exception))

            write(root / "backend/models/w.safetensors", b"weight")
            with self.assertRaises(BackupError) as caught:
                validate_manifest(manifest, root)
            self.assertIn("backend/models/w.safetensors", str(caught.exception))

    def test_filesystem_failures_report_backup_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            with patch.object(Path, "is_dir", side_effect=PermissionError("denied")):
                with self.assertRaisesRegex(BackupError, "v1"):
                    validate_manifest(manifest, root)
            with patch("os.scandir", side_effect=PermissionError("denied")):
                with self.assertRaisesRegex(BackupError, "v1"):
                    validate_manifest(manifest, root)
            with patch.object(Path, "open", side_effect=FileNotFoundError("gone")):
                with self.assertRaisesRegex(BackupError, "code/repo.bundle"):
                    validate_manifest(manifest, root)
            with self.assertRaisesRegex(BackupError, "index"):
                write_index(root / "code/repo.bundle/storage", new_index())

    def test_rejects_symlink_in_version_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            link = root / "frontend/art/extra.png"
            try:
                os.symlink(root / "frontend/art/anime.png", link)
            except OSError as error:
                self.skipTest(f"symlink unavailable: {error}")
            with self.assertRaises(BackupError) as caught:
                validate_manifest(manifest, root)
            self.assertIn("符号链接", str(caught.exception))

    def test_rejects_windows_junction_in_version_tree(self):
        if os.name != "nt":
            self.skipTest("Windows junction test")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            outside = Path(tmp) / "outside"
            write(outside / "secret.txt", b"secret")
            link = root / "delivery/linked"
            manifest["files"].append({
                "path": "delivery/linked/secret.txt", "size": 6,
                "sha256": hashlib.sha256(b"secret").hexdigest(),
            })
            manifest["counts"]["files"] += 1
            manifest["counts"]["delivery"] += 1
            result = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode:
                self.skipTest(result.stdout + result.stderr)
            try:
                with patch.object(Path, "open", side_effect=AssertionError("提前读取载荷")):
                    with self.assertRaises(BackupError) as caught:
                        validate_manifest(manifest, root)
                self.assertIn("符号链接", str(caught.exception))
            finally:
                os.rmdir(link)

    def test_version_directory_name_matches_manifest_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v2"
            make_version(root, "v1")
            with self.assertRaises(BackupError) as caught:
                validate_version(root)
            self.assertIn("目录", str(caught.exception))
            with self.assertRaises(BackupError):
                read_verification(root)

    def test_dirty_manifest_invalidates_existing_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            manifest["commit"]["dirty"] = True
            write(root / "backup-manifest.json", manifest)
            for reader in (read_verification, validate_version):
                with self.assertRaisesRegex(BackupError, "工作树"):
                    reader(root)

    def test_success_requires_clean_commit_and_passed_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            make_version(root, dirty=True, verify=False)
            with self.assertRaises(BackupError) as caught:
                write_verification(
                    root,
                    verified_at="2026-12-29T06:46:00Z",
                    checks=["manifest", "files"],
                )
            self.assertIn("工作树", str(caught.exception))

            root = Path(tmp) / "v2"
            make_version(root, "v2", verify=False)
            with self.assertRaises(BackupError) as caught:
                validate_version(root)
            self.assertIn("verification.json", str(caught.exception))

    def test_verification_requires_digest_restore_checks_and_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            make_version(root, verify=False)
            with self.assertRaises(BackupError) as caught:
                write_verification(
                    root,
                    verified_at="2026-12-29T06:46:00Z",
                    checks=["manifest", "files"],
                )
            self.assertIn("restore", str(caught.exception))
            with self.assertRaises(BackupError) as caught:
                write_verification(
                    root,
                    verified_at="not-a-time",
                    checks=["manifest", "files", "restore"],
                )
            self.assertIn("验证时间", str(caught.exception))

    def test_manifest_timestamp_must_be_iso_with_timezone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "v1"
            manifest, _ = make_version(root)
            changed = deepcopy(manifest)
            changed["created_at"] = "not-a-time"
            with self.assertRaises(BackupError) as caught:
                validate_manifest(changed, root)
            self.assertIn("创建时间", str(caught.exception))


class BackupIndexTest(unittest.TestCase):
    def test_index_writes_preserve_success_history_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = Path(tmp) / "storage"
            make_version(storage / "versions" / "v1", "v1")
            make_version(storage / "versions" / "v2", "v2")
            first = dict(new_index(), versions=["v1"], current="v1")
            second = dict(first, versions=["v1", "v2"], previous="v1", current="v2")
            write_index(storage, first)
            write_index(storage, second)
            before = (storage / "index.json").read_bytes()
            reordered = dict(second, versions=["v2", "v1"], previous="v2", current="v1")
            for stale in (new_index(), first, reordered):
                with self.assertRaises(BackupError):
                    write_index(storage, stale)
                self.assertEqual((storage / "index.json").read_bytes(), before)

    def test_first_and_consecutive_success_advance_current_and_previous(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = Path(tmp) / "storage"
            first_manifest, first_verification = make_version(storage / "versions" / "v1", "v1")
            second_manifest, second_verification = make_version(storage / "versions" / "v2", "v2")
            initial = new_index()

            after_first = promote_success(initial, "v1", first_verification)
            self.assertEqual(after_first["current"], "v1")
            self.assertIsNone(after_first["previous"])
            self.assertEqual(after_first["versions"], ["v1"])
            self.assertEqual(initial["versions"], [])

            after_second = promote_success(after_first, "v2", second_verification)
            self.assertEqual(after_second["current"], "v2")
            self.assertEqual(after_second["previous"], "v1")
            self.assertEqual(after_second["versions"], ["v1", "v2"])
            self.assertEqual(after_first["current"], "v1")

            write_index(storage, after_second)
            self.assertEqual(read_index(storage), after_second)
            self.assertEqual(first_manifest["version"], "v1")
            self.assertEqual(second_manifest["version"], "v2")

    def test_index_cannot_register_an_unverified_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = Path(tmp) / "storage"
            unverified = dict(new_index(), versions=["v1"], current="v1")
            with self.assertRaises(BackupError):
                write_index(storage, unverified)
            self.assertFalse((storage / "index.json").exists())

            make_version(storage / "versions" / "v1", "v1", verify=False)
            with self.assertRaises(BackupError):
                write_index(storage, unverified)
            self.assertFalse((storage / "index.json").exists())

    def test_concurrent_index_writers_cannot_silently_drop_a_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = Path(tmp) / "storage"
            for version in ("v1", "v2", "v3"):
                make_version(storage / "versions" / version, version)
            first = dict(new_index(), versions=["v1"], current="v1")
            write_index(storage, first)

            original = backup_format.read_index
            entered = 0
            entered_lock = threading.Lock()

            def delayed_read(path):
                nonlocal entered
                with entered_lock:
                    entered += 1
                    delay = entered == 1
                if delay:
                    time.sleep(0.2)
                return original(path)

            errors = []
            successes = []

            def publish(version):
                index = {
                    "format": 1,
                    "current": version,
                    "previous": "v1",
                    "versions": ["v1", version],
                }
                try:
                    successes.append(write_index(storage, index)["current"])
                except BackupError as error:
                    errors.append(error)

            with patch.object(backup_format, "read_index", side_effect=delayed_read):
                workers = [threading.Thread(target=publish, args=(version,)) for version in ("v2", "v3")]
                for worker in workers:
                    worker.start()
                for worker in workers:
                    worker.join()

            self.assertEqual(len(successes), 1)
            self.assertEqual(len(errors), 1)
            self.assertEqual(read_index(storage)["versions"], ["v1", successes[0]])

    def test_failed_verification_does_not_advance_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, first_verification = make_version(Path(tmp) / "v1", "v1")
            index = promote_success(new_index(), "v1", first_verification)
            before = deepcopy(index)
            failed = {
                "format": 1,
                "version": "v2",
                "verified_at": "2026-12-29T06:46:00Z",
                "status": "failed",
                "checks": ["manifest"],
            }
            with self.assertRaises(BackupError):
                promote_success(index, "v2", failed)
            self.assertEqual(index, before)

            with self.assertRaises(BackupError):
                promote_success(index, "v1", first_verification)
            self.assertEqual(index, before)

    def test_index_rejects_unknown_pointer_and_inconsistent_order(self):
        bad = {
            "format": 1,
            "current": "v2",
            "previous": None,
            "versions": ["v1"],
        }
        with self.assertRaises(BackupError):
            validate_index(bad)
        bad = {
            "format": 1,
            "current": "v1",
            "previous": "v1",
            "versions": ["v1"],
        }
        with self.assertRaises(BackupError):
            validate_index(bad)

    def test_index_rejects_case_insensitive_duplicate_versions(self):
        bad = {
            "format": 1,
            "current": "V1",
            "previous": "v1",
            "versions": ["v1", "V1"],
        }
        with self.assertRaises(BackupError) as caught:
            validate_index(bad)
        self.assertIn("重复", str(caught.exception))

        with tempfile.TemporaryDirectory() as tmp:
            _, verification = make_version(Path(tmp) / "V1", "V1")
            index = {
                "format": 1,
                "current": "v1",
                "previous": None,
                "versions": ["v1"],
            }
            with self.assertRaises(BackupError) as caught:
                promote_success(index, "V1", verification)
            self.assertIn("重复", str(caught.exception))

    def test_read_index_rejects_missing_or_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = Path(tmp) / "storage"
            with self.assertRaises(BackupError):
                read_index(storage)
            write(storage / "index.json", "{not json")
            with self.assertRaises(BackupError):
                read_index(storage)
            with self.assertRaises(BackupError):
                write_index(storage, new_index())


if __name__ == "__main__":
    unittest.main()
