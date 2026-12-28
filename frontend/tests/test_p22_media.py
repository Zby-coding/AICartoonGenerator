"""Audit a completed queue export without writing inside its source directory."""
import json
from pathlib import Path
import tempfile
import unittest

from test_p22_batch import Renderer, host, create, execute
from p22_catalog import Batch
from p22_media import MediaError, audit, compare


class MediaBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = create(Path(temp.name), dict(story="雨停。云开。", character="小舟", style="film",
            ratio="9:16", model="wan", select=[2, 1],
            shots=[dict(prompt="雨停", caption="雨停了。"), dict(prompt="云开", caption="云开了。")]))
        execute(cls.root, service=lambda path: host(path, renderer=Renderer(path)))

    def test_missing_preview_is_explicit_and_cannot_pass_standard(self):
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        report = audit(self.root)
        self.assertEqual(report["status"], "incomplete", report)
        self.assertEqual(report["exports"][0]["frames"], 240)
        self.assertEqual([row["number"] for row in report["exports"][0]["shots"]], [2, 1])
        self.assertEqual(len(report["sources"]), 2)
        self.assertFalse(report["formal_pass"])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob("*")})

    def test_wrong_adopted_version_is_located_by_original_number(self):
        manifest = self.root/"acceptance.json"
        original = manifest.read_bytes()
        try:
            data = json.loads(original)
            shots = data["attempts"]["export"][-1]["request"]["shots"]
            shots[0]["clip"] = shots[1]["clip"]
            manifest.write_text(json.dumps(data), encoding="utf8")
            report = audit(self.root)
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["errors"][0]["number"], 2)
            self.assertIn("采用", report["errors"][0]["reason"])
        finally:
            manifest.write_bytes(original)

    def test_standard_studio_requires_five_seconds_and_preview_within_each_shot(self):
        batch = Batch(self.root)
        edition, = batch.editions
        cut = edition["cut"]
        batch.studio = True
        batch.data.update(cut=cut, versions={}, shots={}, preview=[])
        for i, (number, shot) in enumerate(zip(edition["numbers"], cut["shots"])):
            batch.data["versions"][str(number)] = [1]
            batch.data["shots"][str(number)] = dict(board=shot["board"], takes=[shot["clip"]])
            batch.data["preview"].append(dict(number=number, clip=shot["clip"],
                                              caption=shot["caption"], position=5*i+.2))
        compare(batch, edition)
        a, b = cut["shots"]
        a["seconds"], b["seconds"] = 4, 6
        with self.assertRaisesRegex(MediaError, "5 秒"):
            compare(batch, edition)
        a["seconds"], b["seconds"] = 5, 5
        batch.data["preview"][1]["position"] = 4.9
        with self.assertRaisesRegex(MediaError, "预览时间"):
            compare(batch, edition)

    def test_legacy_snapshot_can_disprove_exported_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def write(name, data):
                (root/name).write_text(json.dumps(data), encoding="utf8")
            board = "a"*32
            first = dict(board=board, clip="b"*32)
            write("acceptance.json", dict(status="pass", jobs={}, exports=[dict(ratio=2, sha256="x")]))
            write("2-cut.json", dict(ratio=2, shots=[first, first]))
            old = dict(job=dict(id=board), cut=dict(selected="c"*32))
            library = dict(current=0, list=[dict(ratio=2, shots=[old, old])])
            state = dict(name="manai.design.v1", value=json.dumps(library))
            write("2.json", dict(origins=[dict(localStorage=[state])]))
            result = audit(root)
            self.assertEqual(result["status"], "failed")
            self.assertIn("采用版本", result["errors"][0]["reason"])
