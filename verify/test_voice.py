import asyncio
from http.client import HTTPConnection
import json
import math
import os
import struct
import tempfile
import threading
import unittest
import wave
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image
from unittest.mock import patch

from backend.manai.local_images import Conflict, ImageQueue
from backend.manai.local_server import create_server
from backend.manai.local_voice import (
    MAX_REFERENCE,
    VoiceEngine,
    VoiceUnavailable,
    _extension,
    normalize_request,
    save_reference,
)
from backend.manai.media import convert
from backend.manai.sequence import export_cut


def wav_bytes(seconds=1.0, sample_rate=24000, frequency=440.0):
    stream = BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        frames = b"".join(
            struct.pack("<h", int(12000 * math.sin(2 * math.pi * frequency * i / sample_rate)))
            for i in range(int(seconds * sample_rate))
        )
        output.writeframes(frames)
    return stream.getvalue()


class FakeModel:
    def __init__(self):
        self.calls = []

    def generate_custom_voice(self, **kwargs):
        self.calls.append(("preset", kwargs))
        return [np.full(12000, 0.01, dtype=np.float32)], 24000

    def generate_voice_clone(self, **kwargs):
        self.calls.append(("clone", kwargs))
        return [np.full(12000, 0.01, dtype=np.float32)], 24000


class VoiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_requests_are_validated_and_content_addressed(self):
        request = normalize_request(
            {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena", "style": "温柔"}},
            self.root,
        )
        self.assertEqual(len(request["id"]), 32)
        self.assertEqual(request["voice"]["speaker"], "Serena")
        self.assertEqual(request["id"], normalize_request(
            {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena", "style": "温柔"}},
            self.root,
        )["id"])
        self.assertNotEqual(request["id"], normalize_request(
            {"text": "你好", "voice": {"mode": "preset", "speaker": "Vivian", "style": "温柔"}},
            self.root,
        )["id"])
        for bad in (
            {"text": "  ", "voice": {"mode": "preset", "speaker": "Serena"}},
            {"text": "你好", "voice": {"mode": "preset", "speaker": "unknown"}},
            {"text": "你好", "voice": {"mode": "clone"}},
            {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena", "extra": 1}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_request(bad, self.root)

    def test_reference_upload_is_normalized_and_limited(self):
        saved = save_reference(self.root, wav_bytes(), "audio/wav")
        self.assertEqual(len(saved["id"]), 32)
        self.assertAlmostEqual(saved["seconds"], 1.0, places=1)
        self.assertTrue((self.root / "tts/refs" / f"{saved['id']}.wav").is_file())
        self.assertTrue((self.root / "tts/refs" / f"{saved['id']}.json").is_file())
        with self.assertRaises(ValueError):
            save_reference(self.root, b"not audio", "audio/wav")
        with self.assertRaises(ValueError):
            save_reference(self.root, b"x" * (MAX_REFERENCE + 1), "audio/wav")
        with self.assertRaisesRegex(ValueError, "0.5 至 30"):
            save_reference(self.root, wav_bytes(.4), "audio/wav")
        with self.assertRaisesRegex(ValueError, "0.5 至 30"):
            save_reference(self.root, wav_bytes(31), "audio/wav")
        self.assertEqual(_extension("audio/mpeg", b"frame"), ".mp3")
        self.assertEqual(_extension("audio/mp4", b"frame"), ".m4a")
        self.assertEqual(_extension("audio/mpeg", b"\xff\xfa\x00\x00"), ".mp3")

    def test_engine_uses_preset_clone_and_cache(self):
        model = FakeModel()
        loads = []

        def load(kind, path):
            loads.append(kind)
            return model

        engine = VoiceEngine(self.root, loader=load)
        first = normalize_request(
            {"id": "a" * 32, "text": "你好", "voice": {"mode": "preset", "speaker": "Serena", "style": "温柔"}},
            self.root,
        )
        target = engine.render(
            {"id": first["id"], "request": first},
            self.root / first["id"],
            lambda **values: False,
        )
        self.assertEqual(target, self.root / first["id"] / "result.wav")
        self.assertTrue(target.is_file())
        self.assertEqual(model.calls[0][0], "preset")
        self.assertEqual(model.calls[0][1]["speaker"], "Serena")
        self.assertEqual(model.calls[0][1]["instruct"], "温柔")
        second = normalize_request(
            {"id": "b" * 32, "text": "你好", "voice": {"mode": "preset", "speaker": "Serena", "style": "温柔"}},
            self.root,
        )
        cached = engine.render(
            {"id": second["id"], "request": second},
            self.root / second["id"],
            lambda **values: False,
        )
        self.assertTrue(cached.is_file())
        self.assertEqual(len(model.calls), 1)

        reference = save_reference(self.root, wav_bytes(), "audio/wav")
        clone = normalize_request(
            {"text": "你好", "voice": {"mode": "clone", "reference": reference["id"], "referenceText": "你好"}},
            self.root,
        )
        clone_target = engine.render(
            {"id": clone["id"], "request": clone},
            self.root / clone["id"],
            lambda **values: False,
        )
        self.assertTrue(clone_target.is_file())
        self.assertEqual(model.calls[-1][0], "clone")
        self.assertEqual(model.calls[-1][1]["ref_audio"], str(self.root / "tts/refs" / f"{reference['id']}.wav"))
        self.assertEqual(model.calls[-1][1]["ref_text"], "你好")
        self.assertFalse(model.calls[-1][1]["x_vector_only_mode"])
        self.assertEqual(loads, ["custom", "base"])
        self.assertEqual(list(engine.models), ["base"])

    def test_missing_model_keeps_the_comfy_source_hint(self):
        with patch.dict(os.environ, {"MANAI_TTS_CUSTOM_MODEL": str(self.root / "missing")}):
            request = normalize_request(
                {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena"}}, self.root)
            engine = VoiceEngine(self.root, comfy=self.root / "comfy")
        self.assertEqual(engine.comfy, (self.root / "comfy").resolve())
        with self.assertRaisesRegex(VoiceUnavailable, "找不到配音模型"):
            engine.render({"id": request["id"], "request": request},
                          self.root / request["id"], lambda **values: False)

    def test_engine_rejects_model_path_changed_after_request(self):
        request = normalize_request(
            {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena"}}, self.root)
        engine = VoiceEngine(self.root, loader=lambda *args: FakeModel())
        engine.paths["custom"] = self.root / "retargeted"
        with self.assertRaisesRegex(ValueError, "模型路径已变更"):
            engine.render({"id": request["id"], "request": request},
                          self.root / request["id"], lambda **values: False)

    def test_queue_runs_a_voice_job_and_reuses_the_result(self):
        jobs = ImageQueue(self.root)

        class Renderer:
            async def generate(renderer, job, progress):
                output = jobs.root / job["id"] / "result.wav"
                output.write_bytes(wav_bytes())
                return output

            def release(renderer):
                pass

        async def run():
            worker = asyncio.create_task(jobs.consume(Renderer()))
            try:
                first = await asyncio.to_thread(
                    jobs.voice, "你好", {"mode": "preset", "speaker": "Serena"}
                )
                second = await asyncio.to_thread(
                    jobs.voice, "你好", {"mode": "preset", "speaker": "Serena"}
                )
                return first, second
            finally:
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker

        first, second = asyncio.run(run())
        self.assertTrue(first.is_file())
        self.assertEqual(first, second)
        self.assertEqual(jobs.get(first.parent.name)["kind"], "voice")

    def test_failed_voice_job_can_retry_and_preserves_model_unavailability(self):
        jobs = ImageQueue(self.root)

        class Renderer:
            calls = 0

            async def generate(renderer, job, progress):
                renderer.calls += 1
                if renderer.calls == 1:
                    raise VoiceUnavailable("找不到配音模型")
                output = jobs.root / job["id"] / "result.wav"
                output.write_bytes(wav_bytes())
                return output

            def release(renderer):
                pass

        renderer = Renderer()

        async def run():
            worker = asyncio.create_task(jobs.consume(renderer))
            try:
                with self.assertRaisesRegex(VoiceUnavailable, "找不到配音模型"):
                    await asyncio.to_thread(
                        jobs.voice, "你好", {"mode": "preset", "speaker": "Serena"}
                    )
                key = next(iter(jobs.jobs))
                self.assertEqual(jobs.get(key)["errorKind"], "unavailable")
                result = await asyncio.to_thread(
                    jobs.voice, "你好", {"mode": "preset", "speaker": "Serena"}
                )
                return key, result
            finally:
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker

        key, result = asyncio.run(run())
        self.assertTrue(result.is_file())
        self.assertEqual(jobs.get(key)["status"], "success")
        self.assertEqual(renderer.calls, 2)

    def test_failed_voice_submission_requeues_for_preview_retry(self):
        jobs = ImageQueue(self.root)
        request = {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena"}}
        first = jobs.submit(request, voice=True)
        jobs.update(first["id"], status="failed", error="临时失败")
        retried = jobs.submit(request, voice=True)
        self.assertEqual(retried["status"], "queued")
        self.assertNotIn("error", retried)

    def test_voice_wait_stops_without_cancelling_a_shared_job(self):
        jobs = ImageQueue(self.root)
        checks = 0

        def cancelled():
            nonlocal checks
            checks += 1
            return checks > 1

        with self.assertRaises(ConnectionAbortedError):
            jobs.voice("你好", {"mode": "preset", "speaker": "Serena"},
                       cancelled=cancelled)
        self.assertEqual(next(iter(jobs.jobs.values()))["status"], "queued")

    def test_voice_rejects_an_existing_job_with_a_different_identity(self):
        request = normalize_request(
            {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena"}}, self.root)
        for kind, stored in (
            ("board", request),
            ("voice", {**request, "text": "别的台词"}),
        ):
            with self.subTest(kind=kind):
                jobs = ImageQueue(self.root)
                jobs.jobs[request["id"]] = dict(
                    id=request["id"], kind=kind, request=stored, status="success")
                with self.assertRaises(Conflict):
                    jobs.voice("你好", {"mode": "preset", "speaker": "Serena"})

    def test_voice_submission_rejects_an_existing_non_voice_job(self):
        jobs = ImageQueue(self.root)
        request = normalize_request(
            {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena"}}, self.root)
        jobs.jobs[request["id"]] = dict(
            id=request["id"], kind="board", request=request, status="success")
        with self.assertRaises(Conflict):
            jobs.submit(request, voice=True)

    def test_missing_successful_voice_result_is_requeued(self):
        jobs = ImageQueue(self.root)
        request = {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena"}}
        created = jobs.submit(request, voice=True)
        path = jobs.root / created["id"] / "result.wav"
        path.write_bytes(wav_bytes())
        jobs.update(created["id"], status="success")
        path.unlink()
        retried = jobs.submit(request, voice=True)
        self.assertEqual(retried["status"], "queued")
        self.assertEqual(jobs.pending.qsize(), 2)

    def test_switching_model_path_creates_a_new_voice_request(self):
        voice = {"mode": "preset", "speaker": "Serena"}
        with patch.dict(os.environ, {"MANAI_TTS_CUSTOM_MODEL": str(self.root / "0.6b")}):
            first = normalize_request({"text": "你好", "voice": voice}, self.root)
        with patch.dict(os.environ, {"MANAI_TTS_CUSTOM_MODEL": str(self.root / "1.7b")}):
            second = normalize_request({"text": "你好", "voice": voice}, self.root)
        self.assertNotEqual(first["id"], second["id"])
        self.assertNotEqual(first["model"], second["model"])
        with self.assertRaises(ValueError):
            normalize_request({"text": "你好", "voice": voice,
                               "model": str(self.root / "spoofed")}, self.root)


class VoiceHttpTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_reference_upload_status_and_audio_routes(self):
        with create_server(self.root, 0) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                http = HTTPConnection(*server.server_address, timeout=10)
                http.request(
                    "POST", "/api/tts/references", wav_bytes(),
                    {"Origin": server.origin, "Content-Type": "audio/wav"},
                )
                response = http.getresponse()
                reference = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(len(reference["id"]), 32)

                request = {"text": "你好", "voice": {"mode": "preset", "speaker": "Serena"}}
                http.request(
                    "POST", "/api/tts", json.dumps(request).encode(),
                    {"Origin": server.origin, "Content-Type": "application/json"},
                )
                response = http.getresponse()
                job = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(job["status"], "queued")

                key = job["id"]
                http.request(
                    "POST", f"/api/images/{key}/cancel", b"{}",
                    {"Origin": server.origin, "Content-Type": "application/json"},
                )
                response = http.getresponse()
                response.read()
                self.assertEqual(response.status, 404)
                self.assertEqual(server.jobs.get(key)["status"], "queued")

                (self.root / key / "result.wav").write_bytes(wav_bytes())
                server.jobs.update(key, status="success")
                http.request("GET", f"/api/tts/{key}", headers={"Origin": server.origin})
                response = http.getresponse()
                status = json.loads(response.read())
                self.assertEqual(response.status, 200)
                self.assertEqual(status["status"], "success")
                http.request("GET", f"/api/tts/{key}/audio.wav", headers={"Origin": server.origin})
                response = http.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), "audio/wav")
                self.assertTrue(response.read().startswith(b"RIFF"))

                http.request(
                    "POST", "/api/tts/references", b"not audio",
                    {"Origin": server.origin, "Content-Type": "text/plain"},
                )
                response = http.getresponse()
                response.read()
                self.assertEqual(response.status, 415)
            finally:
                server.shutdown()
                thread.join()

    def test_export_accepts_full_voice_payload_within_limit(self):
        shots = [{
            "board": "0" * 32, "seconds": 2, "caption": "台词",
            "voice": {"mode": "clone", "reference": "c" * 32,
                      "referenceText": "文" * 500, "style": "柔" * 300},
        } for _ in range(120)]
        payload = json.dumps({"ratio": 2, "shots": shots}, ensure_ascii=False).encode()
        self.assertGreater(len(payload), 256000)
        with create_server(self.root, 0) as server:
            thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
            thread.start()
            try:
                http = HTTPConnection(*server.server_address, timeout=10)
                http.request(
                    "POST", "/api/export", payload,
                    {"Origin": server.origin, "Content-Type": "application/json"},
                )
                response = http.getresponse()
                response.read()
                self.assertEqual(response.status, 409)
            finally:
                server.shutdown()
                thread.join()


class VoiceExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.board = "b" * 32
        (self.root / self.board).mkdir()
        Image.new("RGB", (128, 128), "white").save(self.root / self.board / "result.png")
        self.jobs = SimpleNamespace(
            lock=threading.Lock(),
            jobs={self.board: {"kind": "board", "status": "success", "request": {"ratio": 2}}},
            result=lambda key: self.root / key / "result.png",
        )

    def audio(self, seconds):
        path = self.root / f"audio-{seconds}.wav"
        path.write_bytes(wav_bytes(seconds))
        return path

    def test_voice_export_has_audio_and_mixed_shots_keep_timing(self):
        audio = self.audio(1)
        shots = [
            {"board": self.board, "caption": "第一句", "seconds": 2,
             "voice": {"mode": "preset", "speaker": "Serena"}},
            {"board": self.board, "caption": "第二句", "seconds": 2,
             "voice": {"mode": "clone", "reference": "c" * 32}},
            {"board": self.board, "caption": "第三句", "seconds": 2},
        ] * 2
        (self.root / "out").mkdir()
        movie = export_cut(
            self.jobs,
            {"ratio": 2, "shots": shots},
            self.root / "out",
            voice=lambda text, voice, cancelled=None: audio,
        )
        rate = 48000
        frame = rate // 24
        decoded = convert("-i", str(movie), "-vn", "-f", "s16le", "-ac", "1", "-ar", str(rate), "-")
        samples = np.frombuffer(decoded, dtype="<i2")
        self.assertAlmostEqual(len(samples), 12 * rate, delta=frame)
        active = np.flatnonzero(np.abs(samples) > 1000)
        phrases = np.split(active, np.flatnonzero(np.diff(active) > frame) + 1)
        self.assertEqual(len(phrases), 4)
        for phrase, start in zip(phrases, (0, 2, 6, 8)):
            self.assertAlmostEqual(phrase[0], start * rate, delta=frame)
            self.assertAlmostEqual(phrase[-1], (start + 1) * rate, delta=frame)

    def test_speech_longer_than_the_shot_is_rejected(self):
        audio = self.audio(3)
        (self.root / "out").mkdir()
        with self.assertRaisesRegex(ValueError, "超过镜头"):
            export_cut(
                self.jobs,
                {"ratio": 2, "shots": [{"board": self.board, "caption": "长台词", "seconds": 2,
                                        "voice": {"mode": "preset", "speaker": "Serena"}}]},
                self.root / "out",
                voice=lambda text, voice, cancelled=None: audio,
            )

    def test_cancelled_export_does_not_start_voice_generation(self):
        called = False

        def voice(text, choice, cancelled=None):
            nonlocal called
            called = True
            return self.audio(1)

        (self.root / "out").mkdir()
        with self.assertRaises(ConnectionAbortedError):
            export_cut(
                self.jobs,
                {"ratio": 2, "shots": [{"board": self.board, "caption": "台词", "seconds": 2,
                                        "voice": {"mode": "preset", "speaker": "Serena"}}]},
                self.root / "out",
                connected=lambda: False,
                voice=voice,
            )
        self.assertFalse(called)


if __name__ == "__main__":
    unittest.main()
