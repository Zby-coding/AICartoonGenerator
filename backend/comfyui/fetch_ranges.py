"""Resumable, bounded HTTPS downloads for the two ComfyUI weights."""
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from collections import deque

if __package__:
    from .fetch_models import MODELS, FILES, DOWNLOADS, download_lock, sha256
else:
    from fetch_models import MODELS, FILES, DOWNLOADS, download_lock, sha256

BLOCK=16*1024**2
CURL=os.path.join(os.environ.get('SystemRoot', 'C:\\Windows'),'System32','curl.exe')
CACHE=DOWNLOADS/'blocks'

def chunk(key,start,end):
    name,size,sha,url=FILES[key]
    count=end-start+1
    path=CACHE/f"{key}-{start}-{end}.blk"
    if path.is_file() and path.stat().st_size==count:
        return path
    pending=path.with_suffix('.pending')
    tail=path.with_suffix('.tail')
    for k in range(8):
        # 旧下载器中断时会留下半个分块。只取余下的字节，先核对响应再拼接。
        done=pending.stat().st_size if pending.exists() else 0
        if done>count:
            raise ValueError(f'Oversize block: {pending}')
        if done==count:
            pending.replace(path)
            return path
        first=start+done
        cmd=[CURL,'-q','-sSLf','--proto','=https','--proto-redir','=https',
             '--connect-timeout','25','--max-time','165','--max-redirs','6',
             '--range',f'{first}-{end}','--max-filesize',str(count-done),
             '--dump-header','-','--output',str(tail),url+name]
        tail.unlink(missing_ok=True)
        result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        response=result.stdout.lower().replace(b'\r',b'').split(b'\n')
        header=f'content-range: bytes {first}-{end}/{size}'.encode()
        codes=[line[:30] for line in response if line.startswith(b'http/')]
        if codes and b' 206' in codes[-1] and header in response and tail.is_file():
            received=tail.stat().st_size
            if 0 < received <= count-done:
                with tail.open('rb') as src, pending.open('ab') as dst:
                    shutil.copyfileobj(src,dst)
                tail.unlink()
                if done+received==count:
                    pending.replace(path)
                    return path
        if result.returncode in (5, 6):
            raise RuntimeError("域名解析失败，请检查网络后重试，已有下载已保留")
        print(key,start,'retry',k+1,'curl',result.returncode,codes[-1:],flush=True)
        if codes and any(t in codes[-1] for t in [b' 404',b' 401',b' 403']): break
        time.sleep(min(30,3*(k+1)))
    raise RuntimeError(f'Unable to complete {key} at {start}, rerun to resume')

def stream(key,threads):
    name,size,expected,url=FILES[key]
    final=MODELS/name
    part=MODELS/(name+'.part')
    if final.is_file():
        if sha256(final)==expected: return
        raise RuntimeError('Existing final file differs, kept untouched')
    start=part.stat().st_size if part.exists() else 0
    if start>size: raise ValueError('Oversize partial file')
    print(time.strftime('%H:%M:%S'),key,'resume',start,size,flush=True)
    queue=deque()
    with ThreadPoolExecutor(max_workers=threads) as pool,part.open('ab') as file:
        while queue or start<size:
            while len(queue)<threads*2 and start<size:
                end=min(start+BLOCK,size)-1
                queue.append((start,pool.submit(chunk,key,start,end)))
                start=end+1
            pos,job=queue.popleft()
            source=job.result()
            if file.tell()!=pos: raise ValueError('Unexpected offset')
            with source.open('rb') as src:
                data=src.read()
                if len(data)!=min(BLOCK,size-pos): raise ValueError('Unexpected block length')
                file.write(data)
                file.flush()
            source.unlink()
            print(time.strftime('%H:%M:%S'),key,file.tell(),'/',size,flush=True)
    if part.stat().st_size!=size or sha256(part)!=expected:
        raise RuntimeError('Digest mismatch, partial file retained')
    part.rename(final)
    print('Verified',name,expected,flush=True)

def main():
    with download_lock():
        CACHE.mkdir(exist_ok=True)
        with ThreadPoolExecutor(max_workers=2) as pools:
            jobs=[pools.submit(stream,'flux',3),pools.submit(stream,'wan',5)]
            for job in jobs:
                job.result()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"下载未完成 · {error}")

