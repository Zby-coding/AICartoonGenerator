import {pending,startTasks} from './motion.ts'
import {LOCAL,Stage,clearShot,suggestLook,type Engine,type ImageJob,type Project,type Shot} from './project.ts'
import {cueFor,needsPortrait,visualFor,clearBoth} from './continuity.ts'

export function resetCharacter(p:Project){
  return {character:undefined,otherCharacter:undefined,locked:false,otherLocked:false,
    approveOnReady:false,shots:p.shots.map(clearBoth)}
}
export function switchMode(p:Project,engine:Engine):Project{
  const reset=resetCharacter(p)
  // A mode switch forks the project. Never share deletable media with its source.
  const shots=reset.shots.map(({cut,otherCut,...shot})=>shot)
  return {...p,engine,...reset,shots,look:p.look||(engine===LOCAL?suggestLook(p.idea):''),
    step:p.confirmed&&p.step>Stage.script?Stage.role:Stage.script}
}

export function active(job?:ImageJob){
  return !!job && ['waiting','submitting','queued','running','cancelling'].includes(job.status)
}

export function imageUrl(job?:ImageJob){
  const image=job?.status==='success'?job:job?.previous
  return image?'/api/images/'+image.id+'/image.png':undefined
}
export function jobLabel(job:ImageJob){
  if(job.offline)return '重连中'
  if(job.cancelRequested)return '取消中'
  if(job.status==='running'&&job.step)return '采样 '+job.step+'/'+job.total
  const labels={waiting:'等待参考图',submitting:'提交中',queued:'排队中',running:'生成中',cancelling:'取消中',
    cancelled:'已取消',failed:'失败',success:'已完成'}
  return labels[job.status]
}
export const retryable=(job?:ImageJob)=>job?.status==='failed'||job?.status==='cancelled'

function newJob(kind:ImageJob['kind'],previous?:ImageJob):ImageJob{
  const retryOf=retryable(previous)&&!previous?.rejected?previous?.id:undefined
  const lastGood=previous?.status==='success'?previous:previous?.previous
  return {id:crypto.randomUUID().replaceAll('-',''),kind,status:'submitting',retryOf,previous:lastGood}
}

export function restoreImage(p:Project,target:'character'|number):Project{
  const job=target==='character'?p.character:p.shots[target].job
  if(!job?.previous||!retryable(job))return p
  if(target==='character')return {...p,character:job.previous}
  const shots=p.shots.slice()
  shots[target]={...shots[target],job:job.previous,status:'已完成'}
  return {...p,shots}
}

export function startImages(p:Project,targets:'character'|number[],approveOnReady=false):Project{
  if(p.engine!==LOCAL)throw Error('请切换至本机 AI')
  if(p.shots.some(s=>pending(s.cut?.job)))throw Error('请先完成或停止动态任务')
  if(!p.role.trim())throw Error('请先填写角色名')
  if(targets==='character'){
    if(active(p.character)||p.shots.some(s=>active(s.job)))throw Error('请先等待当前任务完成')
    return {...p,character:newJob('character',p.character),locked:false,approveOnReady}
  }
  if(!p.locked||p.character?.status!=='success')throw Error('请先生成并确认角色图')
  if(targets.some(i=>!p.shots[i].prompt.trim()))throw Error('请补齐镜头的画面描述')
  const shots=p.shots.slice()
  for(const [i,s] of p.shots.entries()){
    if(!targets.includes(i)||active(s.job))continue
    const job=newJob('board',s.job)
    const ref=visualFor(p,shots,i)
    if(job.retryOf)job.visual=s.job?.visual
    else if(ref){
      job.visual=ref.id
      if(active(ref))job.status='waiting'
    }
    shots[i]={...clearShot(s),job}
  }
  return {...p,shots,step:Stage.queue}
}

export function requestFor(p:Project,job:ImageJob,shot?:Shot){
  const base={id:job.id,kind:job.kind,retryOf:job.retryOf,style:p.type?'anime':'film',
    character:[p.role,p.look].map(s=>s.trim()).filter(Boolean).join('，')}
  if(!shot)return {...base,prompt:base.character}
  const cue=cueFor(p,shot)
  return {...base,cue,reference:needsPortrait(cue)?p.character!.id:undefined,visual:job.visual,
    ratio:p.ratio,prompt:shot.scale+'，'+shot.move+'。'+shot.prompt}
}

// Only the current attempt can change its shot. A late response cannot replace a retry.
export function receive(p:Project,job:ImageJob):Project{
  const merge=(old:ImageJob):ImageJob=>{
    if(!active(old))return old
    const next={...job,visual:old.visual,previous:job.status==='success'?undefined:old.previous}
    return old.cancelRequested&&active(job)?{...next,cancelRequested:true}:next
  }
  if(p.character?.id===job.id){
    if(!active(p.character))return p
    const character=merge(p.character)
    if(character.status!=='success')return {...p,character}
    const approve=!!p.approveOnReady
    return {...p,character,approveOnReady:false,locked:approve,step:approve?Stage.board:p.step,
      shots:p.shots.map(s=>needsPortrait(cueFor(p,s))?clearShot(s):s)}
  }
  const index=p.shots.findIndex(s=>s.job?.id===job.id)
  if(index===-1)return p
  const shots=p.shots.slice()
  const next=merge(shots[index].job!)
  shots[index]={...shots[index],job:next,status:next.status==='success'?'已完成':'草稿'}
  if(!active(next)){
    for(const [i,s] of shots.entries()){
      if(s.job?.status!=='waiting'||s.job.visual!==next.id)continue
      const dependent:ImageJob=next.status==='success'?{...s.job,status:'submitting'}:
        {...s.job,status:'failed',rejected:true,error:'前一镜参考图未完成，请检查后重试'}
      shots[i]={...s,job:dependent}
    }
  }
  if(next.status==='success'){
    const cut=shots[index].cut
    if(cut&&(cut.job||cut.motionSource)){
      const stale=cut.motionSource&&cut.motionSource!==next.id
      shots[index]={...shots[index],cut:{...cut,job:undefined,
        ...(stale?{motion:undefined,motionSource:undefined}:{})}}
    }
    if(p.step===Stage.motion&&shots[index].cut?.motion===undefined){
      return startTasks({...p,shots},[index],'motion')
    }
  }
  return {...p,shots}
}

export function cancelImages(p:Project,id?:string):Project{
  function request(job?:ImageJob):ImageJob|undefined{
    if(job?.status==='waiting'&&(!id||id===job.id))return {...job,status:'cancelled',rejected:true}
    return job && active(job)&&(!id||id===job.id)?{...job,cancelRequested:true}:job
  }
  return {...p,character:request(p.character),shots:p.shots.map(s=>({...s,job:request(s.job)}))}
}
