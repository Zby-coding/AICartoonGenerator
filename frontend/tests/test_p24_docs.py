"""Check the backup guide and exercise its commands on a disposable project."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_p23_delivery import fixture
from test_p23_docs import ROOT, run_check
import test_p24_backup_create as fixtures


GUIDE = Path("asset/docs/03-开发与运行/P2.4-BACKUP.md")


class BackupGuideTest(unittest.TestCase):
    def test_guide_workflow(self):
        guide = (ROOT / GUIDE).read_text("utf8").splitlines()
        self.assertIn("python -m manai backup --help", guide)
        self.assertIn("npm run test:p24", guide)
        result = run_check(ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)

        sample = fixtures.BackupCreateTest()
        self.addCleanup(sample.doCleanups)
        sample.setUp()
        fixture(sample.repo)
        backend = sample.repo / "backend"
        shutil.copytree(ROOT / "backend/manai", backend / "manai",
                        ignore=shutil.ignore_patterns("__pycache__"))
        out = sample.repo.parent / "恢复副本"
        paths = {"$library": sample.library, "$delivery": backend / "runs/delivery",
                 "$storage": sample.store, "$out": out}

        def run(command):
            self.assertIn(f"python -m manai {command}", guide)
            args = [paths.get(arg, arg) for arg in command.split()]
            result = subprocess.run([sys.executable, "-B", "-m", "manai", *args],
                                    cwd=backend, capture_output=True, encoding="utf8")
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        run("delivery package --source runs/story-polish --reviews runs/p22-reviews --out $delivery")
        run("backup create --library $library --delivery $delivery --storage $storage")
        version, = (sample.store / "versions").iterdir()
        self.assertIn(f"current: {version.name}", run("backup list --storage $storage"))
        paths["$version"] = version
        run("backup verify $version")
        run("backup restore $version --out $out")
        self.assertEqual((out / "library/项目库.zip").read_bytes(), sample.library.read_bytes())
        self.assertTrue((out / "delivery/manifest.json").is_file())
        self.assertEqual(sample.git("-C", str(out / "repo"), "rev-parse", "HEAD"),
                         sample.git("rev-parse", "HEAD"))

    def test_invalid_command_and_option_report_the_line(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "frontend").mkdir()
            (root / "frontend/package.json").write_text("{}")
            guide = root / GUIDE
            guide.parent.mkdir(parents=True)
            guide.write_text("python -m manai backup verify $version\n"
                             "python -m manai backup typo $version\n"
                             "python -m manai backup list --storagge $storage\n")
            result = run_check(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("P2.4-BACKUP.md:1", result.stderr)
            self.assertIn("P2.4-BACKUP.md:2", result.stderr)
            self.assertIn("P2.4-BACKUP.md:3", result.stderr)
