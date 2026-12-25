"""Two verified main weights only. Keep partial results for the next run."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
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

def fetch(key):
    name,size,expected,server = FILES[key]
    dest=MODELS/name
    part=MODELS/(name+".part")
    if dest.exists():
        if sha256(dest)==expected:
            print("Verified existing",name)
            return
        raise ValueError("Conflicting final file, did not overwrite")
    for retry in range(8):
        n=part.stat().st_size if part.exists() else 0
        if n>=size: break
        print(time.strftime("%H:%M:%S"),name,"resume",n,"of",size,flush=True)
        cmd=[os.path.join(os.environ['SystemRoot'],'System32','curl.exe'),'-q',
             '--proto','=https','--proto-redir','=https','--silent','--show-error',
             '--fail','--location','--max-redirs','6','--connect-timeout','30',
             '--speed-limit','2048','--speed-time','90','--continue-at','-',
             '--output',str(part),server+name]
        code=subprocess.run(cmd,creationflags=subprocess.CREATE_NO_WINDOW).returncode
        if code==0 or code not in (5,6,7,16,18,28,35,52,55,56,92): break
        time.sleep(min(25,3*(retry+1)))
    if not part.exists() or part.stat().st_size!=size:
        raise RuntimeError("File incomplete, rerun to resume")
    print("Checking SHA-256",name,flush=True)
    if sha256(part)!=expected: raise ValueError("Rejected checksum; kept .part")
    part.rename(dest)
    print("Verified",name,expected,flush=True)

if __name__=="__main__":
    with download_lock():
        for key in sys.argv[1:] or FILES:
            fetch(key)

