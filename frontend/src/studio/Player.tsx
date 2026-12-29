import {useEffect,useMemo,useRef,useState} from 'react'
import {atTime,duration,num,time,type Project} from './project'
import {adopted,clipUrl,loopPoints,sourceTime} from './motion'
import {ShotFrame,Icon} from './ui'

export function Player({project,start=0,autoplay=false,pause=false,loops,onEditLoop}: {
  project:Project; start?:number; autoplay?:boolean;pause?:boolean;loops?:'current'|'all';onEditLoop?:(index:number)=>void
}){
  const [position,setPosition]=useState(()=>duration(project,start))
  const screen=useRef<HTMLDivElement>(null)
  const [playing,setPlaying]=useState(autoplay)
  const [failed,setFailed]=useState<string>()
  const [anchor,setAnchor]=useState<{time:number;end?:number}>({time:position})
  const points=useMemo(()=>loops?loopPoints(project).filter(point=>loops==='all'||point.index===start):[],[project,start,loops])
  const reviewing=points.find(point=>point.end===anchor.end)
  const total=duration(project)
  const shot=atTime(project,position)
  const video=adopted(shot)
  const unavailable=video&&failed===video.id
  const localTime=position-duration(project,project.shots.indexOf(shot))
  useEffect(()=>{if(pause)setPlaying(false)},[pause])

  useEffect(()=>{
    if(!playing)return
    const preview=anchor.end&&screen.current?.querySelector('video')
    let stamp=performance.now()
    let now=anchor.time
    const until=Math.min(total,anchor.end??total)
    let timer=requestAnimationFrame(tick)
    function tick(){
      const next=performance.now()
      // A cold seek near the end of a clip can take most of the preview window.
      if(preview&&(preview.error||!preview.isConnected))return setPlaying(false)
      if(!preview||(!preview.seeking&&preview.readyState>=2&&!preview.paused))
        now=Math.min(until,now+(next-stamp)/1000)
      stamp=next
      setPosition(now)
      if(now<until)timer=requestAnimationFrame(tick)
      else setPlaying(false)
    }
    return ()=>cancelAnimationFrame(timer)
  },[playing,total,anchor])

  function seek(t:number,end?:number){
    setFailed(undefined)
    setPosition(t)
    setAnchor({time:t,end})
  }
  function play(t:number,end?:number){
    seek(t>=total?0:t,end)
    setPlaying(true)
  }
  function toggle(){
    if(playing)setPlaying(false)
    else play(position,reviewing&&position<reviewing.end?reviewing.end:undefined)
  }
  return <div className="player" id="viewer">
    <div ref={screen} className={'display ratio'+project.ratio}>
      {unavailable?<span role="alert">视频不可用，请检查本机服务后重试</span>:
        video?<Clip key={video.id} src={clipUrl(video.id)} clock={sourceTime(shot,localTime)}
        fail={()=>{setPlaying(false);setFailed(video.id)}}
        loop={shot.seconds>5&&shot.cut?.tail==='loop'}
        playing={playing&&(localTime<5||shot.cut?.tail==='loop')}/>:<ShotFrame p={project} shot={shot}/>}
      <div className="subtitle">{shot.caption}</div>
    </div>
    <div className="playerbar">
      <button aria-label="播放或暂停" className="smallplay" onClick={toggle}>
        <Icon name={playing?'pause':'play'}/>
      </button>
      <span className="time">{time(position)}</span>
      <div className="seek-track">
        <input type="range" min={0} max={total} step=".01" value={position} aria-label="样片进度" onChange={e=>seek(Number(e.target.value))}/>
        {points.map(point=><i key={point.index} aria-hidden="true" style={{left:point.at/total*100+'%'}}/>)}
      </div>
      <span>{time(total)}</span>
      <button aria-label="重新播放" className="replay" onClick={()=>play(0)}><Icon name="redo"/></button>
    </div>
    {points.length>0&&<div className="loop-check">
      <div><b>循环接点</b><span role="status">{unavailable&&reviewing?'加载失败，点预览重试':
        !reviewing?'原片从头播放，留意画面回跳':
        position>=reviewing.end?'预览结束，已停在本镜内':
        position<reviewing.at?'接点前 · 原片末尾':'接点后 · 回到片头'}</span></div>
      {points.map(({index,at,end})=>{
        const active=!unavailable&&reviewing?.index===index&&position<end
        const action=active?(playing?'暂停':'继续'):'预览'
        return <div className="loop-actions" key={index}>
          <button className="loop-replay" data-active={active} aria-label={action+'第 '+num(index+1)+' 镜循环接点 '+time(at)}
            onClick={()=>active?toggle():play(at-1,end)}>
            <Icon name={active&&playing?'pause':'circleplay'}/>{loops==='all'&&num(index+1)+' 镜 · '}{action} {time(at)}
          </button>
          {onEditLoop&&<button className="loop-edit" aria-label={'调整第 '+num(index+1)+' 镜片尾'}
            onClick={()=>onEditLoop(index)}>调整片尾<Icon name="arrow"/></button>}
        </div>
      })}
    </div>}
  </div>
}

function Clip({src,clock,playing,loop,fail}:{src:string;clock:number;playing:boolean;loop:boolean;fail:()=>void}){
  const ref=useRef<HTMLVideoElement>(null)
  const [ready,setReady]=useState(false)
  useEffect(()=>{
    if(!ready||!ref.current)return
    const v=ref.current
    if(!playing)v.pause()
    if((!playing||!v.seeking)&&Math.abs(v.currentTime-clock)>(playing ? .18 : .012))v.currentTime=clock
    if(playing&&v.paused&&!v.ended)void v.play().catch(err=>{
      if(err.name!=='AbortError'&&v.isConnected)fail()
    })
  },[clock,playing,ready])
  return <video ref={ref} src={src} muted playsInline loop={loop} onLoadedMetadata={()=>setReady(true)}
    onError={fail}/>
}
