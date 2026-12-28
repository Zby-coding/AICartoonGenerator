import {useEffect,useRef,useState,type ReactNode} from 'react'
import {duration,films,num,Stage,storage,time,type Project,type Shot} from './project'
import {adopted,choose,clipUrl,hasCurrentTake,matchingTakes,needsVideo,offset,pending,removeVersion,shotName,startTasks,type Model,type Take,type Task} from './motion'
import {Icon,ShotFrame} from './ui'
import {done,running} from './queue'
import {Player} from './Player'
import './motion.css'

type Props={
  p:Project
  library:Project[]
  update:(changes:Partial<Project>)=>void
  edit:(change:(p:Project)=>Project)=>void
  cancel:(id?:string)=>void
  notify:(text:string)=>void
}

const models={wan:'Wan 2.2 TI2V-5B',h3:'MiniMax H3'}
const profiles={
  draft:{label:'极速试片',steps:12,sizes:['640×352','352×640','480×480']},
  wan:{label:'快速',steps:20,sizes:['1280×704','704×1280','928×928']},
  h3:{label:'高质量',steps:20,sizes:['1344×768','768×1344','768×768']}
}
function renderName(t:Pick<Take,'model'|'profile'>){
  return (t.model==='wan'?'Wan 2.2':'H3')+' · '+profiles[t.profile??t.model].label
}

function status(s:Shot){
  if(s.job?.status!=='success')return '等待分镜'
  const job=s.cut?.job
  if(job?.offline)return '重连中'
  if(pending(job)&&job){
    if(job.cancelRequested)return '取消中'
    if(job.status==='queued')return job.kind==='video'?'视频排队':'动作排队'
    return job.kind==='motion'?'设计中':job.step&&job.phase==='采样'?'采样 '+job.step+'/'+job.total:job.phase||'提交中'
  }
  if(job?.status==='failed')return '生成失败'
  if(job?.status==='cancelled')return '已取消'
  const take=adopted(s)
  return take?'已采用 V'+take.version:s.cut?.motion?'静帧':'待设计'
}

function Compare({takes,action,close}:{takes:Take[];action:(t:Take)=>ReactNode;close:()=>void}){
  const area=useRef<HTMLDivElement>(null)
  function sync(play:boolean){
    for(const el of area.current!.querySelectorAll('video')){
      if(play){el.currentTime=0;void el.play().catch(()=>{})}
      else el.pause()
    }
  }
  return <div ref={area}>
    <div className="compare-pair">{takes.map(t=>
      <figure key={t.id}>
        <video controls muted playsInline src={clipUrl(t.id)}/>
        <figcaption>V{t.version} · {renderName(t)}{action(t)}</figcaption>
      </figure>)}</div>
    <div className="motion-buttons">
      <button className="outline" onClick={()=>sync(true)}><Icon name="play"/>同步重播</button>
      <button className="link" onClick={()=>sync(false)}>全部暂停</button>
      <button className="link close-compare" onClick={close}>结束对比</button>
    </div>
  </div>
}

export function MotionStage({p,library,update,edit,cancel,notify}:Props){
  const [selection,setSelection]=useState<number[]>([])
  const [batch,setBatch]=useState(false)
  const [checking,setChecking]=useState(false)
  const latest=useRef(p)
  latest.current=p
  const strip=useRef<HTMLDivElement>(null)
  const monitor=useRef<HTMLDivElement>(null)
  const [focus,setFocus]=useState<string>()
  const [compare,setCompare]=useState<string>()
  const [deleting,setDeleting]=useState(false)
  const s=p.shots[p.index]
  const job=s.cut?.job
  const busy=pending(job)
  const ready=s.job?.status==='success'
  const list=[...s.cut?.takes??[]].reverse()
  const chosen=adopted(s)
  const inUse=new Set<string>()
  for(const project of library)for(const shot of project.shots){
    const id=adopted(shot)?.id
    if(id)inUse.add(id)
    if(shot!==s)for(const take of shot.cut?.takes??[])inUse.add(take.id)
    for(const take of shot.otherCut?.takes??[])inUse.add(take.id)
  }
  const action=hasCurrentTake(s)?'重做':'生成'
  const current=list.find(t=>t.id===focus)??chosen??list.find(t=>t.board===s.job?.id)
  const other=list.find(t=>t.id===compare&&t.id!==current?.id)
  const pair=current&&other?[current,other]:undefined
  const model=p.model??'h3'
  const mode=model==='wan'&&p.profile==='draft'?'draft':model
  const profile=profiles[mode]
  const matches=matchingTakes(p,s)
  const match=matches.find(t=>t===chosen)??matches.at(-1)
  const ids=p.shots.flatMap((item,i)=>item.job?.status==='success'?[i]:[])
  const missing=ids.filter(i=>needsVideo(p.shots[i]))
  const waiting=selection.filter(i=>pending(p.shots[i].cut?.job)||!p.shots[i].cut?.motion?.trim())
  const inQueue=p.shots.filter(item=>pending(item.cut?.job)).length
  const working=p.shots.find(item=>item.cut?.job?.status==='running')
  const count=p.shots.filter(adopted).length
  const reruns=p.shots.filter(hasCurrentTake).length
  useEffect(()=>{
    if(focus||compare)monitor.current?.scrollIntoView({block:'nearest'})
  },[focus,compare])
  useEffect(()=>{
    setFocus(undefined)
    setCompare(undefined)
  },[p.index])
  useEffect(()=>{
    const list=strip.current
    const item=list?.children[p.index]
    if(!list||!item)return
    const view=list.getBoundingClientRect()
    const box=item.getBoundingClientRect()
    if(box.left<view.left||box.right>view.right)list.scrollLeft+=box.left-view.left
    if(box.top<view.top||box.bottom>view.bottom)list.scrollTop+=box.top-view.top
  },[p.index,batch])
  function change(shot:Shot){
    update({shots:p.shots.map((old,i)=>i===p.index?shot:old)})
  }
  function takeAction(t:Take){
    if(t===chosen)return <b>已采用</b>
    if(t.board!==s.job?.id)return <small>旧分镜</small>
    return <button className="link" disabled={deleting}
      onClick={()=>{change(choose(s,t.id));setFocus(t.id);setCompare(undefined)}}>采用 V{t.version}</button>
  }
  async function selectMissing(){
    setChecking(true)
    try{
      const ready=ids.filter(i=>p.shots[i].cut?.motion?.trim()&&!pending(p.shots[i].cut?.job))
      const candidates=ready.map(i=>matchingTakes(p,p.shots[i]))
      const takes=candidates.flat(), verified=new Set<string>()
      for(let start=0;start<takes.length;start+=40){
        const result=await fetch('/api/videos/available',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({takes:takes.slice(start,start+40)})})
        if(!result.ok)throw Error((await result.json()).error)
        for(const id of (await result.json()).available)verified.add(id)
      }
      if(latest.current!==p)return notify('分镜或档位已变更，请重新核对')
      const missing=ready.filter((_,i)=>!candidates[i].some(t=>verified.has(t.id)))
      const lost=candidates.filter(group=>group.length&&!group.some(t=>verified.has(t.id))).length
      setSelection(missing)
      notify(`${profile.label} · 跳过 ${ready.length-missing.length} 镜，选中 ${missing.length} 镜`+
        (lost?`，其中 ${lost} 镜的旧素材未通过核验`:''))
    }catch{notify('未能核对本机素材，原选择已保留')}
    finally{setChecking(false)}
  }
  function submit(indices:number[],kind:Task['kind'],replace=false){
    const targets=indices
    if(!targets.length)return notify('所选镜头尚未就绪或正在排队')
    try{
      const next=startTasks(p,targets,kind,replace)
      if(next.shots.every((item,i)=>item===p.shots[i]))return notify('已完成动作设计')
      if(kind==='video'&&targets.length>1&&!window.confirm(
        '使用 '+profile.label+'（'+profile.sizes[p.ratio]+'，'+profile.steps+' 步）逐一生成 '+targets.length+' 个片段？已采用的版本将保留。'))return
      update(next)
      if(kind==='video'){
        setSelection(selection.filter(i=>!targets.includes(i)))
        setBatch(false)
      }
    }catch(error){notify((error as Error).message)}
  }
  async function prioritize(id:string){
    try{
      const response=await fetch('/api/videos/'+id+'/prioritize',{method:'POST',
        headers:{'Content-Type':'application/json'},body:'{}'})
      if(!response.ok)throw Error((await response.json()).error)
      notify(`第 ${num(p.index+1)} 镜已移至队首，当前任务继续执行`)
    }catch(error){notify((error as Error).message)}
  }
  async function discard(take:Take){
    if(deleting||inUse.has(take.id)||!confirm('永久删除本机视频 V'+take.version+'？此操作无法撤销。'))return
    try{
      const latest=JSON.parse(localStorage.getItem(storage)??'null')
      if(JSON.stringify(latest?.list)!==JSON.stringify(library))return notify('项目库已变更，请刷新后再删除')
    }catch{return notify('无法核对本机项目库，已取消删除')}
    setDeleting(true)
    try{
      const result=await fetch('/api/videos/'+take.id+'/delete',{method:'POST',
        headers:{'Content-Type':'application/json'},body:'{}'})
      if(!result.ok)throw Error((await result.json()).error)
      edit(project=>({...project,shots:project.shots.map(item=>
        item.cut?.takes?.some(t=>t.id===take.id)?removeVersion(item,take.id):item)}))
      setFocus(undefined)
      setCompare(undefined)
    }catch(error){notify((error as Error).message)}
    finally{setDeleting(false)}
  }
  return <section className="motion-work">
    <div className="line workhead">
      <div><h2>动态视频</h2><p className="muted">{films[p.type]} · {count} 镜动态 / {p.shots.length-count} 镜静帧</p></div>
      <div className="motion-buttons">
        <button className="outline" onClick={()=>update({step:Stage.board})}>返回分镜</button>
        <button className="primary" disabled={!done(p)||deleting} onClick={()=>update({step:Stage.edit})}>进入时间线<Icon name="arrow"/></button>
      </div>
    </div>
    {!!inQueue&&<div className="box motion-queue line"><span aria-live="polite">
      {working?working.title+' · '+status(working):'本机队列'}
      {working?.cut?.job?.kind==='video'&&' · '+renderName(working.cut.job)}　剩余 {inQueue} 项</span>
      <button className="link" onClick={()=>cancel()}>停止队列</button></div>}
    <div className="motion-grid">
      <aside className={'box shot-picker'+(batch?' expanded':'')}>
        <div className="line shot-heading"><h3>镜头列表<span> {num(p.index+1)} / {num(p.shots.length)}</span></h3>
          <button className="link batch-toggle" aria-expanded={batch} aria-controls="batch-actions"
            onClick={()=>setBatch(!batch)}>{batch?'收起批量':selection.length?'已选 '+selection.length+' 镜':'批量选择'}</button>
          <div className="pick-actions">
          <button className="link" disabled={!missing.length} title="只勾选动作就绪、当前分镜还没有视频的镜头"
            onClick={()=>setSelection(missing)}>选未生成</button>
          <button className="link" onClick={()=>setSelection(selection.length===ids.length?[]:ids)}>
            {selection.length===ids.length?'清空选择':'全选'}</button></div>
        </div>
        <div className="motion-shots" ref={strip}>
          {p.shots.map((item,i)=><div key={i} className={i===p.index?'is-current':''}>
            <label><input type="checkbox" aria-label={'选择镜头 '+num(i+1)} disabled={item.job?.status!=='success'}
              checked={selection.includes(i)} onChange={e=>setSelection(e.target.checked?[...selection,i]:selection.filter(n=>n!==i))}/></label>
            <button onClick={()=>update({index:i})} aria-pressed={i===p.index}>
              <ShotFrame p={p} shot={item}/>
              <span><b>{item.title==='镜头 '+num(i+1)?item.title:num(i+1)+'　'+item.title}</b><small>{item.seconds}s · {status(item)}</small></span>
            </button>
          </div>)}
        </div>
        <div className="motion-stack" id="batch-actions">
          <small className="batch-profile">批量档位 · {profile.label} · {profile.sizes[p.ratio]}</small>
          <button className="link" disabled={checking||!!inQueue||!ids.length}
            title="核对首帧、动作、档位和本机文件，仅勾选缺少匹配版本的镜头" onClick={()=>void selectMissing()}>
            {checking?'核对素材中…':'按当前档选缺片'}</button>
          <button className="outline" disabled={checking||!selection.length||!!waiting.length} onClick={()=>submit(selection,'video')}>生成选中镜头 ({selection.length})</button>
          {!!waiting.length&&<small className="muted">等待动作就绪 · 第 {waiting.map(i=>i+1).join('、')} 镜</small>}
          <button className="link" disabled={!done(p)||!!inQueue} onClick={()=>submit(ids,'video')}
            aria-describedby={reruns?'batch-warning':undefined}>生成整集 · {p.shots.length} 镜</button>
          {!!reruns&&<small id="batch-warning" className="batch-profile">整集会重做 {reruns} 镜，保留已采用版本</small>}
        </div>
      </aside>
      <section className="box">
        <div className="take-monitor" ref={monitor}>
        <div className="line"><h3>{s.title}</h3><span className="motion-tag" aria-live="polite">{status(s)}</span></div>
        {current&&current!==chosen&&!other&&<p className="watch-version" role="status">正在预览 V{current.version}
          {current.board!==s.job?.id?' · 旧分镜，无法采用':' · 尚未采用'}</p>}
        {pair?<Compare takes={pair} action={takeAction} close={()=>setCompare(undefined)}/>:current?
          <video className="take-preview" key={current.id} controls muted playsInline src={clipUrl(current.id)}/>:
          <div className={'still ratio'+p.ratio}><ShotFrame p={p} shot={s}/><span className="floater">分镜首帧</span></div>}
        </div>
        <div className="take-versions">
        <div className="line version-head">
          <h3>视频版本 · {list.length}</h3>
          <button className="link" disabled={!chosen||deleting} onClick={()=>change(choose(s))}>改用静帧</button>
        </div>
        {list.length===0?<p className="muted">首次生成成功后自动采用。重做会保留原版本，可对比后再切换。</p>:
          <div className="version-list">{list.map(t=>
            <div key={t.id} className={current?.id===t.id?'viewing':''}>
              <button className="version-name" aria-pressed={current===t} onClick={()=>{setFocus(t.id);setCompare(undefined)}}>
                <Icon name="circleplay"/>预览 V{t.version} · {renderName(t)}
              </button>
              {t.elapsed!==undefined&&<small className="elapsed"><Icon name="time"/>用时 {time(Math.round(t.elapsed))}</small>}
              <div className="version-actions">
              {(!pair?.includes(t)||t===chosen)&&takeAction(t)}
              {current!==t&&(other===t?<b>对比中</b>:<button className="link" onClick={()=>setCompare(t.id)}>对比</button>)}
              <a className="link" href={clipUrl(t.id)} download={p.title+'-'+num(p.index+1)+'-v'+t.version+'.mp4'}>下载</a>
              {chosen!==t&&inUse.has(t.id)&&<small>其他项目、镜头或画风仍在使用</small>}
              <button className="muted" disabled={inUse.has(t.id)||deleting} onClick={()=>void discard(t)}>删除</button>
              </div>
            </div>)}</div>}
        {current&&<details className="take-info"><summary>查看 V{current.version} 的生成参数</summary>
          <p>{current.motion}</p><small>{models[current.model]} · {profiles[current.profile??current.model].steps} 步 · 5 秒 · 24 fps · 种子 {current.seed}</small></details>}
        </div>
      </section>
      <aside className="box">
        <div className="motion-editor">
        <div className="line"><h3>动作设计</h3><button className="link" disabled={!ready||busy}
          onClick={()=>{if(!s.cut?.motion||confirm('用 AI 重新设计本镜动作，替换当前草稿？'))submit([p.index],'motion',true)}}>
          <Icon name="wand"/>AI 设计</button></div>
        <p className="motion-prompt">{s.scale} · {s.move}　{s.prompt}</p>
        <label className="field">动作与运镜
          <textarea value={s.cut?.motion??''} rows={4} maxLength={1200}
            disabled={!ready||busy} placeholder={busy?'正在设计本镜动作…':'描述人物动作、物体运动和镜头变化'}
            onChange={e=>change({...s,cut:{...s.cut,motion:e.target.value,motionSource:undefined}})}/></label>
        </div>
        <div className="render-tools">
        <div className="line profile-head"><h3>生成档位</h3><small>{profile.sizes[p.ratio]} · {profile.steps} 步</small></div>
        <div className="motion-profile" role="group" aria-label="生成质量">
          {(['draft','wan','h3'] as const).map(m=><button key={m} aria-pressed={mode===m}
            onClick={()=>update({model:m==='draft'?'wan':m,profile:m==='draft'?'draft':undefined})}>
            {profiles[m].label}</button>)}
        </div>
        {mode==='draft'&&<p className="draft-note">低分辨率预览。换档重做后，动作和构图可能变化，定稿前请对比并采用新版。</p>}
        <details className="model-select"><summary>高级设置 · {models[model]}</summary>
          <label>视频模型<select aria-label="视频模型" value={model} onChange={e=>update({model:e.target.value as Model,profile:undefined})}>
            <option value="wan">{models.wan}</option><option value="h3">{models.h3}</option></select></label>
        </details>
        <p className="hint">原片 5 秒 · 24 fps · 无声<br/>入片 {s.seconds} 秒，{s.seconds>5?'可选择定格或循环':s.seconds<5?'可在时间线调整入点':'原速播放'}。</p>
        {job?.error&&<p role="alert" className="job-error">{job.error}</p>}
        {busy&&job?<div className="motion-stack">
          <div className="line render-status"><b>{status(s)}</b><small>{job.kind==='video'?renderName(job):'动作设计'}</small></div>
          <progress aria-label="本镜采样进度" max={job.total??20} value={job.phase==='采样'?job.step:undefined}/>
          {job.kind==='video'&&job.status==='queued'&&!job.cancelRequested&&
            <button className="primary" onClick={()=>void prioritize(job.id)}>优先生成本镜</button>}
          <button className="outline" disabled={job.cancelRequested} onClick={()=>cancel(job.id)}>取消本镜任务</button>
        </div>:<div className="motion-stack">
          <button className="primary" disabled={!ready||!s.cut?.motion?.trim()} aria-label={action+'本镜视频'}
            aria-describedby="render-target" onClick={()=>submit([p.index],'video')}>
            <Icon name="film"/>{action}<span id="render-target">第 {num(p.index+1)} 镜 · {profile.label}</span></button>
          {match&&<button className="link" onClick={()=>{setFocus(match.id);setCompare(undefined);monitor.current?.scrollIntoView({block:'nearest'})}}>
            查看同配置 V{match.version}</button>}
          {!ready&&<p className="hint">请先返回分镜编辑，生成本镜首帧。</p>}
          {ready&&!s.cut?.motion?.trim()&&<p className="hint">请先在动作设计中填写动作与运镜。</p>}
        </div>}
        </div>
      </aside>
    </div>
  </section>
}

export function CutStage({p,update}:Pick<Props,'p'|'update'>){
  const s=p.shots[p.index]
  const video=adopted(s)
  function patch(changes:Partial<Shot>){
    update({shots:p.shots.map((item,i)=>i===p.index?{...item,...changes}:item)})
  }
  function move(delta:number){
    const shots=p.shots.slice()
    const index=p.index+delta
    shots.splice(index,0,...shots.splice(p.index,1))
    update({index,shots})
  }
  return <section className="box stage cut-stage">
    <div className="line"><h2>时间线精剪</h2><b>{time(duration(p))}</b></div>
    <Player key={[p.index,s.seconds,duration(p,p.index),video?.id,s.cut?.tail].join('-')} project={p} start={p.index} loops="current"/>
    <div className="clips">{p.shots.map((item,i)=><button key={i} style={{flex:item.seconds}}
      aria-label={'编辑镜头 '+num(i+1)} onClick={()=>update({index:i})} className={i===p.index?'current':''}>
      <ShotFrame p={p} shot={item}/><small>{num(i+1)} · {adopted(item)?'动态':'静帧'} {item.seconds}s</small>
    </button>)}</div>
    <div className="line"><h3>{shotName(p.index,s.title)}</h3>
      <div className="motion-buttons">
        <button className="link" disabled={p.index===0||running(p)} onClick={()=>move(-1)}>前移</button>
        <button className="link" disabled={p.index===p.shots.length-1||running(p)} onClick={()=>move(1)}>后移</button>
      </div>
    </div>
    <div className="cut-options">
      <label>素材<select value={video?.id??''} onChange={e=>patch(choose(s,e.target.value||undefined))}>
        <option value="">静帧</option>
        {s.cut?.takes?.filter(t=>t.board===s.job?.id).map(t=><option value={t.id} key={t.id}>V{t.version} · {renderName(t)}</option>)}
      </select></label>
      <label>入片时长<select value={s.seconds} onChange={e=>patch({seconds:Number(e.target.value)})}>
        {[2,3,4,5,6,8,10].map(t=><option value={t} key={t}>{t} 秒</option>)}</select></label>
      {video&&s.seconds<5&&<label>入点 · {offset(s).toFixed(1)} 秒
        <input type="range" aria-label="入点" min="0" max={5-s.seconds} step="0.1" value={offset(s)}
          onChange={e=>patch({cut:{...s.cut,offset:Number(e.target.value)}})}/></label>}
      {video&&s.seconds>5&&<label>超出 5 秒<select value={s.cut?.tail??'hold'}
        onChange={e=>patch({cut:{...s.cut,tail:e.target.value==='loop'?'loop':'hold'}})}>
        <option value="hold">定格末帧</option><option value="loop">循环播放</option></select></label>}
    </div>
    <label className="field">本镜字幕<textarea maxLength={80} rows={2} value={s.caption} onChange={e=>patch({caption:e.target.value})}/></label>
    <div className="line actions"><button className="outline" onClick={()=>update({step:Stage.motion})}>返回动态视频</button>
      <button className="primary" onClick={()=>update({step:Stage.preview})}>预览与导出<Icon name="arrow"/></button></div>
  </section>
}
