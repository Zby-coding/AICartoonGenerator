"""Local Qwen3-TTS adapter for preset voices and uploaded reference audio."""
import gc
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import wave
from pathlib import Path
from secrets import token_hex

from .media import convert
from .pipeline import save

KEY = re.compile(r"[0-9a-f]{32}")
SPEAKERS = ("Vivian", "Serena", "Uncle_Fu", "Dylan", "Eric",
            "Ryan", "Aiden", "Ono_Anna", "Sohee")
MAX_REFERENCE = 20 * 1024 * 1024
BASE = Path(__file__).resolve().parents[1]


class VoiceUnavailable(RuntimeError):
    pass


def _text(value, name, limit, required=True):
    if not isinstance(value, str):
        raise ValueError(f"无效的{name}")
    value = value.strip()
    if (required and not value) or len(value) > limit:
        raise ValueError(f"请检查{name}")
    value.encode("utf-8")
    return value


def normalize_choice(choice, root):
    if not isinstance(choice, dict):
        raise ValueError("请检查配音设置")
    if choice.keys() - {"mode", "speaker", "reference", "referenceText", "style"}:
        raise ValueError("配音设置包含未知字段")
    mode = choice.get("mode")
    if mode == "preset":
        speaker = choice.get("speaker", "Serena")
        if speaker not in SPEAKERS:
            raise ValueError("不支持的预设音色")
        style = _text(choice.get("style", ""), "语气说明", 300, required=False)
        result = {"mode": "preset", "speaker": speaker}
        if style:
            result["style"] = style
        return result
    if mode == "clone":
        reference = choice.get("reference")
        if not isinstance(reference, str) or not KEY.fullmatch(reference):
            raise ValueError("请先上传参考音频")
        refs = Path(root).resolve() / "tts" / "refs"
        if not (refs / f"{reference}.wav").is_file() or not (refs / f"{reference}.json").is_file():
            raise ValueError("参考音频不存在，请重新上传")
        reference_text = _text(choice.get("referenceText", ""), "参考文本", 500, required=False)
        result = {"mode": "clone", "reference": reference}
        if reference_text:
            result["referenceText"] = reference_text
        return result
    raise ValueError("请选择预设音色或上传参考音频")


def model_paths():
    return {
        "custom": Path(os.getenv("MANAI_TTS_CUSTOM_MODEL", BASE / "models/qwen3-tts-0.6b-customvoice")).resolve(),
        "base": Path(os.getenv("MANAI_TTS_BASE_MODEL", BASE / "models/qwen3-tts-0.6b-base")).resolve(),
    }


def _digest(text, voice, model):
    payload = json.dumps({"text": text, "voice": voice, "model": model},
                         ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def normalize_request(request, root):
    if not isinstance(request, dict) or request.keys() - {"id", "text", "voice", "model"}:
        raise ValueError("请检查配音请求")
    text = _text(request.get("text"), "台词", 2000)
    voice = normalize_choice(request.get("voice"), root)
    model = str(model_paths()["base" if voice["mode"] == "clone" else "custom"])
    if "model" in request and request["model"] != model:
        raise ValueError("配音模型路径已变更，请重新提交")
    key = request.get("id") or _digest(text, voice, model)
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError("配音任务编号无效")
    return {"id": key, "text": text, "voice": voice, "model": model}


def audio_duration(path):
    try:
        with wave.open(str(path), "rb") as stream:
            if not stream.getframerate() or not stream.getnframes():
                raise ValueError("音频为空")
            return stream.getnframes() / stream.getframerate()
    except (OSError, EOFError, wave.Error, ZeroDivisionError) as exc:
        raise ValueError("音频无法读取，请重新上传或生成") from exc


def _extension(content_type, body):
    if body.startswith(b"RIFF") and body[8:12] == b"WAVE":
        return ".wav"
    if body.startswith(b"fLaC"):
        return ".flac"
    if body.startswith(b"OggS"):
        return ".ogg"
    if body[4:8] == b"ftyp":
        return ".m4a"
    if (body.startswith(b"ID3") or
            (len(body) > 1 and body[0] == 0xFF and body[1] & 0xE0 == 0xE0)):
        return ".mp3"
    return {
        "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav",
        "audio/mpeg": ".mp3", "audio/mp3": ".mp3",
        "audio/mp4": ".m4a", "audio/x-m4a": ".m4a",
        "audio/flac": ".flac", "audio/x-flac": ".flac",
        "audio/ogg": ".ogg", "application/ogg": ".ogg",
    }.get((content_type or "").lower(), "")


def save_reference(root, body, content_type):
    if not isinstance(body, (bytes, bytearray)) or not body:
        raise ValueError("参考音频为空")
    if len(body) > MAX_REFERENCE:
        raise ValueError("参考音频不能超过 20 MB")
    extension = _extension(content_type, bytes(body))
    if not extension:
        raise ValueError("请上传 WAV、MP3、M4A、FLAC 或 OGG 音频")
    root = Path(root).resolve()
    refs = root / "tts" / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    key = token_hex(16)
    temporary = refs / f".{key}{extension}"
    target = refs / f"{key}.wav"
    try:
        temporary.write_bytes(body)
        try:
            convert("-y", "-i", str(temporary), "-vn", "-ac", "1", "-ar", "24000",
                    "-c:a", "pcm_s16le", "-t", "31", str(target))
        except RuntimeError as exc:
            raise ValueError("参考音频无法解码，请换一个文件") from exc
        seconds = audio_duration(target)
        if not 0.5 <= seconds <= 30:
            raise ValueError("参考音频长度应为 0.5 至 30 秒")
        save(refs / f"{key}.json", {"id": key, "seconds": round(seconds, 3),
                                    "created": time.time()})
        return {"id": key, "seconds": round(seconds, 3)}
    except Exception:
        target.unlink(missing_ok=True)
        (refs / f"{key}.json").unlink(missing_ok=True)
        raise
    finally:
        temporary.unlink(missing_ok=True)


def _import_qwen(comfy=None):
    try:
        from qwen_tts import Qwen3TTSModel
        return Qwen3TTSModel
    except ImportError:
        candidates = [os.getenv("MANAI_TTS_SOURCE")]
        if comfy:
            candidates.append(str(Path(comfy) / "custom_nodes" / "ComfyUI-TD-Qwen3TTS" / "Qwen3-TTS"))
        for candidate in candidates:
            if candidate and Path(candidate).is_dir():
                if candidate not in sys.path:
                    sys.path.insert(0, candidate)
                try:
                    from qwen_tts import Qwen3TTSModel
                    return Qwen3TTSModel
                except ImportError:
                    continue
        raise VoiceUnavailable("缺少 qwen-tts，请在后端 Python 环境安装 qwen-tts，或设置 MANAI_TTS_SOURCE")


def _clear_qwen_registration():
    # Qwen3TTSModel registers its classes with exist_ok=False on every load.
    try:
        from transformers.models.auto.configuration_auto import CONFIG_MAPPING
        from transformers.models.auto.modeling_auto import MODEL_MAPPING
        from transformers.models.auto.processing_auto import PROCESSOR_MAPPING
    except ImportError:
        return
    names = {
        "qwen3_tts",
        "qwen3_tts_tokenizer_25hz",
        "qwen3_tts_tokenizer_12hz",
        "Qwen3TTSConfig",
        "Qwen3TTSTokenizerV1Config",
        "Qwen3TTSTokenizerV2Config",
    }
    for mapping in (CONFIG_MAPPING, MODEL_MAPPING, PROCESSOR_MAPPING):
        extra = getattr(mapping, "_extra_content", {})
        for key in list(extra):
            if key in names or getattr(key, "__name__", "") in names:
                extra.pop(key, None)


class VoiceEngine:
    def __init__(self, root, loader=None, comfy=None):
        self.root = Path(root).resolve()
        self.loader = loader
        comfy = comfy or os.getenv("MANAI_COMFYUI")
        self.comfy = Path(comfy).resolve() if comfy else None
        self.models = {}
        self.paths = model_paths()
        self.lock = threading.Lock()

    def _load(self, kind):
        if kind in self.models:
            return self.models[kind]
        if self.models:
            self.release()
        path = self.paths[kind]
        weights = ("model.safetensors", "model.safetensors.index.json",
                   "pytorch_model.bin", "pytorch_model.bin.index.json")
        if (self.loader is None
                and not ((path / "config.json").is_file()
                         and any((path / name).is_file() for name in weights))):
            raise VoiceUnavailable(
                f"找不到配音模型 {kind}：{path}；请下载 Qwen3-TTS 0.6B 权重或设置模型路径"
            )
        if self.loader is not None:
            model = self.loader(kind, path)
        else:
            model_class = _import_qwen(self.comfy)
            try:
                import torch
                device = "cuda:0" if torch.cuda.is_available() else "cpu"
                dtype = torch.bfloat16 if device != "cpu" else torch.float32
                _clear_qwen_registration()
                model = model_class.from_pretrained(str(path), device_map=device, dtype=dtype,
                                                     attn_implementation="sdpa")
            except Exception as exc:
                raise VoiceUnavailable(f"配音模型加载失败：{exc}") from exc
        self.models[kind] = model
        return model

    def _cache_key(self, request):
        payload = {
            "text": request["text"],
            "voice": request["voice"],
            "model": request["model"],
        }
        data = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(data.encode("utf-8")).hexdigest()

    def render(self, job, directory, progress):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        request = job["request"]
        kind = "base" if request["voice"]["mode"] == "clone" else "custom"
        target = directory / "result.wav"
        cache = None
        if request["model"] == str(self.paths[kind]):
            cache = self.root / "tts-cache" / self._cache_key(request) / "result.wav"
            if cache.is_file() and cache.stat().st_size > 44:
                shutil.copyfile(cache, target)
                return target
        if progress(phase="加载配音模型"):
            return None
        model = self._load(kind)
        if progress(phase="合成语音"):
            return None
        voice = request["voice"]
        partial = target.with_suffix(".partial.wav")
        try:
            if kind == "custom":
                wavs, rate = model.generate_custom_voice(
                    text=request["text"], language="Auto", speaker=voice["speaker"],
                    instruct=voice.get("style") or None,
                )
            else:
                reference = self.root / "tts" / "refs" / f"{voice['reference']}.wav"
                if not reference.is_file():
                    raise ValueError("参考音频已丢失，请重新上传")
                reference_text = voice.get("referenceText")
                wavs, rate = model.generate_voice_clone(
                    text=request["text"], language="Auto", ref_audio=str(reference),
                    ref_text=reference_text, x_vector_only_mode=not bool(reference_text),
                )
            if not wavs or not hasattr(wavs[0], "__len__") or not len(wavs[0]) or not rate:
                raise RuntimeError("配音模型没有返回音频")
            try:
                import soundfile
                soundfile.write(str(partial), wavs[0], rate, subtype="PCM_16")
            except ImportError as exc:
                raise VoiceUnavailable("缺少 soundfile，请在后端 Python 环境安装 soundfile") from exc
            partial.replace(target)
            if cache is not None:
                cache.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(target, cache.with_suffix(".partial"))
                cache.with_suffix(".partial").replace(cache)
            return target
        except Exception:
            partial.unlink(missing_ok=True)
            raise

    def release(self):
        with self.lock:
            if not self.models:
                return
            self.models.clear()
            gc.collect()
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
