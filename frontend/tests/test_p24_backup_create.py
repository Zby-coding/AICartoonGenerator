"""Exercise backup creation with a real repository and isolated storage."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from manai import backup, backup_format as fmt, delivery

PRIVATE_PAYLOADS = ("model.tflite", "flax_model.msgpack", "sessionstore.jsonlz4")


class BackupCreateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.repo, self.store = base / "repo", base / "private"
        self.library, self.package = base / "library.zip", base / "package"
        project = dict(title="测试", idea="", role="", look="", shots=[],
                       index=0, type=0, engine=0, ratio=0, step=0)
        with ZipFile(self.library, "w") as z:
            z.writestr("manifest.json", json.dumps(dict(
                format=1, library=dict(list=[project], current=0), jobs={})))
        art = self.repo / "frontend/src/studio/art"
        art.mkdir(parents=True)
        for name in fmt.IMAGE_NAMES:
            (art / f"{name}.png").write_bytes(name.encode())
        (self.repo / "frontend/package.json").write_text("{}")
        self.package.mkdir()
        files = []
        for name in ("index.html", "copy.html", "start.cmd"):
            path = self.package / name
            path.write_bytes(b"identical")
            files.append(dict(path=name, size=9, sha256=delivery.sha256(path)))
        (self.package / "manifest.json").write_text(json.dumps(dict(
            version=1, entry="index.html", launcher="start.cmd", files=files, missing=[])))
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture")
        (self.repo / "ignored.safetensors").write_bytes(b"untracked")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def create(self):
        return backup.create(self.library, self.package, self.store, root=self.repo)

    def test_create_and_preserve_history_on_failure(self):
        backend = self.repo / "backend"
        shutil.copytree(Path(backup.__file__).parent, backend / "manai",
                        ignore=shutil.ignore_patterns("__pycache__"))
        result = subprocess.run(
            [sys.executable, "-B", "-m", "manai", "backup", "create",
             "--library", str(self.library), "--delivery", str(self.package),
             "--storage", str(self.store)], cwd=backend, capture_output=True, encoding="utf8")
        self.assertEqual(result.returncode, 0, result.stderr)
        first = self.store / "versions" / fmt.read_index(self.store)["current"]
        manifest = fmt.validate_version(first)
        self.assertEqual(manifest["commit"]["head"], self.git("rev-parse", "HEAD"))
        self.git("bundle", "verify", str(first / fmt.CODE_FILE))
        self.assertEqual((first / fmt.LIBRARY_FILE).read_bytes(), self.library.read_bytes())
        for path in self.package.iterdir():
            self.assertEqual((first / "delivery" / path.name).read_bytes(), path.read_bytes())
        self.assertFalse(list(first.rglob("*.safetensors")))
        env = delivery.read_json(first / fmt.ENVIRONMENT_FILE)
        self.assertEqual(env["commit"], manifest["commit"])
        for item in env["images"]:
            self.assertEqual(delivery.sha256(first / "frontend/art" / Path(item["path"]).name),
                             item["sha256"])
        second = self.create()
        index = fmt.read_index(self.store)
        self.assertEqual((index["current"], index["previous"]), (second.name, first.name))
        for target, error in [(backup.shutil, "copyfile"), (backup.archive, "restore"),
                              (fmt, "write_index")]:
            with self.subTest(error), patch.object(target, error, side_effect=OSError("disk full")):
                with self.assertRaisesRegex((ValueError, OSError), "disk full"):
                    self.create()
                self.assertEqual(fmt.read_index(self.store), index)
                self.assertEqual(set((self.store / "versions").iterdir()), {first, second})

    def test_error_after_index_replace_returns_success(self):
        first = self.create()
        replace = os.replace

        def fail_after_replace(src, dst):
            replace(src, dst)
            if dst == self.store / fmt.INDEX_NAME:
                raise OSError("after replace")

        with patch.object(os, "replace", fail_after_replace):
            second = self.create()
        index = fmt.read_index(self.store)
        self.assertEqual(second, self.store / "versions" / index["current"])
        self.assertEqual(index["previous"], first.name)
        for version in index["versions"]:
            fmt.validate_version(self.store / "versions" / version)

    def test_storage_inside_successful_version_is_rejected_before_writes(self):
        first = self.create()
        index = fmt.read_index(self.store)
        before = set(first.rglob("*"))
        for storage in (first, first / "delivery" / "nested"):
            with self.subTest(storage), self.assertRaisesRegex(backup.BackupError, "版本目录"):
                backup.create(self.library, self.package, storage, root=self.repo)
        self.assertEqual(set(first.rglob("*")), before)
        self.assertEqual(fmt.read_index(self.store), index)
        fmt.validate_version(first)

    def test_manifest_is_not_a_delivery_payload(self):
        self.create()
        self.create()
        index = fmt.read_index(self.store)
        manifest = self.package / "manifest.json"
        data = delivery.read_json(manifest)
        manifest.write_text(json.dumps({**data, "launcher": data["entry"]}))
        with self.assertRaisesRegex(ValueError, "launcher"):
            self.create()
        self.assertEqual(fmt.read_index(self.store), index)
        for key in ("entry", "launcher"):
            manifest.write_text(json.dumps({**data, key: "manifest.json"}))
            with self.assertRaisesRegex(ValueError, key):
                self.create()
        for record in data["files"]:
            (self.package / record["path"]).unlink()
        manifest.write_text(json.dumps(dict(version=1, files=[], entry="manifest.json",
                                            launcher="manifest.json")))
        with self.assertRaisesRegex(ValueError, "entry"):
            self.create()
        self.assertEqual(fmt.read_index(self.store), index)
        self.assertEqual(sorted(p.name for p in (self.store / "versions").iterdir()),
                         sorted(index["versions"]))

    def test_image_links_rejected_before_environment_manifest(self):
        art = self.repo / "frontend/src/studio/art"
        image = art / "keyart.png"
        external = self.repo.parent / "private.png"
        image.rename(external)
        image.symlink_to(external)
        with patch.object(backup, "_clean_head", return_value=self.git("rev-parse", "HEAD")), \
                patch.object(delivery, "build_manifest", side_effect=AssertionError("read images")):
            with self.subTest("file"), self.assertRaisesRegex(ValueError, "keyart.png"):
                self.create()
            image.unlink()
            external.rename(image)
            outside = self.repo.parent / "outside"
            art.rename(outside)
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(outside), str(art))
            else:
                art.symlink_to(outside, target_is_directory=True)
            with self.subTest("directory"), self.assertRaisesRegex(ValueError, "art"):
                self.create()

    def test_dirty_tracked_file(self):
        (self.repo / "frontend/package.json").write_text('{"changed":true}')
        self.git("add", ".")
        with self.assertRaisesRegex(ValueError, "工作树"):
            self.create()

    def test_inside_repo(self):
        self.store = self.repo / "backup"
        with self.assertRaisesRegex(ValueError, "仓库"):
            self.create()
        self.assertFalse(self.store.exists())

    def test_missing_delivery_file(self):
        (self.package / "copy.html").unlink()
        with self.assertRaisesRegex(ValueError, "copy.html"):
            self.create()
        self.assertFalse((self.store / "index.json").exists())

    def test_credential_library_rejected_before_open(self):
        self.create()
        self.create()
        index = fmt.read_index(self.store)
        credential = self.library.rename(self.library.with_name("Cookies"))
        names = ["Cookies"]
        if os.name == "nt":
            names.extend(["Cookies.", "Cookies ", "Cookies::$DATA"])
        for name in names:
            self.library = credential.with_name(name)
            with self.subTest(name), patch.object(backup, "is_zipfile", side_effect=AssertionError("opened")), \
                    self.assertRaisesRegex(ValueError, "Cookies"):
                self.create()
            self.assertEqual(fmt.read_index(self.store), index)

    def test_invalid_library(self):
        self.library.write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "library.zip"):
            self.create()

    def test_invalid_project_graph_is_not_promoted(self):
        with ZipFile(self.library, "w") as z:
            z.writestr("manifest.json", "{}")
        with self.assertRaisesRegex(ValueError, "项目库.zip"):
            self.create()
        self.assertFalse((self.store / "index.json").exists())
        self.assertEqual(list((self.store / "versions").iterdir()), [])

    def test_delivery_checksum(self):
        (self.package / "index.html").write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError, "SHA-256.*index.html"):
            self.create()
        self.assertFalse((self.store / "index.json").exists())

    def test_forbidden_delivery_files_are_rejected_before_copy(self):
        self.create()
        self.create()
        index = fmt.read_index(self.store)
        manifest = self.package / "manifest.json"
        data = delivery.read_json(manifest)
        for name in ("model.safetensors", "Cookies", "Login Data", "pytorch_model.bin",
                     "Login Data For Account", "python311.dll", "model.weights.h5", "logins-backup.json",
                     "model.keras", "signons.sqlite", "libpython3.11.so.1.0",
                     "yolov3.weights", "model.ckpt.data-00000-of-00001",
                     "ckpt-1.data-00000-of-00001", "variables/variables.data-00000-of-00001",
                     "model.ckpt-1000.data-00000-of-00001", *PRIVATE_PAYLOADS):
            with self.subTest(name):
                path = self.package / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"private")
                record = dict(path=name, size=7, sha256=delivery.sha256(path))
                manifest.write_text(json.dumps({**data, "files": data["files"] + [record]}))
                with patch.object(delivery, "sha256", side_effect=AssertionError("hashed")), \
                        patch.object(shutil, "copyfile", side_effect=AssertionError("copied")), \
                        self.assertRaisesRegex(ValueError, name):
                    self.create()
                self.assertEqual(fmt.read_index(self.store), index)
                path.unlink()

    def test_private_payloads_in_history_preserve_existing_pointers(self):
        self.create()
        self.create()
        index = fmt.read_index(self.store)
        base = self.git("rev-parse", "HEAD")
        for name in PRIVATE_PAYLOADS:
            with self.subTest(name):
                self.git("checkout", "-q", "--detach", base)
                (self.repo / name).write_bytes(b"private")
                self.git("add", "--", name)
                self.git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", name)
                with self.assertRaisesRegex(ValueError, name):
                    self.create()
                self.assertEqual(fmt.read_index(self.store), index)

    def test_prohibited_file_in_git_history_is_rejected(self):
        first = self.create()
        index = fmt.read_index(self.store)
        (self.repo / "model.safetensors").write_bytes(b"weights")
        self.git("add", "model.safetensors")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "add weights")
        (self.repo / "model.safetensors").rename(self.repo / "assets.dat")
        self.git("add", "--", "model.safetensors", "assets.dat")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "rename weights")
        with self.assertRaisesRegex(ValueError, "model.safetensors"):
            self.create()
        self.assertEqual(fmt.read_index(self.store), index)
        self.assertEqual(set((self.store / "versions").iterdir()), {first})
        fmt.validate_version(first)

    def test_prohibited_file_introduced_by_merge_is_rejected(self):
        base = self.git("branch", "--show-current")
        self.git("checkout", "-qb", "side")
        (self.repo / "side.txt").write_text("side")
        self.git("add", "side.txt")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "side")
        self.git("checkout", "-q", base)
        (self.repo / "base.txt").write_text("base")
        self.git("add", "base.txt")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "base")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org",
                 "merge", "--no-ff", "--no-commit", "side")
        (self.repo / "model.safetensors").write_bytes(b"weights")
        self.git("add", "model.safetensors")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-qm", "merge")
        with self.assertRaisesRegex(ValueError, "model.safetensors"):
            self.create()

    @unittest.skipUnless(os.name == "nt", "Windows ACL")
    def test_new_stage_uses_private_permissions_before_copy(self):
        def make_stage(**options):
            stage = tempfile.mkdtemp(**options)
            subprocess.run(["icacls", stage, "/grant", "*S-1-5-18:(OI)(CI)F"],
                           check=True, capture_output=True)
            return stage

        copyfile = shutil.copyfile

        def checked_copy(source, destination, **options):
            if source == self.library:
                grants = subprocess.check_output([
                    "powershell.exe", "-NoProfile", "-Command",
                    "[IO.DirectoryInfo]::new($PWD.Path).GetAccessControl()"
                    ".GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])"
                    ".IdentityReference.Value"], cwd=destination.parent.parent, text=True)
                self.assertTrue(grants.strip())
                self.assertNotIn("S-1-5-18", grants.splitlines())
            return copyfile(source, destination, **options)

        with patch.object(backup, "mkdtemp", make_stage), patch.object(shutil, "copyfile", checked_copy):
            first = self.create()
        self.create()
        self.assertEqual(fmt.read_index(self.store)["previous"], first.name)

    def test_existing_version_permissions_are_revalidated(self):
        first = self.create()
        index = fmt.read_index(self.store)
        if os.name == "nt":
            subprocess.run(["icacls", str(first), "/grant", "*S-1-1-0:(OI)(CI)R"],
                           check=True, capture_output=True)
        else:
            first.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "权限"):
            self.create()
        self.assertEqual(fmt.read_index(self.store), index)
        fmt.validate_version(first)

    def test_nested_version_directories_are_revalidated(self):
        first = self.create()
        index = fmt.read_index(self.store)
        nested = (first / fmt.LIBRARY_FILE).parent
        if os.name == "nt":
            subprocess.run(["icacls", str(nested), "/grant", "*S-1-1-0:(OI)(CI)R"],
                           check=True, capture_output=True)
        else:
            nested.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "权限") as failure:
            self.create()
        self.assertIn(str(nested), str(failure.exception))
        self.assertEqual(fmt.read_index(self.store), index)
        fmt.validate_version(first)

    def test_permissions(self):
        self.store.mkdir(mode=0o755)
        if os.name != "nt":
            self.store.chmod(0o755)
        else:
            subprocess.run(["icacls", str(self.store), "/grant", "*S-1-1-0:(OI)(CI)R"],
                           check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, "权限"):
            self.create()
        self.assertFalse((self.store / "versions").exists())
