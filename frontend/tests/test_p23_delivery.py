"""Package the comparison page and verify every reference stays inside the bundle."""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from manai.delivery import DeliveryError, package, validate_decisions  # noqa: E402


def write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    elif isinstance(data, str):
        path.write_text(data, encoding="utf8")
    else:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(root: Path) -> None:
    write(root / "backend/runs/story-polish/index.html",
          "<main><h1>复评</h1>"
          '<a href="../p22-pm/index.html">初次验收</a>'
          '<video src="studio/p1/result.mp4"></video>'
          '<a href="evidence.json">evidence</a></main></html>')
    write(root / "backend/runs/story-polish/evidence.json", {
        "films": [{"key": "A01"}],
        "items": {"A01-01": {"file": "../p22-studio-aaa/111/result.mp4"}},
        "human_review": False,
    })
    write(root / "backend/runs/story-polish/projects.json", {"list": [{"id": "p1"}]})
    write(root / "backend/runs/story-polish/decisions.json", {
        "version": 1,
        "decisions": [
            {"candidate": "A01-01-v1", "film": "A01", "shot": 1, "status": "rejected",
             "category": "技术不达标", "reason": "船首没有转向", "reviewer": "AI 复评", "date": "2026-12-29"},
            {"candidate": "A01-01-v2", "film": "A01", "shot": 1, "status": "adopted",
             "reason": "", "reviewer": "AI 复评", "date": "2026-12-29"},
        ],
    })
    write(root / "backend/runs/story-polish/studio/p1/job.json", {"status": "success"})
    write(root / "backend/runs/story-polish/studio/p1/result.mp4", b"studio-video")
    write(root / "backend/runs/story-polish/ui/first.png", b"png")
    write(root / "backend/runs/p22-reviews/验收总览.html",
          '<a href="technical-summary.json">t</a>'
          '<video src="../p22-studio-aaa/movie.mp4"></video>'
          '<img src="p22-studio-aaa/111-0.png">')
    write(root / "backend/runs/p22-reviews/technical-summary.json", {
        "batches": {"A01": {"serial": "p22-studio-aaa",
                            "production": "production-1.json", "media": "media-1.json"}},
    })
    write(root / "backend/runs/p22-reviews/p22-studio-aaa/111-0.png", b"frame")
    write(root / "backend/runs/p22-studio-aaa/movie.mp4", b"movie")
    write(root / "backend/runs/p22-studio-aaa/production-1.json", {"ok": True})
    write(root / "backend/runs/p22-studio-aaa/media-1.json", {"ok": True})
    write(root / "backend/runs/p22-studio-aaa/performance.json", {"jobs": 1})
    write(root / "backend/runs/p22-studio-aaa/111/result.mp4", b"clip")
    write(root / "backend/runs/p22-studio-aaa/111/job.json", {"status": "success"})
    write(root / "backend/runs/p22-studio-aaa/111/result.png", b"png")
    write(root / "backend/runs/p22-pm/index.html",
          '<a href="../../../asset/docs/05-验收与审计/P2.2-PM-ACCEPTANCE.md">doc</a>'
          '<video src="../p22-studio-aaa/111/result.mp4"></video>'
          '<img src="frames/f1.png">')
    write(root / "backend/runs/p22-pm/ratings.json", {"A01": 5})
    write(root / "backend/runs/p22-pm/frames/f1.png", b"pm")
    write(root / "asset/docs/05-验收与审计/P2.2-PM-ACCEPTANCE.md", "# 初次验收\n")


class DeliveryPackageTest(unittest.TestCase):
    def test_package_collects_references_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            fixture(root)
            source = root / "backend/runs/story-polish"
            reviews = root / "backend/runs/p22-reviews"
            out = Path(tmp) / "delivery"
            before = digest(source / "evidence.json")

            result = package(source=source, reviews=reviews, out=out, root=root)

            self.assertTrue((out / "backend/runs/story-polish/index.html").is_file())
            self.assertTrue((out / "打开对照页.cmd").is_file())
            for rel in (
                "backend/runs/p22-pm/index.html",
                "backend/runs/p22-pm/ratings.json",
                "backend/runs/p22-pm/frames/f1.png",
                "asset/docs/05-验收与审计/P2.2-PM-ACCEPTANCE.md",
                "backend/runs/p22-studio-aaa/movie.mp4",
                "backend/runs/p22-studio-aaa/111/result.mp4",
                "backend/runs/p22-studio-aaa/111/job.json",
                "backend/runs/p22-studio-aaa/111/result.png",
                "backend/runs/p22-studio-aaa/performance.json",
                "backend/runs/p22-studio-aaa/production-1.json",
                "backend/runs/p22-studio-aaa/media-1.json",
                "backend/runs/p22-reviews/technical-summary.json",
                "backend/runs/p22-reviews/p22-studio-aaa/111-0.png",
                "backend/runs/story-polish/decisions.json",
            ):
                self.assertTrue((out / rel).is_file(), rel)

            manifest = json.loads((out / "manifest.json").read_text("utf8"))
            self.assertEqual(manifest["entry"], "backend/runs/story-polish/index.html")
            self.assertEqual(manifest["missing"], [])
            self.assertEqual(manifest["counts"]["projects"], 1)
            self.assertEqual(manifest["counts"]["films"], 1)
            self.assertEqual(manifest["counts"]["decisions"], 2)
            by_path = {item["path"]: item for item in manifest["files"]}
            self.assertEqual(by_path["backend/runs/p22-studio-aaa/111/result.mp4"]["sha256"],
                             hashlib.sha256(b"clip").hexdigest())

            page = (out / "backend/runs/story-polish/index.html").read_text("utf8")
            self.assertIn("候选取舍记录", page)
            self.assertIn("船首没有转向", page)
            self.assertIn("退回", page)
            self.assertIn("技术不达标", page)

            self.assertEqual(digest(source / "evidence.json"), before)
            self.assertEqual(result["counts"]["decisions"], 2)

    def test_missing_reference_fails_and_names_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            fixture(root)
            (root / "backend/runs/p22-studio-aaa/111/result.mp4").unlink()
            out = Path(tmp) / "delivery"
            with self.assertRaises(DeliveryError) as caught:
                package(source=root / "backend/runs/story-polish",
                        reviews=root / "backend/runs/p22-reviews", out=out, root=root)
            message = str(caught.exception)
            self.assertIn("p22-studio-aaa/111/result.mp4", message)
            self.assertIn("evidence.json", message)
            self.assertFalse(out.exists())

    def test_custom_source_controls_entry_and_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            fixture(root)
            source = root / "backend/runs/custom-review"
            shutil.copytree(root / "backend/runs/story-polish", source)
            out = Path(tmp) / "delivery"

            result = package(
                source=source,
                reviews=root / "backend/runs/p22-reviews",
                out=out,
                root=root,
            )

            self.assertEqual(result["entry"], "backend/runs/custom-review/index.html")
            self.assertIn("custom-review", (out / "打开对照页.cmd").read_text("utf8"))
            self.assertIn(
                "候选取舍记录",
                (out / "backend/runs/custom-review/index.html").read_text("utf8"),
            )

    def test_zip_is_created_and_hash_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            fixture(root)
            out = Path(tmp) / "delivery"
            package(source=root / "backend/runs/story-polish",
                    reviews=root / "backend/runs/p22-reviews", out=out, root=root, archive=True)
            archive = out.with_suffix(".zip")
            self.assertTrue(archive.is_file())
            manifest = json.loads((out / "manifest.json").read_text("utf8"))
            self.assertEqual(manifest["zip"]["sha256"], digest(archive))
            with zipfile.ZipFile(archive) as zf:
                names = zf.namelist()
                self.assertIn("backend/runs/story-polish/index.html", names)
                self.assertIn("打开对照页.cmd", names)
                self.assertIn("manifest.json", names)

    def test_cli_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            fixture(root)
            out = Path(tmp) / "delivery"
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-m", "manai", "delivery", "package",
                 "--root", str(root),
                 "--source", str(root / "backend/runs/story-polish"),
                 "--reviews", str(root / "backend/runs/p22-reviews"),
                 "--out", str(out)],
                cwd=ROOT / "backend", capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((out / "manifest.json").is_file())


class DecisionsTest(unittest.TestCase):
    def valid(self):
        return {"version": 1, "decisions": [
            {"candidate": "A01-01-v1", "film": "A01", "shot": 1, "status": "rejected",
             "category": "技术不达标", "reason": "船首没有转向", "reviewer": "AI 复评", "date": "2026-12-29"},
        ]}

    def test_valid_decisions_pass(self):
        self.assertEqual(len(validate_decisions(self.valid())), 1)

    def test_rejected_requires_category_and_reason(self):
        data = self.valid()
        del data["decisions"][0]["category"]
        with self.assertRaises(DeliveryError):
            validate_decisions(data)
        data = self.valid()
        data["decisions"][0]["reason"] = " "
        with self.assertRaises(DeliveryError):
            validate_decisions(data)

    def test_unknown_status_or_category_rejected(self):
        data = self.valid()
        data["decisions"][0]["status"] = "maybe"
        with self.assertRaises(DeliveryError):
            validate_decisions(data)
        data = self.valid()
        data["decisions"][0]["category"] = "随便"
        with self.assertRaises(DeliveryError):
            validate_decisions(data)

    def test_duplicate_candidate_rejected(self):
        data = self.valid()
        data["decisions"].append(dict(data["decisions"][0]))
        with self.assertRaises(DeliveryError):
            validate_decisions(data)


if __name__ == "__main__":
    unittest.main()
