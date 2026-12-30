import {useEffect,useRef,useState} from 'react'
import {download} from './ExportPanel'
import {type Library} from './project'
import {running} from './queue'

export function LibraryBackup({db,blocked,check,append}:{
  db:Library;blocked:boolean;check:()=>Library;append:(copy:Library)=>void
}){
  const file=useRef<HTMLInputElement>(null)
  const working=useRef(false)
  const [message,setMessage]=useState('')
  const [busy,setBusy]=useState(false)
  const active=db.list.some(running)
  const controller=useRef<AbortController>()
  useEffect(()=>()=>controller.current?.abort(),[])
  async function transfer(source?:File){
    if(working.current||active)return
    working.current=true
    const request=controller.current=new AbortController()
    setBusy(true)
    setMessage(source?'正在校验并恢复副本…':'正在核对项目和素材…')
    try{
      const current=check()
      const response=await fetch('/api/library/'+(source?'restore':'backup'),{
        method:'POST',signal:request.signal,headers:{'Content-Type':source?'application/zip':'application/json'},
        body:source??JSON.stringify(current)})
      if(!response.ok)throw Error((await response.json()).error)
      if(source){
        const copy:Library=await response.json()
        if(!request.signal.aborted)append(copy)
      }else{
        download(await response.blob(),'漫AI-项目库-'+new Date().toISOString().replace(/[:.]/g,'-')+'.zip')
        setMessage('已开始下载，请将 ZIP 保存在另一块硬盘上。')
      }
    }catch(error){if(!request.signal.aborted)setMessage((error as Error).message)}
    finally{working.current=false;setBusy(false)}
  }
  return <section className="library-backup" aria-label="项目库备份与恢复">
    <div className="flex">
      <button className="outline" disabled={blocked||!db.list.length||busy||active} onClick={()=>void transfer()}>备份项目库</button>
      <button className="outline" disabled={blocked||busy||active} onClick={()=>file.current?.click()}>恢复备份</button>
      <input hidden ref={file} type="file" accept=".zip" onChange={e=>{
        const source=e.target.files?.[0]
        e.target.value=''
        if(source)void transfer(source)
      }}/>
    </div>
    <small role="status">{blocked?'浏览器旧记录无法读取，请保留原数据后再处理。':active?'请等待队列结束后重新打开「我的项目」。':message||
      '备份含剧本、剪辑、全部素材版本和已用参考音频。仅恢复可信的 ZIP，项目将作为副本追加，原项目保留。'}</small>
  </section>
}
