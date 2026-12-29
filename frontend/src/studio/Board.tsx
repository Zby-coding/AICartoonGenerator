import {useLayoutEffect,useRef,useState} from 'react'
import {clearShot,num,ratios,time,Stage,type Project,type Shot} from './project'
import {pending} from './motion'
import {done,stateOf} from './queue'
import {Frame,ShotFrame,Icon,Pick,StyleTabs,type SetOption} from './ui'
import {LOCAL} from './project'
import {active,imageUrl,retryable} from './images'
import {clearBoth,cueFor,presenceLabels} from './continuity'
import {ShotPlan} from './ShotPlan'

export function Status({label}:{label:string}){
  return <span className={'state '+(label==='已完成'?'ok':label==='草稿'?'':'busy')}>{label}</span>
}

interface BoardProps {
  p:Project
  update:(changes:Partial<Project>)=>void
  change:SetOption
  watch:(project:Project,index?:number)=>void
  batch:()=>void
  run:(indices:number[])=>void
  openMotion:()=>void
  remove:()=>void
}

function ShotField({label,choices,value,onChange}:{
  label:string; choices:(string|number)[]; value:string|number; onChange:(value:string)=>void
}){
  return <label>{label}<select value={value} onChange={e=>onChange(e.target.value)}>
    {choices.map(v=><option value={v} key={v}>{v}{typeof v==='number'?' 秒':''}</option>)}
  </select></label>
}

export function Board({p,update,change,watch,batch,run,remove,openMotion}:BoardProps){
  const board=useRef<HTMLDivElement>(null)
  const [showList,setShowList]=useState(true)
  const [showSettings,setShowSettings]=useState(true)
  const [mobilePanel,setMobilePanel]=useState<'list'|'canvas'|'settings'>('canvas')
  const shot=p.shots[p.index]
  const local=p.engine===LOCAL
  const src=imageUrl(shot.job)
  const locked=!!shot.until||active(shot.job)||pending(shot.cut?.job)
  const starts=[0]
  for(const s of p.shots)starts.push(starts[starts.length-1]+s.seconds)
  const total=starts[p.shots.length]
  useLayoutEffect(()=>{
    const selected=board.current!.querySelectorAll<HTMLElement>('.chosen,.current')
    function reveal(){
      for(const el of selected){
        const row=el.parentElement!
        row.scrollTop=el.offsetTop-(row.clientHeight-el.offsetHeight)/2
        row.scrollLeft=el.offsetLeft-(row.clientWidth-el.offsetWidth)/2
      }
    }
    reveal()
    window.addEventListener('resize',reveal)
    return ()=>window.removeEventListener('resize',reveal)
  },[p.index])

  function edit(changes:Partial<Shot>){
    const shots=p.shots.slice()
    const textOnly=changes.caption!==undefined||changes.seconds!==undefined
    shots[p.index]={...(local&&textOnly?shot:clearBoth(shot)),...changes}
    update({shots})
  }
  function add(){
    const next:Shot={title:'新增镜头',scale:'远景',move:'缓慢推进',prompt:'',caption:'',seconds:4,img:shot.img,status:'草稿'}
    update({shots:[...p.shots,next],index:p.shots.length})
  }
  return <>
    <div className="workhead line">
      <div className="flex"><h2>分镜编辑</h2>
        <span className="muted" id="summary">第 01 集　·　{p.shots.length} 个镜头　·　{time(total)}</span>
      </div>
      <div className="flex">
        <Pick field="engine" value={p.engine} change={change}/>
        <div className="panel-toggles" aria-label="显示面板">
          <button className={showList?'is-on':''} aria-pressed={showList} onClick={()=>setShowList(!showList)}>
            <Icon name="grid"/>分镜列表
          </button>
          <button className={showSettings?'is-on':''} aria-pressed={showSettings} onClick={()=>setShowSettings(!showSettings)}>
            <Icon name="edit"/>镜头设置
          </button>
        </div>
        {local&&p.shots.some(s=>s.status==='已完成')&&
          <button className="outline" onClick={()=>openMotion()}><Icon name="film"/>生成动态视频</button>}
        <button className="primary" onClick={batch}><Icon name="layers"/>{done(p)?'预览成片':'批量生成'}</button>
      </div>
    </div>
    <div className="mobile-panel-tabs" role="tablist" aria-label="分镜工作区">
      <button role="tab" aria-selected={mobilePanel==='list'} onClick={()=>{setShowList(true);setMobilePanel('list')}}>镜头列表</button>
      <button role="tab" aria-selected={mobilePanel==='canvas'} onClick={()=>setMobilePanel('canvas')}>画面编辑</button>
      <button role="tab" aria-selected={mobilePanel==='settings'} onClick={()=>{setShowSettings(true);setMobilePanel('settings')}}>镜头设置</button>
    </div>
    <div className={`board${showList?'':' list-hidden'}${showSettings?'':' settings-hidden'} mobile-${mobilePanel}`} ref={board}>
      <aside className="box shotlist" hidden={!showList}>
        <div className="line"><h3>分镜列表 <small>{p.shots.length}</small></h3>
          <button className="x" title="新增镜头" aria-label="新增镜头" onClick={add}><Icon name="plus"/></button>
        </div>
        <div className="takes">{p.shots.map((s,i)=>
          <button key={i} className={'take '+(p.index===i?'chosen':'')} aria-pressed={p.index===i}
            onClick={()=>{update({index:i});setMobilePanel('canvas')}}>
            <div><ShotFrame p={p} shot={s}/><small>{num(i+1)}</small></div>
            <span><b>{s.title}</b><small>{s.scale}　·　{s.seconds} 秒</small></span>
          </button>)}</div>
      </aside>
      <section className="centerstage">
        <div className="box monitor">
          <div className="line">
            <h3 aria-live="polite"><span>{num(p.index+1)} / {num(p.shots.length)}</span>{shot.title}</h3>
            <StyleTabs type={p.type} change={type=>change('type',type)}/>
          </div>
          <div className={'still ratio'+p.ratio}>
            <ShotFrame key={p.index} p={p} shot={shot}/>
            <span className="floater">{ratios[p.ratio]}　·　{local?(src?'本机生成':'等待生成'):'示例画面'}</span>
            <div className="subtitle" id="subtitle">{shot.caption}</div>
          </div>
          <div className="line transport">
            <div className="flex">
              <button disabled={!p.index} aria-label="上一镜" onClick={()=>update({index:p.index-1})}><Icon name="previous"/></button>
              <button className="smallplay" onClick={()=>watch(p,p.index)} title="从当前镜头预览" aria-label="从当前镜头预览"><Icon name="play"/></button>
              <button disabled={p.index===p.shots.length-1} aria-label="下一镜" onClick={()=>update({index:p.index+1})}><Icon name="next"/></button>
              <span>{time(starts[p.index])} <em>/ {time(total)}</em></span>
            </div>
            <button onClick={()=>watch(p)}><Icon name="circleplay"/>连播预览</button>
          </div>
        </div>
        <div className="box clipbox">
          <div className="line"><h3>分镜时间线</h3><span className="muted"><Icon name="time"/> {total} 秒</span></div>
          <div className="clips landscape">{p.shots.map((s,i)=>
            <button style={{flex:s.seconds}} key={i} className={p.index===i?'current':''} title={s.title}
              aria-label={'镜头 '+num(i+1)+' '+s.title} aria-pressed={p.index===i} onClick={()=>update({index:i})}>
              <time>{time(starts[i])}</time>
              <ShotFrame p={p} shot={s}/><small>{s.seconds}s</small>
            </button>)}</div>
        </div>
      </section>
      <aside className="box editshot" hidden={!showSettings}>
        <div className="line"><h3>镜头设置</h3><Status label={stateOf(shot)}/></div>
        {local&&<details className="cue-detail">
          <summary>本镜出镜清单 · {presenceLabels[cueFor(p,shot).presence]}</summary>
          <ShotPlan {...{p,update}} only={p.index} busy={locked}/>
        </details>}
        <button className="actor" onClick={()=>update({step:Stage.role})}>
          <Frame index={4} type={p.type} local={local} src={imageUrl(p.character)}/><span>{local?'主角设定 · ':''}{p.role}</span><Icon name="lock"/><Icon name="right"/>
        </button>
        <fieldset disabled={locked}>
          <label className="field">画面描述<textarea rows={4} maxLength={Math.max(500,shot.prompt.length)}
            value={shot.prompt} onChange={e=>edit({prompt:e.target.value})}/></label>
          <div className="pair">
            <ShotField label="景别" choices={['远景','全景','中景','近景','特写']} value={shot.scale} onChange={scale=>edit({scale})}/>
            <ShotField label="运镜" choices={['固定','缓慢推进','缓慢拉远','跟随','横移']} value={shot.move} onChange={move=>edit({move})}/>
          </div>
          <label className="field">台词 / 旁白<textarea maxLength={80} rows={2}
            value={shot.caption} onChange={e=>edit({caption:e.target.value})}/></label>
          <div className="line duration">
            <ShotField label="时长" choices={[2,3,4,5,6,8,10]} value={shot.seconds} onChange={v=>edit({seconds:Number(v)})}/>
            <button className="outline" aria-describedby="board-target" onClick={()=>run([p.index])}><Icon name="redo"/>{retryable(shot.job)?'重试此镜':'生成此镜'}</button>
          </div>
        </fieldset>
        <p className="hint"><b id="board-target">第 {num(p.index+1)} 镜</b> · {local?'本机 AI 根据角色图、描述、景别和运镜生成分镜图。':'演示模式仅模拟排队。台词和时长会同步到预览，画面使用预置素材。'}{' '}
          {src&&<a className="link" href={src} download={'分镜'+num(p.index+1)+'.png'}>下载分镜图　</a>}
          <button className="link" onClick={remove} disabled={p.shots.length<2||locked}>移除此镜</button></p>
      </aside>
    </div>
  </>
}
