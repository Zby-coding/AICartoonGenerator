import {useLayoutEffect, useState, type ReactNode} from 'react'
import {clearShot,duration,films,num,ratios,splitStory,steps,Stage,type Step,type Project} from './project'
import {done,running,stateOf,stopQueue} from './queue'
import {Frame,ShotFrame,Icon,Logo,OptionsBar,Pick,StyleTabs,type SetOption} from './ui'
import {MotionStage,CutStage} from './MotionStage'
import {adopted,pending,startTasks} from './motion'
import {Board,Status} from './Board'
import {Player} from './Player'
import {ExportPanel,MoviePanel,exportJSON} from './ExportPanel'
import {LOCAL,DEMO_CLOUD,DEMO_LOCAL,type Engine} from './project'
import {active,imageUrl,jobLabel,resetCharacter,restoreImage,retryable} from './images'
import {changeStyle,clearBoth} from './continuity'
import {ShotPlan} from './ShotPlan'
import {VoicePanel} from './VoicePanel'

export type Overlay={title:string;body:ReactNode|((project:Project)=>ReactNode);wide?:boolean}
interface Props {
  topbar:ReactNode
  home:()=>void
  p:Project
  library:Project[]
  edit:(change:(item:Project)=>Project)=>void
  update:(changes:Partial<Project>)=>void
  run:(indices:number[])=>void
  generate:(targets:'character'|number[],approve?:boolean)=>void
  cancel:(id?:string)=>void
  changeMode:(engine:Engine)=>void
  notify:(text:string)=>void
  projects:()=>void
  upload:()=>void
  watch:(project:Project,index?:number)=>void
  show:(overlay:Overlay)=>void
  close:()=>void
  modalOpen:boolean
  removeShot:()=>void
}

export function Studio({topbar,home,p,library,edit,update,run,generate,cancel,changeMode,notify,projects,upload,watch,show,close,modalOpen,removeShot}:Props){
  useLayoutEffect(()=>{window.scrollTo(0,0)},[p.step])
  const [count,setCount]=useState('')
  const busy=running(p)
  const local=p.engine===LOCAL
  const hasVideo=p.shots.some(adopted)
  const stages:Step[]=local?[Stage.script,Stage.role,Stage.board,Stage.motion,Stage.edit,Stage.preview]:
    [Stage.script,Stage.role,Stage.board,Stage.queue,Stage.preview]
  const stageIndex=stages.indexOf(local&&p.step===Stage.queue?Stage.board:p.step)
  const portrait=p.character
  const portraitUrl=imageUrl(portrait)
  function step(step:Step,index=p.index){
    if(step>Stage.script&&!p.confirmed)return notify('请先确认剧本，拆解分镜')
    if(step>Stage.role&&!p.locked)return notify('请先确认角色形象')
    if(step===Stage.motion){
      if(!local||!p.shots.some(s=>s.job?.status==='success'))return notify('请先生成分镜图')
      const missing=p.shots.flatMap((s,i)=>s.cut?.job||s.cut?.motion!==undefined?[]:[i])
      return update({...startTasks(p,missing,'motion'),step})
    }
    if((step===Stage.preview||step===Stage.edit)&&!done(p))return notify('请先在生成队列完成全部分镜')
    update({step,index})
  }
  const change:SetOption=(key,value)=>{
    if(p[key]===value)return
    if(busy)return notify('请先停止队列或等待生成完成')
    if(key==='engine'){
      if(value!==LOCAL&&value!==DEMO_CLOUD&&value!==DEMO_LOCAL)return
      if(local||value===LOCAL)changeMode(value)
      else update({engine:value})
    }
    else if(local&&key==='type')update(changeStyle(p,value))
    else update({[key]:value,shots:p.shots.map(local?clearBoth:clearShot)})
  }
  function confirmStory(){
    if(!p.idea.trim()||!p.title.trim())return notify('请填写项目名称和剧本')
    if(p.confirmed)return step(Stage.role)
    const total=local&&count?Number(count):undefined
    if(total!==undefined&&(!Number.isInteger(total)||total<1||total>120))return notify('镜头数量应为 1 至 120')
    update({...resetCharacter(p),shots:splitStory(p.idea,total),confirmed:true,index:0,step:Stage.role})
    setCount('')
  }
  function roleEdit(changes:Partial<Project>){
    update({...changes,...resetCharacter(p)})
  }
  function confirmRole(){
    if(!p.role.trim())return notify('请先填写角色名')
    if(local&&portrait?.status!=='success')return notify('请先生成角色图')
    update({locked:true,step:Stage.board})
  }
  function batch(){
    if(done(p))return step(Stage.preview)
    run(p.shots.flatMap((shot,i)=>shot.status==='已完成'?[]:[i]))
  }
  function remove(){
    show({title:'移除分镜',body:<>
      <p className="copy">确定移除「{p.shots[p.index].title}」及其修改？</p>
      <div className="line"><button className="outline" onClick={close}>取消</button>
        <button className="primary" onClick={()=>{removeShot();close()}}>确认移除</button></div>
    </>})
  }
  function stop(){
    if(local)return cancel()
    update(stopQueue(p))
    notify('队列已停止，已完成的分镜会保留')
  }
  function openExport(){
    show({title:'导出分镜样片',body:<ExportPanel p={p} complete={()=>{close();notify('已导出无声分镜样片')}}/>})
  }

  function openMovie(){
    show({title:'导出 MP4 成片',body:<MoviePanel p={p} complete={()=>{close();notify('已导出 MP4 成片')}}/>})
  }
  function openVoice(){
    show({title:'配音设置',wide:true,body:current=>
      <VoicePanel p={current} update={update} edit={edit} notify={notify}/>})
  }
  return <div className="studio-shell">
    <aside className="workflow-rail" aria-label="创作导航">
      <div className="rail-brand"><Logo home={home}/></div>
      <div className="rail-context"><small>创作工作台</small><b>{p.title}</b><span>{local?'本机 AI':'演示模式'}</span></div>
      <div className="stepbar-title"><span>创作流程</span><small>{Math.max(1,stageIndex+1)} / {stages.length}</small></div>
      <nav className={local?"stepbar six":"stepbar"} aria-label="创作步骤">{stages.map((i,n)=>
        <button key={steps[i]} aria-label={steps[i]} data-short={['剧本','角色','分镜','队列','导出','动态','精剪'][i]}
          aria-current={n===stageIndex?'step':undefined} onClick={()=>step(i)}
          className={n===stageIndex?'now':n<stageIndex?'past':''}><span>{n<stageIndex?<Icon name="check"/>:n+1}</span><b>{steps[i]}</b></button>)}
      </nav>
      <div className="rail-apps">
        <button aria-label="我的项目（侧栏）" onClick={projects}><Icon name="folder"/>我的项目</button>
        <button aria-label="返回首页（侧栏）" onClick={home}><Icon name="film"/>返回首页</button>
      </div>
    </aside>
    <div className="studio-pane">
      {topbar}
      <main id="studio">
      <div className="studioarea">
      {p.step===Stage.script&&<section className="box stage">
        <div className="line"><h2>写下你的故事</h2>
          <button className="link" disabled={busy} onClick={upload}><Icon name="plus"/>导入剧本</button>
        </div>
        <p className="note">可输入一句灵感或粘贴完整剧本。自定义文本按段落和句子拆分，{local?'图片由本机显卡生成。':'画面使用示例素材。'}</p>
        <div className="formpair">
          <label>项目名称<input value={p.title} maxLength={36} onChange={e=>update({title:e.target.value})}/></label>
          <div><b>画面设置</b><div className="flex"><OptionsBar options={p} change={change}/></div></div>
        </div>
        <label className="field">故事或剧本<textarea maxLength={20000} rows={9} placeholder="在这里输入故事…"
          disabled={busy} value={p.idea} onChange={e=>update({idea:e.target.value,confirmed:false})}/></label>
        {local&&!p.confirmed&&<label className="field">镜头数量
          <input type="number" min="1" max="120" value={count} disabled={busy}
            placeholder="留空自动拆分，多于句数时复用原句，可逐镜修改" onChange={e=>setCount(e.target.value)}/>
        </label>}
        {busy&&<p className="note">请先停止队列或等待生成完成，再修改剧本。</p>}
        <div className="line actions"><button className="outline" onClick={projects}>我的项目</button>
          <button className="primary" onClick={confirmStory}><Icon name="spark"/>确认剧本并拆分</button>
        </div>
      </section>}
      {p.step===Stage.role&&<section className="box stage">
        <div className="line"><h2>{local?'确认创作设定':'确认主角形象'}</h2><StyleTabs type={p.type} change={type=>change('type',type)}/></div>
        <p className="note">{local?'本机 AI 使用 FLUX.2 Klein 生成定妆照，确认后作为分镜参考。':'演示使用《云上来信》的固定示例画面，不调用模型。'} {busy?'请先停止队列或等待生成完成，再修改角色。':'角色设定可修改，确认后用于整集分镜。'}</p>
        <div className="roleLayout">
          <div className="cover"><Frame index={2} type={p.type} local={local} src={portraitUrl}/>
            <div>{films[p.type]} · {local?(portrait?jobLabel(portrait):'等待生成角色图'):'示例形象'}</div>
          </div>
          <div>
            <label className="field">角色名<input maxLength={20} disabled={busy} value={p.role} onChange={e=>roleEdit({role:e.target.value})}/></label>
            <label className="field">外貌与性格<textarea rows={6} maxLength={500} placeholder="输入角色的服饰、发型与性格特征…"
              disabled={busy} value={p.look} onChange={e=>roleEdit({look:e.target.value})}/></label>
            {local&&<div className="local-actions">
              {active(portrait)&&portrait?<div aria-live="polite">
                <span>{portrait.offline?'服务连接中断，正在重连':portrait.cancelRequested?'正在取消':portrait.phase||'提交中'}</span>
                <progress max={portrait.total} value={portrait.step||undefined}/>
                <button className="link" disabled={portrait.cancelRequested} onClick={()=>cancel(portrait.id)}>取消生成</button>
              </div>:<>
                {portrait?.error&&<p role="alert">{portrait.error}</p>}
                <button className="outline" disabled={busy} onClick={()=>generate('character')}>
                  <Icon name="spark"/>{retryable(portrait)?'重试角色图':portraitUrl?'重新生成角色图':'生成角色图'}
                </button>
                {portraitUrl&&<a href={portraitUrl} download="角色图.png" className="link">下载角色图</a>}
                {portrait?.previous&&<button className="link" onClick={()=>update(restoreImage(p,'character'))}>保留原图</button>}
              </>}
            </div>}
          </div>
        </div>
        {local&&<ShotPlan {...{p,update,busy}}/>}
        <div className="line actions">
          <button className="outline" onClick={()=>step(Stage.script)}>上一步</button>
          {local&&portrait?.status!=='success'&&!busy?
            <button className="primary" onClick={()=>generate('character',true)}><Icon name="spark"/>确认整套设定并定妆</button>:
          <button className="primary" disabled={local&&portrait?.status!=='success'} onClick={confirmRole}><Icon name="lock"/>确认角色，进入分镜</button>}
        </div>
      </section>}
      {p.step===Stage.board&&<Board {...{p,update,change,watch,batch,run,remove}} openMotion={()=>step(Stage.motion)}/>}
      {p.step===Stage.motion&&<MotionStage {...{p,library,edit,update,cancel,notify}}/>}
      {p.step===Stage.edit&&<CutStage {...{p,update}}/>}
      {p.step===Stage.queue&&<Queue {...{p,change,step,run,batch,stop,cancel,update}}/>}
      {p.step===Stage.preview&&<section className="box stage finalcut">
        <div className="line"><h2>{p.title}</h2><Status label="已完成"/></div>
        <p className="note">{films[p.type]} · {ratios[p.ratio]} · {duration(p)} 秒　/　{hasVideo?'已采用 '+p.shots.filter(adopted).length+' 个动态片段':'静态分镜预演'}，含字幕，{p.shots.some(s=>s.caption.trim()&&(s.voice||p.voice))?'已配置配音':'未启用配音'}。</p>
        {p.shots.some(s=>pending(s.cut?.job))&&<p className="hint">仍有任务进行中，导出使用当前已采用的素材。</p>}
          <Player project={p} pause={modalOpen} loops={local?'all':undefined} onEditLoop={index=>step(Stage.edit,index)}/>
        <div className="line actions">
          <button className="outline" onClick={()=>step(Stage.board)}>返回编辑</button>
          <div className="flex">
            <button className="outline" onClick={()=>exportJSON(p)}>分镜 JSON</button>
            {local&&<button className="outline" onClick={openVoice}>配音设置</button>}
            {local&&<button className="outline" onClick={()=>step(Stage.edit)}>编辑时间线</button>}
            <button className={local?'outline':'primary'} onClick={openExport}><Icon name="save"/>{hasVideo?'静帧 WebM':'导出样片'}</button>
            {local&&<button className="primary" onClick={openMovie}>导出 MP4</button>}
          </div>
        </div>
      </section>}
      </div>
      </main>
    </div>
  </div>
}

interface QueueProps {
  update:Props['update']
  cancel:(id?:string)=>void
  p:Project; change:SetOption; step:(step:Step)=>void
  run:(indices:number[])=>void; batch:()=>void; stop:()=>void
}
function Queue({p,change,step,run,batch,stop,cancel,update}:QueueProps){
  const count=p.shots.filter(s=>s.status==='已完成').length
  const local=p.engine===LOCAL
  const processing=p.shots.find(s=>s.job?.status==='running')?.job
  // Reserve one step for decoding and persisting the sampled image.
  const partial=processing?.total?(processing.step||0)/(processing.total+1):0
  return <section className="box stage">
    <div className="line"><h2>生成队列</h2><Pick field="engine" value={p.engine} change={change}/></div>
    <p className="note">{local?'本机显卡逐镜生成分镜图，完成后自动保存。':
      (p.engine?'云端按固定并发排队，本次演示以 2 个并发为例。':'本地速度由设备决定，本次演示逐镜处理。')+'模拟生成，不消耗点数或调用真实算力。'}
      {processing&&<span aria-live="polite"> {processing.offline?'正在重连':processing.phase} · {processing.step}/{processing.total}</span>}
    </p>
    <div className="line"><b aria-live="polite">已完成 {count} / {p.shots.length}</b>
      <button className="link" onClick={()=>step(Stage.board)}>返回分镜编辑</button>
    </div>
    <div className="progress"><i style={{width:(count+partial)/p.shots.length*100+'%'}}/></div>
    <div className="qrows">{p.shots.map((s,i)=>
      <div className="qrow" key={i}>
        <ShotFrame p={p} shot={s}/><b>{num(i+1)}　{s.title}
          {s.job?.error&&<small className="job-error" role="alert">{s.job.error}</small>}
        </b><span className="muted">{s.seconds} 秒</span>
        <Status label={stateOf(s)}/>
        {s.job?.previous&&retryable(s.job)&&<button className="link" onClick={()=>update(restoreImage(p,i))}>保留原图</button>}
        {active(s.job)?<button className="link" disabled={s.job?.cancelRequested} onClick={()=>cancel(s.job?.id)}>取消</button>:
          <button className="link" disabled={!!s.until} onClick={()=>run([i])}>{retryable(s.job)?'重试':s.status==='已完成'?'重新生成':'单镜生成'}</button>}
      </div>)}
    </div>
    <div className="line actions">
      <button className="outline" onClick={()=>exportJSON(p)}><Icon name="save"/>导出分镜</button>
      {local&&count>0&&<button className="outline" onClick={()=>step(Stage.motion)}><Icon name="film"/>生成动态视频</button>}
      {running(p)?<button className="outline" onClick={stop}>停止队列</button>
        :<button className="primary" onClick={batch}>{done(p)?'预览与导出':'生成待处理分镜'}<Icon name="arrow"/></button>}
    </div>
  </section>
}
