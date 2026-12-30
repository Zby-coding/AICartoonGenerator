import {LOCAL,num,voiceFor,type Project,type Shot} from './project.ts'

export type Model='h3'|'wan'
type Render={model:Model;profile?:'draft';elapsed?:number}
export type Take=Render & {id:string;board:string;motion:string;version:number;seed?:number}
export type Task=Render & {
  id:string; board:string; kind:'video'|'motion';motion:string;seconds:number
  status:'submitting'|'queued'|'running'|'cancelling'|'success'|'failed'|'cancelled'
  phase?:string;step?:number;total?:number;error?:string;description?:string;seed?:number
  offline?:boolean;cancelRequested?:boolean
}
export interface Cut {
  job?:Task
  motion?:string
  motionSource?:string
  takes?:Take[]
  selected?:string
  nextVersion?:number
  offset?:number
  tail?:'hold'|'loop'
}
export function pending(job?:Task){
  return !!job&&['submitting','queued','running','cancelling'].includes(job.status)
}
export function hasCurrentTake(s:Shot){
  return s.job?.status==='success'&&!!s.cut?.takes?.some(t=>t.board===s.job?.id)
}
export function matchingTakes(p:Project,s:Shot){
  const motion=s.cut?.motion?.trim(), model=p.model??'h3'
  if(!motion||s.job?.status!=='success')return []
  const profile=model==='wan'?p.profile:undefined
  return s.cut?.takes?.filter(t=>t.board===s.job?.id&&t.motion?.trim()===motion&&
    t.model===model&&t.profile===profile)??[]
}
export function needsVideo(s:Shot){
  return s.job?.status==='success'&&!!s.cut?.motion?.trim()&&!pending(s.cut.job)&&!hasCurrentTake(s)
}
export function startTasks(p:Project,indices:number[],kind:Task['kind'],replace=false):Project{
  if(p.engine!==LOCAL)throw Error('请使用本机 AI 的分镜')
  const shots=p.shots.map((s,i)=>{
    if(!indices.includes(i))return s
    if(pending(s.cut?.job)||s.job?.status!=='success'){
      if(kind==='video')throw Error('第 '+(i+1)+' 镜尚未就绪，本次未提交')
      return s
    }
    const motion=s.cut?.motion?.trim()||''
    if(kind==='motion'&&motion&&!replace)return s
    if(kind==='video'&&!motion)throw Error('请先补齐第 '+(i+1)+' 镜的动作')
    const job:Task={id:crypto.randomUUID().replaceAll('-',''),board:s.job.id,
      kind,model:p.model??'h3',motion,seconds:s.seconds,status:'submitting',
      profile:kind==='video'&&p.model==='wan'?p.profile:undefined}
    return {...s,cut:{...s.cut,job}}
  })
  return {...p,shots}
}

export function finishTask(p:Project,reply:Partial<Task>&Pick<Task,'id'|'status'>):Project{
  const index=p.shots.findIndex(s=>s.cut?.job?.id===reply.id)
  const s=p.shots[index]
  const old=s?.cut?.job
  if(!old||!pending(old)||old.board!==s.job?.id)return p
  const job={...old,...reply,offline:!!reply.offline,seconds:old.seconds}
  const cut:Cut={...s.cut,job}
  if(job.status==='success'&&job.kind==='motion'){
    cut.motion=job.description
    cut.motionSource=job.board
    cut.job=undefined
  }
  if(job.status==='success'&&job.kind==='video'){
    const {id,board,motion,model,profile,elapsed,seed}=job
    const version=cut.nextVersion??1
    cut.takes=[...cut.takes??[],{id,board,motion,model,profile,elapsed,seed,version}]
    cut.nextVersion=version+1
    if(!cut.takes.slice(0,-1).some(t=>t.board===board))cut.selected=id
    cut.job=undefined
  }
  const shots=p.shots.slice()
  shots[index]={...s,cut}
  return {...p,shots}
}

export function adopted(s:Shot){
  return s.job?.status==='success'?s.cut?.takes?.find(t=>t.id===s.cut?.selected&&t.board===s.job?.id):undefined
}
export function choose(s:Shot,id?:string):Shot{
  if(id&&!s.cut?.takes?.some(t=>t.id===id&&t.board===s.job?.id))throw Error('版本与当前分镜不符')
  return {...s,cut:{...s.cut,selected:id}}
}
export function removeVersion(s:Shot,id:string):Shot{
  if(adopted(s)?.id===id)throw Error('请先选择其他版本或使用静帧')
  return {...s,cut:{...s.cut,takes:s.cut?.takes?.filter(t=>t.id!==id)}}
}
export function offset(s:Shot){
  return Math.max(0,Math.min(s.cut?.offset??0,5-s.seconds))
}
export function cutList(p:Project){
  return {ratio:p.ratio,shots:p.shots.map(s=>({
    board:s.job?.id,clip:adopted(s)?.id,offset:offset(s),tail:s.cut?.tail??'hold',
    seconds:s.seconds,caption:s.caption,...(voiceFor(p,s)?{voice:voiceFor(p,s)}:{})
  }))}
}
export const clipUrl=(id:string)=>'/api/videos/'+id+'/clip.mp4'
export function cancelTasks(p:Project,id?:string):Project{
  return {...p,shots:p.shots.map(s=>{
    const job=s.cut?.job
    if(!job||!pending(job)||(id&&job.id!==id))return s
    return {...s,cut:{...s.cut,job:{...job,cancelRequested:true}}}
  })}
}

export function sourceTime(shot:Shot,localSeconds:number){
  const t=offset(shot)+localSeconds
  return shot.cut?.tail==='loop'&&shot.seconds>5?t%5:Math.min(t,5-1/24)
}

export function shotName(index:number,title:string){
  const label='镜头 '+num(index+1)
  return !title.trim()||/^镜头\s*\d+$/.test(title.trim())?label:label+' · '+title.trim()
}

export function loopPoints(p:Project){
  const points:{index:number;at:number;end:number}[]=[]
  let start=0
  p.shots.forEach((shot,index)=>{
    if(shot.seconds>5&&shot.cut?.tail==='loop'&&adopted(shot)){
      // Stop on this shot's last frame when the next shot starts one second after the seam.
      points.push({index,at:start+5,end:start+Math.min(6,shot.seconds-1/24)})
    }
    start+=shot.seconds
  })
  return points
}
