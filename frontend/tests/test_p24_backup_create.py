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


class BackupCreateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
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
        manifest = self.package / "manifest.json"
        data = delivery.read_json(manifest)
        for name in ("model.safetensors", "Cookies", "Login Data"):
            with self.subTest(name):
                path = self.package / name
                path.write_bytes(b"private")
                record = dict(path=name, size=7, sha256=delivery.sha256(path))
                manifest.write_text(json.dumps({**data, "files": data["files"] + [record]}))
                with self.assertRaisesRegex(ValueError, name):
                    self.create()
                self.assertFalse(self.store.exists())
                path.unlink()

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
