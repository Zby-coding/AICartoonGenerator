import {useEffect,useRef,useState} from 'react'
import {duration,engines,films,ratios,time,type Project,type Shot} from './project'
import {Icon} from './ui'
import {artwork} from './artwork'
import {LOCAL} from './project'
import {imageUrl} from './images'
import {adopted,clipUrl,cutList,offset} from './motion'
import {cueFor} from './continuity'

export function download(data:Blob,name:string){
 const a=document.createElement('a');a.href=URL.createObjectURL(data);
 a.download=name.replace(/[\\/:*?"<>|]/g,'_');
 document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),30000)
}
export function exportJSON(p:Project){
 const {title,idea,type,engine,ratio,role,look,shots}=p;
 const doc={product:'漫AI',demo:engine!==LOCAL,title,idea,type:films[type],engine:engines[engine],
   ratio:ratios[ratio],role,look,characterImage:imageUrl(p.character),
   ...(engine===LOCAL?{characters:[{id:'lead',name:role,look,portrait:imageUrl(p.character)}]}:{}),
   shots:shots.map((shot,i)=>{
     const {title,prompt,caption,seconds,scale,move,img,job}=shot
     const common={index:i+1,title,prompt,caption,seconds,scale,move}
     if(engine!==LOCAL)return {...common,sampleFrame:img+1}
     const cue=cueFor(p,shot)
     const cast=cue.presence==='none'?[]:[{characterId:'lead',presence:cue.presence}]
     const take=adopted(shot)
     const voice=shot.voice??p.voice
     return {...common,image:imageUrl(job),cue,cast,visual:job?.visual,motion:shot.cut?.motion,
       video:take?{...take,src:clipUrl(take.id),offset:offset(shot),tail:shot.cut?.tail??'hold'}:undefined,
       ...(voice?{voice}:{})}
   })}
 download(new Blob([JSON.stringify(doc,null,2)],{type:'application/json'}),title+'-分镜.json')
}

function paint(ctx:CanvasRenderingContext2D,project:Project,s:Shot,src:HTMLImageElement){
 const {width:w,height:h}=ctx.canvas;
 const tw=src.naturalWidth/3,th=src.naturalHeight/2;
 const scale=Math.min((tw-6)/w,(th-6)/h);
 const {column,row}=artwork(s.img,project.type)
 const x=(column+.5)*tw-w*scale/2,y=(row+.5)*th-h*scale/2
 if(project.engine===LOCAL)ctx.drawImage(src,0,0,w,h)
 else ctx.drawImage(src,x,y,w*scale,h*scale,0,0,w,h)
 const size=project.ratio===0?34:30;
 ctx.font='600 '+size+'px "Noto Sans SC", "Microsoft YaHei", sans-serif';
 ctx.textAlign='center';ctx.lineWidth=4;ctx.lineJoin='round';ctx.strokeStyle='#181126aa';ctx.fillStyle='white';
 let lines=[''];
 for(const c of s.caption){
  if(c==='\n'||ctx.measureText(lines.at(-1)!+c).width>w*.89)lines.push('');
  if(c!=='\n')lines[lines.length-1]+=c
 }
 lines.forEach((line,i)=>{const yy=h*.92-(lines.length-i-1)*size*1.35;ctx.strokeText(line,w/2,yy);ctx.fillText(line,w/2,yy)})
}
// 将浏览器编码的静帧和字幕按秒封装成可定位的分镜预演，不依赖实时屏幕录制。
function join(...items:(Uint8Array|number[])[]){
 const bytes=new Uint8Array(items.reduce((n,a)=>n+a.length,0));let i=0;
 for(const data of items){bytes.set(data,i);i+=data.length}
 return bytes
}
function uint(v:number,width=0){
 let b=[];do{b.unshift(v%256);v=Math.floor(v/256)}while(v>0||b.length<width);
 return Uint8Array.from(b)
}
function ebml(id:number,value:string|number|Uint8Array){
 const d=typeof value==='string'?new TextEncoder().encode(value):typeof value==='number'?uint(value):value;
 let n=1;while(d.length>=2**(7*n)-1)n++;
 return join(uint(id),uint(2**(7*n)+d.length,n),d)
}
async function vp8(canvas:HTMLCanvasElement){
 const blob=await new Promise<Blob|null>(r=>canvas.toBlob(r,'image/webp',.94));
 if(!blob||blob.type!=='image/webp')throw Error('WebP');
 const bytes=new Uint8Array(await blob.arrayBuffer()),v=new DataView(bytes.buffer);
 for(let i=12;i+8<=bytes.length;){
   const len=v.getUint32(i+4,true);
   if(v.getUint32(i)===0x56503820)return bytes.subarray(i+8,i+8+len);
   i+=8+len+(len&1)
 }
 throw Error('VP8')
}

async function record(project:Project,signal:AbortSignal,progress:(t:number)=>void){
  const n=duration(project),canvas=document.createElement('canvas')
  const [width,height]=[[1280,720],[720,1280],[900,900]][project.ratio]
  canvas.width=width
  canvas.height=height
  const ctx=canvas.getContext('2d',{alpha:false})
  if(!ctx)throw Error('canvas')
  const src=new Image()
  if(project.engine!==LOCAL){
    src.src=artwork(0,project.type).url
    await src.decode()
  }
  if(signal.aborted)return
  const header=ebml(0x1a45dfa3,join(ebml(0x4286,1),ebml(0x42f7,1),ebml(0x42f2,4),ebml(0x42f3,8),ebml(0x4282,'webm'),ebml(0x4287,2),ebml(0x4285,2)));
  const lengthField=new DataView(new ArrayBuffer(8));lengthField.setFloat64(0,n*1000);
  const info=ebml(0x1549a966,join(ebml(0x2ad7b1,1000000),ebml(0x4489,new Uint8Array(lengthField.buffer)),ebml(0x4d80,'ManAI'),ebml(0x5741,'ManAI')));
  const video=ebml(0xe0,join(ebml(0xb0,canvas.width),ebml(0xba,canvas.height)));
  const tracks=ebml(0x1654ae6b,ebml(0xae,join(ebml(0xd7,1),ebml(0x73c5,1),ebml(0x83,1),ebml(0x86,'V_VP8'),ebml(0x23e383,1000000000),video)));
  const parts=[info,tracks],cues=[];
  let offset=info.length+tracks.length,t=0;
  for(const s of project.shots){
   if(project.engine===LOCAL){
     const url=imageUrl(s.job)
     if(!url)throw Error('分镜图不存在')
     src.src=url
     await src.decode()
     if(signal.aborted)return
   }
   paint(ctx,project,s,src);
   const image=await vp8(canvas);
   if(signal.aborted)return;
   const blocks=Array.from({length:s.seconds},(_,i)=>ebml(0xa3,join([0x81],uint(i*1000,2),[0x80],image)));
   const cluster=ebml(0x1f43b675,join(ebml(0xe7,t*1000),...blocks));
   parts.push(cluster);
   cues.push(ebml(0xbb,join(ebml(0xb3,t*1000),ebml(0xb7,join(ebml(0xf7,1),ebml(0xf1,offset))))));
   offset+=cluster.length;t+=s.seconds;
   progress(t)
  }
  parts.push(ebml(0x1c53bb6b,join(...cues)));
  download(new Blob([header,uint(0x18538067),uint(2**35+parts.reduce((s,a)=>s+a.length,0),5),...parts],{type:'video/webm'}),project.title+'-分镜样片.webm');
}

export function ExportPanel({p,complete}:{p:Project;complete:()=>void}){
  const controller=useRef<AbortController>()
  const [elapsed,setElapsed]=useState<number>()
  const [failed,setFailed]=useState(false)
  useEffect(()=>()=>controller.current?.abort(),[])
  async function start(){
    const task=new AbortController()
    controller.current=task
    setElapsed(0)
    try{
      await record(p,task.signal,setElapsed)
      if(!task.signal.aborted)complete()
    }catch{
      if(!task.signal.aborted)setFailed(true)
    }
  }
  const total=duration(p)
  if(failed)return <>
    <p className="copy">当前浏览器无法导出 WebM。可在桌面版 Chrome 或 Edge 中重试，或先下载分镜 JSON。</p>
    <button className="primary" onClick={()=>exportJSON(p)}>下载分镜 JSON</button>
  </>
  if(elapsed!==undefined)return <>
    <p className="copy">按分镜顺序封装字幕和静帧，完成后自动下载。</p>
    <progress id="progressExport" max={total} value={elapsed}/>
    <div className="line actions">
      <span>{time(elapsed)} / {time(total)}</span>
      <button className="outline" onClick={()=>{controller.current?.abort();setElapsed(undefined)}}>取消导出</button>
    </div>
  </>
  return <>
    <p className="copy">{p.title}　·　{ratios[p.ratio]}　·　{time(total)}<br/>
      按镜头时长把{p.engine===LOCAL?'生成的分镜图':'预置静帧'}和字幕合成为无声 WebM。画面描述、运镜、角色修改会写入分镜 JSON。</p>
    <div className="line">
      <button className="outline" onClick={()=>exportJSON(p)}>分镜 JSON</button>
      <button className="primary" onClick={start}><Icon name="save"/>开始导出</button>
    </div>
  </>
}

export function MoviePanel({p,complete}:{p:Project;complete:()=>void}){
  const controller=useRef<AbortController>()
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const count=p.shots.filter(adopted).length
  const voiced=p.shots.some(s=>s.caption.trim()&&(s.voice||p.voice))
  useEffect(()=>()=>controller.current?.abort(),[])
  async function render(){
    const task=new AbortController()
    controller.current=task
    setError('')
    setBusy(true)
    try{
      const res=await fetch('/api/export',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify(cutList(p)),signal:task.signal})
      if(!res.ok)throw Error((await res.json()).error||'成片导出失败')
      const movie=await res.blob()
      if(task.signal.aborted)return
      download(movie,p.title+'-'+films[p.type]+'.mp4')
      complete()
    }catch(e){
      if(!task.signal.aborted)setError((e as Error).message)
    }finally{
      if(!task.signal.aborted)setBusy(false)
    }
  }
  return <>
    <p className="copy">{p.title} · {time(duration(p))} · {ratios[p.ratio]}<br/>
      {count} 镜动态，{p.shots.length-count} 镜静帧。按当前时间线合成，含中文字幕，H.264 · 24 fps · {voiced?'含配音':'无声'}。</p>
    {error&&<p role="alert" className="job-error">{error}</p>}
    {busy?<div className="line"><span>本机正在合成成片…</span>
      <button className="outline" onClick={()=>{controller.current?.abort();setBusy(false)}}>取消导出</button></div>:
      <button className="primary" onClick={()=>void render()}>开始合成</button>}
  </>
}
