import {useEffect,useState} from 'react'
import {atTime,duration,time,type Project} from './project'
import {ShotFrame,Icon} from './ui'

export function Player({project,start=0,autoplay=false,pause=false}: {project:Project; start?:number; autoplay?:boolean;pause?:boolean}){
  const [position,setPosition]=useState(()=>duration(project,start))
  const [playing,setPlaying]=useState(autoplay)
  const [anchor,setAnchor]=useState({time:position})
  const total=duration(project)
  const shot=atTime(project,position)
  useEffect(()=>{if(pause)setPlaying(false)},[pause])

  useEffect(()=>{
    if(!playing)return
    const stamp=performance.now()-anchor.time*1000
    let timer=requestAnimationFrame(tick)
    function tick(){
      const now=Math.min(total,(performance.now()-stamp)/1000)
      setPosition(now)
      if(now<total)timer=requestAnimationFrame(tick)
      else setPlaying(false)
    }
    return ()=>cancelAnimationFrame(timer)
  },[playing,total,anchor])

  function seek(t:number){
    setPosition(t)
    setAnchor({time:t})
  }
  function play(t:number){
    seek(t>=total?0:t)
    setPlaying(true)
  }
  return <div className="player" id="viewer">
    <div className={'display ratio'+project.ratio}>
      <ShotFrame p={project} shot={shot}/>
      <div className="subtitle">{shot.caption}</div>
    </div>
    <div className="playerbar">
      <button aria-label="播放或暂停" className="smallplay" onClick={()=>playing?setPlaying(false):play(position)}>
        <Icon name={playing?'pause':'play'}/>
      </button>
      <span className="time">{time(position)}</span>
      <input type="range" min={0} max={total} step=".01" value={position} aria-label="样片进度" onChange={e=>seek(Number(e.target.value))}/>
      <span>{time(total)}</span>
      <button aria-label="重新播放" className="replay" onClick={()=>play(0)}><Icon name="redo"/></button>
    </div>
  </div>
}
