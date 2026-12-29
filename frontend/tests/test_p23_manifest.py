"""Build the delivery manifest and verify commit, images, models and runtime fields."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from manai.delivery import build_manifest  # noqa: E402


def write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, (dict, list)):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    else:
        path.write_text(data, encoding="utf8")


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout.strip()


class ManifestTest(unittest.TestCase):
    def test_manifest_contains_commit_images_models_and_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            images = {}
            for name in ("anime", "cards", "film", "keyart"):
                data = name.encode("utf8")
                write(root / f"frontend/src/studio/art/{name}.png", data)
                images[name] = hashlib.sha256(data).hexdigest()
            write(root / "frontend/package.json", {
                "dependencies": {"react": "18.3.1"},
                "devDependencies": {"vite": "5.4.21"},
            })
            write(root / "backend/models/weights.json", {
                "w.safetensors": {"size": 3, "sha256": "abc", "parts": []},
            })
            git(root, "init", "-q")
            git(root, "add", ".")
            git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "init")
            head = git(root, "rev-parse", "HEAD")

            out = Path(tmp) / "delivery"
            manifest = build_manifest(out, root=root)

            self.assertEqual(manifest["commit"]["head"], head)
            self.assertIs(manifest["commit"]["dirty"], False)
            self.assertEqual({item["name"]: item["sha256"] for item in manifest["images"]}, images)
            self.assertEqual(manifest["models"]["weights"][0]["name"], "w.safetensors")
            self.assertEqual(manifest["models"]["weights"][0]["sha256"], "abc")
            self.assertIn("python", manifest["runtime"])
            self.assertIn("node", manifest["runtime"])
            self.assertEqual(manifest["runtime"]["node_dependencies"]["react"], "18.3.1")
            self.assertIn("MANAI_COMFYUI", manifest["paths"])
            self.assertTrue((out / "delivery-manifest.json").is_file())
            self.assertTrue((out / "DELIVERY.md").is_file())
            text = (out / "delivery-manifest.json").read_text("utf8")
            self.assertNotIn("ghp_", text)
            self.assertNotIn("https://user:", text)

    def test_manifest_marks_dirty_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            for name in ("anime", "cards", "film", "keyart"):
                write(root / f"frontend/src/studio/art/{name}.png", name.encode())
            write(root / "frontend/package.json", {"dependencies": {}, "devDependencies": {}})
            write(root / "backend/models/weights.json", {})
            git(root, "init", "-q")
            git(root, "add", ".")
            git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "-m", "init")
            write(root / "untracked.txt", "dirty")

            manifest = build_manifest(Path(tmp) / "delivery", root=root)

            self.assertIs(manifest["commit"]["dirty"], True)

    def test_cli_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            for name in ("anime", "cards", "film", "keyart"):
                write(root / f"frontend/src/studio/art/{name}.png", name.encode())
            write(root / "frontend/package.json", {"dependencies": {}, "devDependencies": {}})
            write(root / "backend/models/weights.json", {})
            out = Path(tmp) / "delivery"
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-m", "manai", "delivery", "manifest",
                 "--root", str(root), "--out", str(out)],
                cwd=ROOT / "backend", capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((out / "delivery-manifest.json").is_file())


if __name__ == "__main__":
    unittest.main()
