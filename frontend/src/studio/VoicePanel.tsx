import {useEffect,useRef,useState} from 'react'
import type {Project, Voice} from './project'

export const speakers = [
  ['Serena','温柔旁白'],
  ['Vivian','清亮女主'],
  ['Uncle_Fu','沉稳男声'],
  ['Dylan','京腔青年'],
  ['Eric','川味青年'],
  ['Ryan','英文男声'],
  ['Aiden','英文男声'],
  ['Ono_Anna','日语女声'],
  ['Sohee','韩语女声'],
] as const

export function VoicePanel({p,update,edit,notify}:{
  p:Project
  update:(changes:Partial<Project>)=>void
  edit:(change:(item:Project)=>Project)=>void
  notify:(text:string)=>void
}){
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [uploading,setUploading]=useState(false)
  const [audio,setAudio]=useState<{url:string;label:string}>()
  const uploadAbort=useRef<AbortController|null>(null)
  const voice=p.voice
  const shotClone=p.shots.find(s=>s.voice?.mode==='clone')?.voice
  const reference=voice?.reference??shotClone?.reference
  const matchingClone=p.shots.find(s=>s.voice?.mode==='clone'&&s.voice.reference===reference)?.voice
  const referenceText=voice?.referenceText??matchingClone?.referenceText
  const projectValue=voice?.mode==='clone'?'clone':voice?.speaker??''
  const hasVoice=p.shots.some(s=>s.caption.trim()&&(s.voice||p.voice))
  useEffect(()=>()=>{uploadAbort.current?.abort();uploadAbort.current=null},[])

  function setProject(next?:Voice){update({voice:next})}
  function choose(value:string){
    setError('')
    if(!value)return setProject(undefined)
    if(value==='clone'){
      if(!reference)return setError('请先上传参考音频')
      return setProject({mode:'clone',reference,...(referenceText?{referenceText}:{}),
        ...(voice?.style?{style:voice.style}:{})})
    }
    setProject({mode:'preset',speaker:value,...(voice?.style?{style:voice.style}:{}),
      ...(reference?{reference}:{}),...(referenceText?{referenceText}:{})})
  }
  function setStyle(value:string){
    if(voice?.mode==='preset')update({voice:{...voice,style:value||undefined}})
  }
  function setReferenceText(value:string){
    if(voice?.mode==='clone')update({voice:{...voice,referenceText:value||undefined}})
  }
  async function upload(file:File){
    if(file.size>20*1024*1024)return setError('参考音频不能超过 20 MB')
    const controller=new AbortController()
    uploadAbort.current?.abort()
    uploadAbort.current=controller
    setUploading(true)
    setError('')
    try{
      const response=await fetch('/api/tts/references',{
        method:'POST',headers:{'Content-Type':file.type||'application/octet-stream'},body:file,
        signal:controller.signal,
      })
      const result=await response.json().catch(()=>({}))
      if(controller.signal.aborted)return
      if(!response.ok)throw Error(result.error||'参考音频上传失败')
      edit(item=>({...item,voice:{mode:'clone',reference:result.id,
        ...(item.voice?.style?{style:item.voice.style}:{})}}))
      notify('已保存参考音频（'+Number(result.seconds).toFixed(1)+' 秒）')
    }catch(e){
      if((e as Error).name==='AbortError')return
      setError((e as Error).message)
    }finally{
      if(uploadAbort.current===controller){
        uploadAbort.current=null
        setUploading(false)
      }
    }
  }
  function chooseShot(index:number,value:string){
    edit(item=>({...item,shots:item.shots.map((shot,i)=>{
      if(i!==index)return shot
      if(!value)return {...shot,voice:undefined}
      if(value==='clone'){
        if(!reference)return shot
        return {...shot,voice:{mode:'clone',reference,...(referenceText?{referenceText}:{})}}
      }
      return {...shot,voice:{mode:'preset',speaker:value}}
    })}))
  }
  async function preview(index:number){
    const shot=p.shots[index]
    const selected=shot.voice??p.voice
    if(!selected)return notify('请先启用项目配音或为该镜头选择音色')
    if(!shot.caption.trim())return notify('该镜头没有台词')
    setBusy(true)
    setError('')
    try{
      const response=await fetch('/api/tts',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({text:shot.caption,voice:selected}),
      })
      const result=await response.json().catch(()=>({}))
      if(!response.ok)throw Error(result.error||'配音任务提交失败')
      let job=result
      for(let attempt=0;attempt<1800;attempt++){
        if(job.status==='success')break
        if(job.status==='failed'||job.status==='cancelled')throw Error(job.error||'配音生成失败')
        await new Promise(resolve=>setTimeout(resolve,500))
        const status=await fetch('/api/tts/'+job.id)
        job=await status.json().catch(()=>({}))
        if(!status.ok)throw Error(job.error||'无法读取配音任务')
      }
      if(job.status!=='success')throw Error('配音生成超时')
      setAudio({url:'/api/tts/'+job.id+'/audio.wav?v='+Date.now(),label:shot.title})
    }catch(e){
      setError((e as Error).message)
    }finally{
      setBusy(false)
    }
  }

  return <div className="voice-panel">
    <p className="note">本机 Qwen3-TTS 0.6B 支持预设音色、逐镜头覆盖和参考音频克隆。项目和镜头都未配置配音时，导出保持静音。</p>
    {error&&<p role="alert" className="job-error">{error}</p>}
    <div className="voice-config">
      <label className="field">项目默认配音
        <select value={projectValue} onChange={e=>choose(e.target.value)}>
          <option value="">不启用（默认静音）</option>
          {speakers.map(([id,description])=><option key={id} value={id}>{id} · {description}</option>)}
          {reference&&<option value="clone">克隆音色 · 已上传参考音频</option>}
        </select>
      </label>
      {voice?.mode==='preset'&&<label className="field">情景语气（高配模型生效）
        <input maxLength={300} placeholder="例如：温柔、克制、紧张、轻快" value={voice.style??''}
          onChange={e=>setStyle(e.target.value)}/>
      </label>}
      {voice?.mode==='clone'&&<label className="field">参考文本（可选，填写后克隆质量更好）
        <input maxLength={500} placeholder="填写参考音频中说的那句话" value={voice.referenceText??''}
          onChange={e=>setReferenceText(e.target.value)}/>
      </label>}
    </div>
    <div className="voice-upload">
      <label className="outline voice-file">上传参考音频
        <input type="file" accept="audio/*,.wav,.mp3,.m4a,.flac,.ogg" disabled={uploading}
          onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)void upload(file)}}/>
      </label>
      <span className="muted">{uploading?'正在校验音频…':'WAV / MP3 / M4A / FLAC / OGG，0.5–30 秒，最大 20 MB'}</span>
    </div>
    <div className="voice-shots">
      {p.shots.map((shot,index)=><div className="voice-row" key={index}>
        <div className="voice-copy"><b>{String(index+1).padStart(2,'0')} · {shot.title}</b><small>{shot.caption||'（无台词）'}</small></div>
        <select aria-label={'镜头 '+(index+1)+' 音色'} value={shot.voice?.mode==='clone'?'clone':shot.voice?.mode==='preset'?shot.voice.speaker??'':''}
          onChange={e=>chooseShot(index,e.target.value)}>
          <option value="">跟随项目</option>
          {speakers.map(([id,description])=><option key={id} value={id}>{id} · {description}</option>)}
          {reference&&<option value="clone">克隆音色</option>}
        </select>
        <button className="outline" disabled={busy||!shot.caption.trim()||!(shot.voice??p.voice)}
          onClick={()=>void preview(index)}>{busy?'生成中…':'试听'}</button>
      </div>)}
    </div>
    {busy&&<p className="note">正在生成配音；首次加载模型可能需要一些时间，请保持本机服务窗口打开。</p>}
    {audio&&<div className="voice-audio"><b>{audio.label} · 配音试听</b>
      <audio key={audio.url} controls autoPlay src={audio.url}/>
    </div>}
    {!hasVoice&&<p className="hint">当前项目保持静音。选择预设音色或上传参考音频后，试听和导出才会使用配音。</p>}
  </div>
}
