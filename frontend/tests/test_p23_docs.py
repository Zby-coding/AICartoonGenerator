"""Check that operational docs only reference existing npm scripts."""
from pathlib import Path
import json
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "frontend" / "tools" / "check-docs.mjs"


def run_check(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class CheckDocsTest(unittest.TestCase):
    def test_current_docs_pass(self):
        result = run_check(ROOT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unknown_script_fails_with_file_and_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontend").mkdir()
            (root / "frontend/package.json").write_text(
                json.dumps({"scripts": {"build": "node build.js"}}), encoding="utf8"
            )
            doc = root / "asset/docs/03-开发与运行/guide.md"
            doc.parent.mkdir(parents=True)
            doc.write_text(
                "# 指南\n\n运行 `npm run build`。\n\n再运行 `npm run nope`。\n",
                encoding="utf8",
            )
            result = run_check(root)
            self.assertNotEqual(result.returncode, 0)
            output = result.stdout + result.stderr
            self.assertIn("asset/docs/03-开发与运行/guide.md:5", output)
            self.assertIn("nope", output)

    def test_root_readme_is_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "frontend").mkdir()
            (root / "frontend/package.json").write_text(
                json.dumps({"scripts": {}}), encoding="utf8"
            )
            (root / "README.md").write_text("```\nnpm run ghost\n```\n", encoding="utf8")
            result = run_check(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("README.md:2", result.stdout + result.stderr)
            self.assertIn("ghost", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
