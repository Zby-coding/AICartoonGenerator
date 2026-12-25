import {useEffect,type Dispatch,type SetStateAction} from 'react'
import {active,receive,requestFor} from './images'
import {LOCAL,type ImageJob,type Library,type Project,type Shot} from './project'

export const hasLocalService=!!document.querySelector('meta[name="manai-local"]')
type UpdateLibrary=Dispatch<SetStateAction<Library>>
interface WatchProps {
  project:Project; index:number; job:ImageJob; shot?:Shot; setDb:UpdateLibrary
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
    return [watch(),...project.shots.map(watch)]
  })
}

function Watch({index,project,job,shot,setDb}:WatchProps){
  useEffect(()=>{
    let current=job
    let timer:number
    let stopped=false
    let request:AbortController
    function publish(next:ImageJob){
      if(stopped||JSON.stringify(current)===JSON.stringify(next))return
      current=next
      setDb(old=>({...old,list:old.list.map((p,i)=>i===index?receive(p,next):p)}))
    }
    async function tick(){
      request=new AbortController()
      const timeout=setTimeout(()=>request.abort(),12000)
      try{
        const submit=current.status==='submitting'
        const cancel=job.cancelRequested&&!submit&&current.status!=='cancelling'
        const url='/api/images'+(submit?'':'/'+job.id+(cancel?'/cancel':''))
        const body=submit?requestFor(project,job,shot):cancel?{}:undefined
        const response=await fetch(url,{signal:request.signal,cache:'no-store',
          method:body?'POST':'GET',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
        const data=await response.json()
        if(!response.ok){
          if(response.status>=500)throw Error('本机服务暂不可用')
          publish({id:job.id,kind:job.kind,status:'failed',rejected:true,error:data.error||'任务请求失败'})
          return
        }
        if(data.id!==job.id||data.kind!==job.kind)throw Error('任务响应不匹配')
        publish(data)
      }catch{
        if(!stopped)publish({...current,offline:true})
      }finally{clearTimeout(timeout)}
      if(!stopped&&active(current)){
        const delay=current.offline?2000:job.cancelRequested&&current.status!=='cancelling'?0:
          current.status==='queued'?950:350
        timer=window.setTimeout(tick,delay)
      }
    }
    void tick()
    return ()=>{stopped=true;request.abort();clearTimeout(timer)}
  },[index,job.id,job.cancelRequested,setDb])
  return null
}
