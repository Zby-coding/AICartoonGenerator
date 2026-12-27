import {useEffect,type Dispatch,type SetStateAction} from 'react'
import {finishTask,pending,type Task} from './motion'
import {active,receive,requestFor} from './images'
import {LOCAL,type ImageJob,type Library,type Project,type Shot} from './project'

export const hasLocalService=!!document.querySelector('meta[name="manai-local"]')
type UpdateLibrary=Dispatch<SetStateAction<Library>>
interface WatchProps {
  project:Project; index:number; job:ImageJob|Task; shot?:Shot; setDb:UpdateLibrary
}

// Mount above the page router so switching projects never detaches another project's jobs.
export function LocalTasks({db,setDb}:{db:Library;setDb:UpdateLibrary}){
  if(!hasLocalService)return null
  return db.list.map((project,index)=>{
    if(project.engine!==LOCAL)return null
    function watch(shot?:Shot){
      const job=shot?shot.job:project.character
      return job&&active(job)&&job.status!=='waiting'?<Watch key={job.id} {...{project,index,job,shot,setDb}}/>:null
    }
    return [watch(),...project.shots.map(watch),...project.shots.map(({cut})=>
      cut?.job&&pending(cut.job)?<Watch key={cut.job.id} job={cut.job} {...{project,index,setDb}}/>:null)]
  })
}

function taskPayload(project:Project,job:ImageJob|Task,shot?:Shot){
  if(!('board' in job))return requestFor(project,job,shot)
  const {id,kind,board,motion,model,profile,seconds}=job
  return kind==='motion'?{id,kind,board,seconds}:{id,kind,board,motion,model,profile}
}

function Watch({index,project,job,shot,setDb}:WatchProps){
  useEffect(()=>{
    let current=job
    let timer:number
    let stopped=false
    let request:AbortController
    function publish(next:ImageJob|Task){
      if(stopped||JSON.stringify(current)===JSON.stringify(next))return
      current=next
      setDb(old=>({...old,list:old.list.map((p,i)=>{
        if(i!==index)return p
        return 'board' in next?finishTask(p,next):receive(p,next)
      })}))
    }
    async function tick(){
      request=new AbortController()
      const timeout=setTimeout(()=>request.abort(),12000)
      try{
        const submit=current.status==='submitting'
        const cancel=job.cancelRequested&&!submit&&current.status!=='cancelling'
        const route='board' in job?'/api/videos':'/api/images'
        const url=route+(submit?'':'/'+job.id+(cancel?'/cancel':''))
        const body=submit?taskPayload(project,job,shot):cancel?{}:undefined
        const response=await fetch(url,{signal:request.signal,cache:'no-store',
          method:body?'POST':'GET',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
        const data=await response.json()
        if(!response.ok){
          if(response.status>=500)throw Error('本机服务暂不可用')
          const error=data.error||'任务请求失败'
          if('board' in job)publish({...job,status:'failed',error,offline:false})
          else publish({id:job.id,kind:job.kind,status:'failed',rejected:true,error})
          return
        }
        if(data.id!==job.id||data.kind!==job.kind)throw Error('任务响应不匹配')
        publish('board' in job?{...job,...data,seconds:job.seconds,elapsed:data.seconds,offline:false}:data)
      }catch{
        if(!stopped)publish({...current,offline:true})
      }finally{clearTimeout(timeout)}
      if(!stopped&&('board' in current?pending(current):active(current))){
        const delay=current.offline?2000:job.cancelRequested&&current.status!=='cancelling'?0:
          'board' in job?1200:current.status==='queued'?950:350
        timer=window.setTimeout(tick,delay)
      }
    }
    void tick()
    return ()=>{stopped=true;request.abort();clearTimeout(timer)}
  },[index,job.id,job.cancelRequested,setDb])
  return null
}
