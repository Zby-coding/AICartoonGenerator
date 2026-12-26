"""Two verified main weights only. Keep partial results for the next run."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import shutil
import time
import subprocess
import sys
import os

BASE = Path(__file__).resolve().parents[1] / "models"
MODELS = BASE / "diffusion_models"
DOWNLOADS = BASE / ".downloads"
FILES = {
    "flux": ("flux-2-klein-4b-fp8.safetensors",4070624520,
             "97ed34fe0567e436200f2faee3939b88f2b5d99f8af2a4dc16532c4245c0ccb6",
             "https://huggingface.co/black-forest-labs/FLUX.2-klein-4b-fp8/resolve/main/"),
    "wan": ("wan2.2_ti2v_5B_fp16.safetensors",9999658848,
            "456f901338bd9eadbded3828b819109a9b68e8a525ca5cf8d0049a69fcfeca1e",
            "https://huggingface.co/Comfy-Org/Wan-2.2/resolve/main/split_files/diffusion_models/")
}

@contextmanager
def download_lock():
    """两种下载方式共用锁，避免同时写入同一个 .part。"""
    import msvcrt
    MODELS.mkdir(parents=True, exist_ok=True)
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    with (DOWNLOADS / "download.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("无法锁定下载目录，请检查是否已在下载") from exc
        yield


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for data in iter(lambda: fp.read(8*1024**2),b""):
            digest.update(data)
    return digest.hexdigest()

def download(part, size, url):
    name = part.name
    for retry in range(8):
        n=part.stat().st_size if part.exists() else 0
        if n>=size: break
        print(time.strftime("%H:%M:%S"),name,"resume",n,"of",size,flush=True)
        cmd=[os.path.join(os.environ['SystemRoot'],'System32','curl.exe'),'-q',
             '--proto','=https','--proto-redir','=https','--silent','--show-error',
             '--fail','--location','--max-redirs','6','--connect-timeout','30',
             '--speed-limit','2048','--speed-time','90','--continue-at','-',
             '--output',str(part),url]
        code=subprocess.run(cmd,creationflags=subprocess.CREATE_NO_WINDOW).returncode
        if code==0 or code not in (5,6,7,16,18,28,35,52,55,56,92): break
        time.sleep(min(25,3*(retry+1)))
    if not part.exists() or part.stat().st_size!=size:
        raise RuntimeError("File incomplete, rerun to resume")


def assemble_release(name, size, expected):
    url = "https://github.com/Zby-coding/AICartoonGenerator/releases/download/backend-models-v1/"
    spec = json.loads((BASE / "weights.json").read_text(encoding="utf-8"))[name]
    if spec["size"] != size or spec["sha256"] != expected:
        raise ValueError("Release manifest does not match the requested model")
    joined = DOWNLOADS / (name + ".joined.part")
    with joined.open("wb") as dst:
        for number, item in enumerate(spec["parts"], 1):
            filename = f"{name}.part{number:03d}"
            if item["name"] != filename or not 0 < item["size"] <= 256 * 1024**2:
                raise ValueError(f"Invalid part: {filename}")
            path = DOWNLOADS / filename
            download(path, item["size"], url + filename)
            if sha256(path) != item["sha256"]:
                raise ValueError(f"Corrupt part, remove it and retry: {path}")
            with path.open("rb") as src:
                shutil.copyfileobj(src, dst, 8 * 1024**2)
            print("Verified", filename, flush=True)
    if joined.stat().st_size != size:
        raise ValueError("Wrong model length after assembly")
    return joined


def fetch(key, release=False):
    name,size,expected,server = FILES[key]
    dest=MODELS/name
    part=MODELS/(name+".part")
    if dest.exists():
        if sha256(dest)==expected:
            print("Verified existing",name)
            return
        raise ValueError("Conflicting final file, did not overwrite")
    if release:
        part = assemble_release(name, size, expected)
    else:
        download(part, size, server+name)
    print("Checking SHA-256",name,flush=True)
    if sha256(part)!=expected: raise ValueError("Rejected checksum; kept .part")
    part.rename(dest)
    print("Verified",name,expected,flush=True)

if __name__=="__main__":
    args = sys.argv[1:]
    release = "--release" in args
    keys = [arg for arg in args if arg != "--release"]
    if any(key not in FILES for key in keys):
        sys.exit("Usage: python fetch_models.py [--release] [flux] [wan]")
    with download_lock():
        for key in keys or FILES:
            fetch(key, release=release)
