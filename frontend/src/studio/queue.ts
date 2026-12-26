import {clearShot,LOCAL,Stage,type Project,type Shot,type Library} from './project.ts'
import {pending} from './motion.ts'
import {active,jobLabel} from './images.ts'

export const running=(project:Project)=>active(project.character)||project.shots.some(s=>s.until!==undefined||active(s.job)||pending(s.cut?.job))
export const done=(project:Project)=>project.shots.length>0 && project.shots.every(s=>s.status==='已完成')
const waiting=(s:Shot,now:number)=>s.from!==undefined && now<s.from
export const stateOf=(s:Shot)=>s.job?jobLabel(s.job):s.until ? (waiting(s,Date.now())?'排队中':'生成中') : s.status

export function nextChange(db:Library,now:number){
  let next=Infinity
  for(const item of db.list)for(const s of item.shots){
    if(s.until)next=Math.min(next,waiting(s,now)?s.from!:s.until)
  }
  return next
}

export function stopQueue(project:Project):Project {
  return {...project,shots:project.shots.map(s=>s.until?clearShot(s):s)}
}

export function finishDue(db:Library,now:number):Library{
  const list=db.list.map(p=>{
    if(!p.shots.some(s=>s.until && s.until<=now))return p
    return {...p,shots:p.shots.map((s):Shot=>s.until && s.until<=now
      ? {...clearShot(s),status:'已完成'} : s)}
  })
  return {...db,list}
}

// Deadlines persist across reloads. All projects on one engine share its slots.
export function schedule(db:Library,indices:number[],now:number):Library{
  const {list,current}=finishDue(db,now)
  const p=list[current]
  if(p.engine===LOCAL)throw Error('本机 AI 任务不能使用模拟队列')
  const slots:number[]=Array(p.engine?2:1).fill(now)
  const pending=list.filter(item=>item.engine===p.engine)
    .flatMap(item=>item.shots.flatMap(s=>s.until?[s.until]:[]))
  const next=()=>slots.indexOf(Math.min(...slots))
  for(const deadline of pending.sort((a,b)=>a-b))slots[next()]=deadline
  const shots=p.shots.slice()
  for(const i of indices){
    if(shots[i].until)continue
    const slot=next(),from=slots[slot],until=from+1800
    slots[slot]=until
    shots[i]={...shots[i],status:'草稿',from,until}
  }
  list[current]={...p,step:Stage.queue,shots}
  return {list,current}
}
