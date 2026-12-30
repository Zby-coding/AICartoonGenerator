"""Exercise isolated recovery and the read-only success-version view."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_p24_backup_create as fixtures
from manai import backup, backup_format as fmt, delivery

BACKEND = Path(backup.__file__).resolve().parents[1]


class BackupRestoreTest(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.BackupCreateTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.create = fixture.create
        self.package = fixture.package
        self.repo = fixture.repo
        self.store = fixture.store
        self.out = self.store.parent / "out"
        self.lock = self.store / ".index.lock"

    def cli(self, *args, status=0):
        result = subprocess.run([sys.executable, "-B", "-m", "manai", "backup", *args],
                                cwd=BACKEND, capture_output=True, encoding="utf8")
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertFalse(result.stdout)
            return result.stderr
        return result.stdout

    def snapshot(self):
        return {p: p.read_bytes() if p.is_file() else None for p in self.store.rglob("*")}

    def test_backup_cli_help_and_errors(self):
        overview = self.cli("--help")
        for command, hint in (("create", "项目库"), ("verify", "版本目录"),
                              ("restore", "空目录"), ("list", "独立存储")):
            with self.subTest(command):
                self.assertIn(command, overview)
                self.assertIn(hint, self.cli(command, "--help"))
        for args in ((), ("unknown",), ("create",), ("verify",), ("restore", "v1", "--out"),
                     ("list", "--storage", "store", "--unknown")):
            with self.subTest(args):
                error = self.cli(*args, status=2)
                self.assertIn("参数", error)
                self.assertIn("--help", error)

    def test_previous_and_empty_destination(self):
        first = self.create()
        self.assertIn("previous: null", backup.list_versions(self.store))
        second = self.create()
        (self.store / ".stage-x").mkdir()
        (first.parent / "unknown").mkdir()
        self.lock.unlink()
        before = self.snapshot()
        listing = self.cli("list", "--storage", self.store)
        self.assertEqual(listing.strip(), backup.list_versions(self.store))
        self.assertIn(f"current: {second.name}", listing)
        self.assertIn(f"previous: {first.name}", listing)
        self.assertLess(listing.index(f"versions/{first.name} [previous]"),
                        listing.index(f"versions/{second.name} [current]"))
        self.assertNotIn("unknown", listing)
        self.assertNotIn(".stage-x", listing)
        self.cli("verify", first)
        manifest = backup.verify(first)
        nested = self.out / "new"
        self.cli("restore", first, "--out", nested)
        empty = self.out / "empty"
        empty.mkdir()
        backup.restore(first, empty)
        for target in (nested, empty):
            for record in manifest["files"]:
                self.assertEqual((target / record["path"]).read_bytes(),
                                 (first / record["path"]).read_bytes())
            self.assertEqual(backup._git(target / "repo", "rev-parse", "HEAD"),
                             manifest["commit"]["head"])
        self.assertEqual(before, self.snapshot())

    def test_invalid_index_is_never_repaired(self):
        self.store.mkdir()
        index = self.store / fmt.INDEX_NAME
        for data in (None, "{", "{}"):
            if data:
                index.write_text(data)
            before = self.snapshot()
            self.assertIn("index.json", self.cli("list", "--storage", self.store, status=1))
            self.assertEqual(before, self.snapshot())
        fmt._write_json(index, fmt.new_index())
        self.assertIn("current: null", backup.list_versions(self.store))
        self.assertFalse(self.lock.exists())

    def test_restore_protects_reserved_paths_without_a_valid_index(self):
        root = self.create()
        self.lock.unlink()
        index = self.store / fmt.INDEX_NAME
        index.write_bytes(b"{")
        before = self.snapshot()
        with self.assertRaisesRegex(backup.BackupError, "存储索引或锁"):
            backup.restore(root, self.lock / "out")
        self.assertEqual(before, self.snapshot())
        index.unlink()
        for path in (self.lock, index):
            with self.subTest(path=path), self.assertRaisesRegex(backup.BackupError, "存储索引或锁"):
                backup.restore(root, path / "out")
            self.assertFalse(path.exists())

    def test_reject_unsafe_targets_and_invalid_source(self):
        root = self.create()
        self.out.mkdir()
        hidden = self.out / ".keep"
        hidden.write_bytes(b"keep")
        self.cli("restore", root, "--out", self.out, status=1)
        self.assertEqual(hidden.read_bytes(), b"keep")
        link = self.out.parent / "link"
        empty = self.out.parent / "empty"
        empty.mkdir()
        link.symlink_to(empty, target_is_directory=True)
        self.lock.unlink()
        targets = [link, hidden, root / "nested" / "out", self.lock]
        if sys.platform == "win32":
            import _winapi
            junction = self.out.parent / "junction"
            _winapi.CreateJunction(str(empty), str(junction))
            targets.append(junction)
        for target in targets:
            with self.subTest(target), self.assertRaises(ValueError):
                backup.restore(root, target)
        self.assertFalse((root / "nested").exists())
        self.assertFalse(self.lock.exists())
        path = root / fmt.IMAGE_FILES[0]
        path.write_bytes(b"X" + path.read_bytes()[1:])
        self.assertIn("摘要", self.cli("verify", root, status=1))
        path.unlink()
        with self.assertRaisesRegex(ValueError, fmt.IMAGE_FILES[0]):
            backup.restore(root, empty / "missing")
        self.assertEqual(list(empty.iterdir()), [])

    def test_redirected_temp_never_writes_to_storage(self):
        root = self.create()
        for directory in (root / "library", self.store):
            env = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(directory))
            with self.subTest(directory=directory), patch.dict(os.environ, env), \
                    patch.object(tempfile, "tempdir", None), patch("os.open", wraps=os.open) as opened, \
                    patch("os.mkdir", wraps=os.mkdir) as created:
                backup.verify(root)
                writes = [args[0] for args, _ in opened.call_args_list if args[1] & os.O_CREAT]
                writes.extend(args[0] for args, _ in created.call_args_list)
                self.assertFalse([p for p in writes if Path(p).resolve().is_relative_to(self.store)])

    def test_verification_temp_avoids_other_versions_without_valid_index(self):
        previous = self.create()
        current = self.create()
        self.lock.unlink()
        index = self.store / fmt.INDEX_NAME
        for directory, data in ((previous, b"{"), (self.store, b"{}"), (previous / "library", None)):
            if data is None:
                index.unlink()
            else:
                index.write_bytes(data)
            before = self.snapshot()
            env = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(directory))
            with self.subTest(directory=directory), patch.dict(os.environ, env), \
                    patch.object(backup.archive, "restore", wraps=backup.archive.restore) as restore:
                backup.verify(current)
                backup.restore(current, self.out / directory.name)
                self.assertEqual(restore.call_count, 2)
                for call in restore.call_args_list:
                    self.assertFalse(call.args[0].root.is_relative_to(self.store))
                self.assertEqual(before, self.snapshot())

    def test_copied_version_under_versions_directory_can_verify(self):
        root = self.create()
        copied = self.out / "versions" / root.name
        shutil.copytree(root, copied)
        env = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(self.out))
        with patch.dict(os.environ, env), patch.object(backup.archive, "restore",
                                                       wraps=backup.archive.restore) as restore:
            backup.verify(copied)
        self.assertTrue(restore.call_args.args[0].root.is_relative_to(self.out))

    def test_redirected_temp_never_writes_to_restore_destination(self):
        root = self.create()
        self.out.mkdir()
        library = root / fmt.LIBRARY_FILE
        data = b"corrupt zip"
        library.write_bytes(data)
        manifest = delivery.read_json(root / fmt.MANIFEST_NAME)
        record = next(item for item in manifest["files"] if item["path"] == fmt.LIBRARY_FILE)
        record.update(size=len(data), sha256=delivery.sha256(library))
        fmt._write_json(root / fmt.MANIFEST_NAME, manifest)
        visible = []

        def observe(jobs, stream):
            visible.extend(self.out.iterdir())
            raise ValueError("corrupt zip")

        env = dict.fromkeys(("TMPDIR", "TEMP", "TMP"), str(self.out))
        with patch.dict(os.environ, env), patch.object(tempfile, "tempdir", None), \
                patch.object(backup.archive, "restore", observe):
            with self.assertRaisesRegex(backup.BackupError, fmt.LIBRARY_FILE):
                backup.restore(root, self.out)
        self.assertEqual(visible, [])
        self.assertEqual(list(self.out.iterdir()), [])

    def test_unrelated_manifest_filename_does_not_block_destination(self):
        root = self.create()
        parent = self.out.parent / "unrelated"
        parent.mkdir()
        (parent / fmt.MANIFEST_NAME).write_text("{}", encoding="utf8")
        target = parent / "restored"
        backup.restore(root, target)
        self.assertEqual(backup._git(target / "repo", "rev-parse", "HEAD"),
                         delivery.read_json(root / fmt.MANIFEST_NAME)["commit"]["head"])

    def test_restore_preserves_empty_delivery_directories(self):
        empty = self.package / "empty" / "nested"
        empty.mkdir(parents=True)
        root = self.create()
        self.assertTrue((root / fmt.DELIVERY_DIR / "empty" / "nested").is_dir())
        for out, existed in ((self.out, True), (self.out / "new", False)):
            if existed:
                out.mkdir()
            with self.subTest(existed=existed):
                backup.restore(root, out)
                self.assertTrue((out / fmt.DELIVERY_DIR / "empty" / "nested").is_dir())

    def test_version_ancestors_do_not_require_verification_record(self):
        root = self.create()
        missing = self.out.parent / root.name
        inflight = self.store / ".stage-inflight"
        shutil.copytree(root, missing)
        shutil.copytree(root, inflight)
        for ancestor in (missing, inflight):
            (ancestor / fmt.VERIFICATION_NAME).unlink()
            target = ancestor / "nested" / "restore"
            with self.subTest(ancestor=ancestor.name), \
                    self.assertRaisesRegex(backup.BackupError, "版本目录"):
                backup.restore(root, target)
            self.assertFalse((ancestor / "nested").exists())

    def test_damaged_version_and_unfinished_stage_are_protected(self):
        root = self.create()
        damaged = self.out.parent / root.name
        shutil.copytree(root, damaged)
        (damaged / fmt.CODE_FILE).unlink()
        stage = self.store / ".stage-starting"
        stage.mkdir()
        for target in (damaged / "nested", stage / "nested", stage):
            with self.subTest(target=target), self.assertRaisesRegex(backup.BackupError, "版本目录"):
                backup.restore(root, target)
        self.assertFalse((damaged / "nested").exists())
        self.assertEqual(list(stage.iterdir()), [])

    def test_registered_damaged_version_is_protected(self):
        old = self.create()
        current = self.create()
        self.lock.unlink()
        manifest = old / fmt.MANIFEST_NAME
        for damaged in (None, b"{", b"{}"):
            if damaged is None:
                manifest.unlink()
            else:
                manifest.write_bytes(damaged)
            target = old / "nested" / "restore"
            with self.subTest(damaged=damaged), \
                    self.assertRaisesRegex(backup.BackupError, "版本目录"):
                backup.restore(current, target)
            self.assertFalse((old / "nested").exists())
        self.assertFalse(self.lock.exists())

    def test_recovery_ignores_global_hooks_and_remote_name(self):
        root = self.create()
        home = self.out.parent
        hook = home / "post-checkout"
        marker = home / "ran"
        hook.write_text('#!/bin/sh\ntouch "$HOME/ran"\n', encoding="utf8")
        hook.chmod(0o700)
        (home / ".gitconfig").write_text(
            f'[core]\n hooksPath = "{home.as_posix()}"\n[clone]\n defaultRemoteName = other\n',
            encoding="utf8")
        with patch.dict(os.environ, HOME=str(home)):
            backup.verify(root)
            self.assertFalse(marker.exists())
            backup.restore(root, self.out)
            self.assertFalse(marker.exists())
            self.assertEqual(backup._git(self.out / "repo", "remote"), "origin")

    def test_recovery_ignores_external_git_directory(self):
        root = self.create()
        external = self.repo / ".git"
        before = {p: p.read_bytes() for p in external.rglob("*") if p.is_file()}
        with patch.dict(os.environ, GIT_DIR=str(external)):
            backup.verify(root)
            backup.restore(root, self.out)
        self.assertEqual(before, {p: p.read_bytes() for p in external.rglob("*") if p.is_file()})
        self.assertEqual(backup._git(self.out / "repo", "remote", "get-url", "origin"),
                         str(self.out / fmt.CODE_FILE))

    def test_metadata_errors_identify_file_and_reason(self):
        root = self.create()
        for name, reason in [(fmt.MANIFEST_NAME, "成功版本不能来自有改动的工作树"),
                             (fmt.VERIFICATION_NAME, "验证时间 不是有效 ISO 8601 时间")]:
            path = root / name
            original = path.read_bytes()
            data = delivery.read_json(path)
            if name == fmt.MANIFEST_NAME:
                data["commit"]["dirty"] = True
            else:
                data["verified_at"] = "invalid"
            fmt._write_json(path, data)
            with self.subTest(name), self.assertRaisesRegex(backup.BackupError, f"{name}.*{reason}"):
                backup.verify(root)
            path.write_bytes(original)

    def test_inner_checks_even_with_updated_digests(self):
        root = self.create()
        manifest = fmt.validate_version(root)
        env = delivery.read_json(root / fmt.ENVIRONMENT_FILE)
        head = manifest["commit"]["head"][:9]
        manifest["commit"]["head"] = env["commit"]["head"] = head

        def update(name, data):
            path = root / name
            path.write_bytes(data)
            record = next(r for r in manifest["files"] if r["path"] == name)
            record.update(size=len(data), sha256=delivery.sha256(path))
            fmt._write_json(root / fmt.MANIFEST_NAME, manifest)

        update(fmt.ENVIRONMENT_FILE, json.dumps(env).encode())
        backup.verify(root)
        for name, data in [(fmt.CODE_FILE, b"bad bundle"), (fmt.LIBRARY_FILE, b"bad zip"),
                           ("delivery/index.html", b"wrong"), (fmt.IMAGE_FILES[1], b"wrong"),
                           (fmt.ENVIRONMENT_FILE, json.dumps({**env, "commit": {"head": "bad"}}).encode()),
                           (fmt.ENVIRONMENT_FILE, json.dumps({**env, "images": []}).encode())]:
            original = (root / name).read_bytes()
            with self.subTest(name):
                update(name, data)
                with self.assertRaisesRegex(ValueError, name):
                    backup.verify(root)
                update(name, original)
        manifest["commit"]["head"] = env["commit"]["head"] = "0" * 40
        update(fmt.ENVIRONMENT_FILE, json.dumps(env).encode())
        with self.assertRaisesRegex(ValueError, fmt.CODE_FILE):
            backup.verify(root)

    def test_environment_commit_compares_resolved_head(self):
        root = self.create()
        manifest = fmt.validate_version(root)
        manifest["commit"]["head"] = manifest["commit"]["head"][:9]
        fmt._write_json(root / fmt.MANIFEST_NAME, manifest)
        backup.verify(root)
        path = root / fmt.ENVIRONMENT_FILE
        env = delivery.read_json(path)
        env["commit"]["head"] = "0" * 40
        fmt._write_json(path, env)
        record = next(item for item in manifest["files"] if item["path"] == fmt.ENVIRONMENT_FILE)
        record.update(size=path.stat().st_size, sha256=delivery.sha256(path))
        fmt._write_json(root / fmt.MANIFEST_NAME, manifest)
        with self.assertRaisesRegex(backup.BackupError, fmt.ENVIRONMENT_FILE):
            backup.verify(root)

    def test_concurrent_destination_entries_survive_rollback(self):
        root = self.create()
        for existed in (True, False):
            out = self.out / str(existed)
            if existed:
                out.mkdir(parents=True)
            keep = out / ".keep"
            nested = out / "library" / "unrelated"
            injected = False

            if existed:
                publish = backup._publish_entry

                def add_files(*args):
                    nonlocal injected
                    result = publish(*args)
                    if not injected and args[2] == "library":
                        keep.write_bytes(b"keep")
                        nested.write_bytes(b"other")
                        injected = True
                    return result

                replacement = patch.object(backup, "_publish_entry", side_effect=add_files)
            else:
                publish = backup._publish_directory

                def add_directory(*args):
                    nonlocal injected
                    result = publish(*args)
                    keep.write_bytes(b"keep")
                    nested.write_bytes(b"other")
                    injected = True
                    return result

                replacement = patch.object(backup, "_publish_directory",
                                           side_effect=add_directory)

            with self.subTest(existed=existed), replacement:
                with self.assertRaisesRegex(backup.BackupError, "恢复目标"):
                    backup.restore(root, out)
                self.assertEqual(set(out.rglob("*")), {keep, nested.parent, nested})
                self.assertEqual(keep.read_bytes(), b"keep")
                self.assertEqual(nested.read_bytes(), b"other")

    def test_destination_substitution_does_not_leave_published_copies(self):
        root = self.create()
        rename = Path.rename
        for existed in (True, False):
            out = self.out / f"substituted-{existed}"
            if existed:
                out.mkdir(parents=True)
            displaced = out.parent / f"displaced-{existed}"
            keep = out / ".keep"
            swapped = False

            def substitute(src, dst):
                nonlocal swapped
                result = rename(src, dst)
                if not swapped and ((dst == out and not existed)
                                    or (dst.parent == out and existed)):
                    try:
                        rename(out, displaced)
                    except PermissionError:
                        return result
                    out.mkdir()
                    keep.write_bytes(b"keep")
                    swapped = True
                return result

            failed = False
            with self.subTest(existed=existed), patch.object(Path, "rename", substitute):
                try:
                    backup.restore(root, out)
                except (backup.BackupError, OSError):
                    failed = True
                if swapped:
                    self.assertTrue(failed)
                    self.assertEqual(keep.read_bytes(), b"keep")
                    self.assertFalse(displaced.exists()
                                     and any(p.is_file() for p in displaced.rglob("*")))
                else:
                    self.assertFalse(failed)
                    self.assertFalse(displaced.exists())
                    self.assertTrue((out / "library" / "项目库.zip").is_file())

    @unittest.skipUnless(os.name == "posix", "exercises POSIX directory-fd operations")
    def test_posix_destination_substitution_stays_empty(self):
        root = self.create()
        rename = os.rename
        move_entry = backup._publish_entry
        publish_directory = backup._publish_directory
        for existed in (True, False):
            out = self.out / f"posix-substituted-{existed}"
            if existed:
                out.mkdir(parents=True)
            displaced = out.parent / f"posix-displaced-{existed}"
            swapped = False

            if existed:
                def substitute_entry(source, target, name):
                    nonlocal swapped
                    result = move_entry(source, target, name)
                    if not swapped:
                        rename(out, displaced)
                        out.mkdir()
                        swapped = True
                    return result

                replacement = patch.object(backup, "_publish_entry", side_effect=substitute_entry)
            else:
                def substitute_directory(stage, destination, parent):
                    nonlocal swapped
                    result = publish_directory(stage, destination, parent)
                    rename(out, displaced)
                    out.mkdir()
                    swapped = True
                    return result

                replacement = patch.object(backup, "_publish_directory",
                                           side_effect=substitute_directory)

            with self.subTest(existed=existed), replacement, \
                    self.assertRaisesRegex(backup.BackupError, "恢复目标"):
                backup.restore(root, out)
            self.assertTrue(swapped)
            self.assertEqual(list(out.iterdir()), [])
            if displaced.exists():
                self.assertEqual(list(displaced.iterdir()), [])

    def test_rollback_race_preserves_replacement_and_cleans_siblings(self):
        root = self.create()
        self.out.mkdir()
        victim = self.out / fmt.CODE_FILE
        saved = self.out.parent / "saved"
        remove = backup._remove_entry

        def race(parent, name, *args):
            if name == victim.name:
                victim.rename(saved)
                victim.write_bytes(b"other")
            if name in ("delivery", "library"):
                (self.out / name / "keep").touch()
            return remove(parent, name, *args)

        with patch.object(backup, "_remove_entry", race), \
                patch.object(backup, "_check_restored", side_effect=[None, ValueError("fail")]), \
                self.assertRaises(backup.BackupError) as caught:
            backup.restore(root, self.out)
        for name in ("delivery", "library"):
            self.assertIn(name, str(caught.exception))
        self.assertEqual(victim.read_bytes(), b"other")
        self.assertEqual({p.relative_to(self.out).as_posix() for p in self.out.rglob("*")},
                         {"code", fmt.CODE_FILE, "delivery", "delivery/keep", "library", "library/keep"})

    def test_final_head_check_detects_late_addition(self):
        root = self.create()
        check = backup._check_head
        keep = self.out / "late"

        def add(repo, head):
            check(repo, head)
            if repo.parent == self.out:
                keep.write_bytes(b"keep")

        with patch.object(backup, "_check_head", add), self.assertRaisesRegex(backup.BackupError, "恢复目标"):
            backup.restore(root, self.out)
        self.assertEqual(list(self.out.iterdir()), [keep])

    def check_mount_restore(self):
        root = self.create()
        self.out.mkdir()
        publish = backup._publish_entry

        def same_volume(source, target, name):
            path = source if isinstance(source, Path) else source.location()
            self.assertTrue(path.is_relative_to(self.out))
            publish(source, target, name)

        with patch.object(backup, "_publish_entry", same_volume):
            with patch.object(backup, "_check_restored", side_effect=[None, ValueError("bad copy")]), \
                    self.assertRaisesRegex(ValueError, "bad copy"):
                backup.restore(root, self.out)
            self.assertEqual(list(self.out.iterdir()), [])
            backup.restore(root, self.out)
        self.assertEqual({p.name for p in self.out.iterdir()},
                         {"repo", "library", "delivery", "environment", "frontend", "code"})

    def test_mount_point_stages_on_target_filesystem(self):
        with patch.object(os.path, "ismount", return_value=True):
            self.check_mount_restore()

    @unittest.skipUnless(sys.platform == "linux", "Linux mountinfo bind-mount detection")
    def test_same_device_bind_mount_stages_on_target_filesystem(self):
        with patch.object(os.path, "ismount", return_value=False), \
                patch.object(backup, "_mount_points", return_value={str(self.out.resolve())}):
            self.check_mount_restore()

    def test_windows_final_path_preserves_volume_guid(self):
        volume = r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\restore"
        self.assertEqual(backup._windows_final_path(volume), volume)
        self.assertEqual(backup._windows_final_path(r"\\?\C:\restore"), r"C:\restore")
        self.assertEqual(backup._windows_final_path(r"\\?\UNC\server\share\restore"),
                         r"\\server\share\restore")

    def test_parent_rename_during_staging_is_anchored(self):
        root = self.create()
        layout = backup._restore_layout
        for existed in (True, False):
            parent = self.out / f"staging-parent-{existed}"
            parent.mkdir(parents=True)
            out = parent / "target"
            if existed:
                out.mkdir()
            moved = parent.with_name(parent.name + "-moved")
            renamed = False

            def rename_parent(version, stage):
                nonlocal renamed
                try:
                    parent.rename(moved)
                except PermissionError:
                    pass
                else:
                    renamed = True
                    parent.mkdir()
                    if existed:
                        out.mkdir()
                return layout(version, stage)

            failed = False
            with self.subTest(existed=existed), \
                    patch.object(backup, "_restore_layout", side_effect=rename_parent):
                try:
                    backup.restore(root, out)
                except backup.BackupError:
                    failed = True
            if renamed:
                self.assertTrue(failed)
                self.assertEqual(set(moved.iterdir()), {moved / "target"} if existed else set())
                self.assertEqual(list(parent.iterdir()), [out] if existed else [])
                self.assertTrue(not existed or list(out.iterdir()) == [])
            else:
                self.assertFalse(failed)
                self.assertEqual(list(parent.iterdir()), [out])
                self.assertTrue((out / "library" / "项目库.zip").is_file())

    @unittest.skipUnless(os.name == "posix", "POSIX non-replacing publication")
    def test_posix_concurrent_empty_directory_is_preserved(self):
        root = self.create()
        for existed in (True, False):
            out = self.out / str(existed)
            if existed:
                out.mkdir(parents=True)
            method = "_publish_entry" if existed else "_publish_directory"
            publish = getattr(backup, method)
            created = {}

            def collide(*args):
                path = out / args[2] if existed else out
                path.mkdir()
                created[path] = path.stat()
                publish(*args)

            with self.subTest(existed=existed), patch.object(backup, method, collide), \
                    self.assertRaises(FileExistsError):
                backup.restore(root, out)
            for path, info in created.items():
                self.assertTrue(os.path.samestat(info, path.stat()))
                self.assertEqual(list(path.iterdir()), [])

    @unittest.skipUnless(os.name == "posix", "POSIX parent descriptor")
    def test_posix_parent_rename_cleans_stage(self):
        root = self.create()
        self.out.mkdir()
        moved = self.out.with_name("moved")
        publish = backup._publish_directory

        def displace(*args):
            self.out.rename(moved)
            publish(*args)

        with patch.object(backup, "_publish_directory", displace), \
                self.assertRaises((backup.BackupError, OSError)):
            backup.restore(root, self.out / "new")
        self.assertEqual(list(moved.iterdir()), [])

    def test_staging_cleanup_failure_rolls_back_publication(self):
        root = self.create()
        self.out.mkdir()
        cleanup = tempfile.TemporaryDirectory.cleanup

        def fail_cleanup(temp):
            cleanup(temp)
            if Path(temp.name).parent.resolve() == self.out.parent:
                raise OSError("staging cleanup failed")

        with patch.object(tempfile.TemporaryDirectory, "cleanup", fail_cleanup):
            with self.assertRaisesRegex(OSError, "staging cleanup failed"):
                backup.restore(root, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_failed_move_rolls_back_empty_directory(self):
        root = self.create()
        self.out.mkdir()
        before = set(self.out.parent.iterdir())
        publish = backup._publish_entry
        mkdir = os.mkdir
        full = False
        moved = 0

        def allocate(path, *args, **kwargs):
            if full:
                raise OSError("disk full")
            return mkdir(path, *args, **kwargs)

        def fail_second_move(*args):
            nonlocal full, moved
            moved += 1
            if moved == 2:
                full = True
                raise OSError("disk full")
            return publish(*args)

        with patch.object(backup, "_publish_entry", side_effect=fail_second_move), \
                patch.object(os, "mkdir", allocate):
            with self.assertRaisesRegex(OSError, "disk full"):
                backup.restore(root, self.out)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(before, set(self.out.parent.iterdir()))

        with patch.object(backup, "_check_restored", side_effect=[None, ValueError("bad copy")]):
            with self.assertRaisesRegex(ValueError, "bad copy"):
                backup.restore(root, self.out / "new")
        self.assertEqual(list(self.out.iterdir()), [])
