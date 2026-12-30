import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {Home,type Demo} from './Home'
import {Plans} from './Plans'
import {Studio,type Overlay} from './Studio'
import {finishDue,nextChange,running,schedule} from './queue'
import {cancelImages,imageUrl,startImages,switchMode} from './images'
import {hasLocalService,LocalTasks} from './LocalTasks'
import {LOCAL,DEMO_LOCAL,storage,type Engine} from './project'
import {adopted,cancelTasks} from './motion'
import {Player} from './Player'
import {LibraryBackup} from './LibraryBackup'
import {BrandDefs,Frame,Icon,Logo} from './ui'
import {defaults,example,films,makeProject,pristineExample,steps,Stage,type Step,type Library,type Project} from './project'
import './studio.css'

const tabs=[['home','首页'],['tools','创作工具'],['examples','样片展示'],['workflow','创作流程'],['plans','年度授权']]
const title={home:'短剧与漫剧创作平台',plans:'年度授权',studio:'创作工作台'}
const currentRoute=()=>location.hash.slice(1)||'home'

function openLibrary(){
  let raw:string|null=null
  try{
    raw=localStorage.getItem(storage)
    const data:Library=JSON.parse(raw??'null')
    if(Array.isArray(data?.list) && Number.isInteger(data.current) &&
      data.current>=-1 && data.current<data.list.length &&
      (data.current===-1 ? !data.list.length :
        data.list.every((p:Project)=>Array.isArray(p?.shots) && typeof p.title==='string')))
      return {db:data,raw,blocked:false}
  }catch{ /* Storage may be disabled by the browser. */ }
  return {db:currentRoute()==='studio'?{list:[makeProject()],current:0}:{list:[],current:-1},
    raw:null,blocked:raw!==null}
}

function Modal({overlay,close,project}:{overlay:Overlay;close:()=>void;project?:Project}){
  const dialog=useRef<HTMLDialogElement>(null)
  useEffect(()=>{
    const el=dialog.current!
    el.showModal()
    return ()=>el.close()
  },[])
  return <dialog ref={dialog} id="dialog" className={overlay.wide?'wide':''} aria-labelledby="dialog-title"
    onCancel={close} onClick={e=>{
      if(e.target!==e.currentTarget)return
      const box=e.currentTarget.getBoundingClientRect()
      if(e.clientX<box.left||e.clientX>box.right||e.clientY<box.top||e.clientY>box.bottom)close()
    }}>
    <div className="line"><h3 id="dialog-title">{overlay.title}</h3>
      <button className="x" aria-label="关闭" onClick={close}><Icon name="x"/></button>
    </div>
    {typeof overlay.body==='function'?(project&&overlay.body(project)):overlay.body}
  </dialog>
}

function App(){
  const [route,setRoute]=useState(currentRoute)
  const page=route==='studio'||route==='plans'?route:'home'
  const [initial]=useState(openLibrary)
  const [db,setDb]=useState(()=>finishDue(initial.db,Date.now()))
  const p=db.list[db.current]
  const [saved,setSaved]=useState(true)
  const lastSaved=useRef(initial.raw)
  const blocked=useRef(initial.blocked)
  const latest=useRef(db)
  latest.current=db
  const [options,setOptions]=useState(defaults)
  const [demo,setDemo]=useState<Demo>({type:0,shot:2,guide:2})
  const [idea,setIdea]=useState('')
  const [menu,setMenu]=useState(false)
  const [overlay,show]=useState<Overlay>()
  const [message,notify]=useState('')
  const file=useRef<HTMLInputElement>(null)
  const close=()=>show(undefined)

  useEffect(()=>{
    if(!message)return
    const id=setTimeout(()=>notify(''),3000)
    return ()=>clearTimeout(id)
  },[message])
  useEffect(()=>{
    if(!db.list.length)return
    if(blocked.current){setSaved(false);return}
    try{
      if(localStorage.getItem(storage)!==lastSaved.current){
        setSaved(false)
        return
      }
      const data=JSON.stringify(db)
      localStorage.setItem(storage,data)
      lastSaved.current=data
      setSaved(true)
    }
    catch{setSaved(false)}
  },[db])

  useEffect(()=>{
    const now=Date.now()
    const next=nextChange(db,now)
    if(!Number.isFinite(next))return
    const id=setTimeout(()=>setDb(old=>finishDue(old,Date.now())),Math.max(0,next-now))
    return ()=>clearTimeout(id)
  },[db])

  useEffect(()=>{
    function onHash(){
      close()
      setMenu(false)
      setRoute(currentRoute())
    }
    window.addEventListener('hashchange',onHash)
    return ()=>window.removeEventListener('hashchange',onHash)
  },[])

  useLayoutEffect(()=>{
    document.body.className='page-'+page
    document.title='漫AI · '+title[page]
    if(page==='studio'&&!p)setDb({list:[makeProject()],current:0})
    if(['tools','examples','workflow'].includes(route)) document.getElementById(route)?.scrollIntoView()
    else window.scrollTo(0,0)
  },[route,page])

  function go(next:string){
    setMenu(false)
    close()
    if(next!==currentRoute())history.pushState(null,'','#'+next)
    if(next===route){
      if(next===page)window.scrollTo(0,0)
      else document.getElementById(next)?.scrollIntoView()
    }
    setRoute(next)
  }

  function focus(){
    go('home')
    requestAnimationFrame(()=>{
      document.getElementById('compose')?.scrollIntoView({block:'center'})
      document.getElementById('idea')?.focus({preventScroll:true})
    })
  }

  function edit(change:(item:Project)=>Project){
    setDb(old=>({...old,list:old.list.map((item,i)=>i===old.current?change(item):item)}))
  }
  function update(changes:Partial<Project>){
    edit(item=>({...item,...changes}))
  }
  function removeShot(){
    edit(item=>({...item,shots:item.shots.filter((_,i)=>i!==item.index),index:Math.max(0,item.index-1)}))
  }
  function run(indices:number[]){
    if(p.engine===LOCAL)generate(indices)
    else setDb(old=>schedule(old,indices,Date.now()))
  }
  function generate(targets:'character'|number[],approve=false){
    try{update(startImages(p,targets,approve))}
    catch(error){notify((error as Error).message)}
  }
  function cancel(id?:string){
    edit(item=>cancelTasks(cancelImages(item,id),id))
  }
  function changeMode(engine:Engine){
    if(running(p))return notify('请先停止队列或等待生成完成')
    openProject(switchMode(p,engine))
  }
  function modes(){
    show({title:'生成模式',body:<>
      <p className="copy">{hasLocalService?'本机 AI 使用本机模型生成角色图、分镜图和动态视频。切换时复制剧本与分镜，原项目保留在「我的项目」。':
        '此入口用于演示。要生成真实图片，请先启动本机 AI 服务，再打开本机工作台。'}</p>
      <div className="line actions">
        <button className="outline" onClick={p.engine===LOCAL?()=>changeMode(DEMO_LOCAL):close}>演示模式</button>
        {hasLocalService?<button className="primary" onClick={p.engine===LOCAL?close:()=>changeMode(LOCAL)}>本机 AI</button>:
          <a className="link" href="http://127.0.0.1:4175/#studio" target="_blank" rel="noreferrer">打开本机工作台</a>}
      </div>
    </>})
  }
  function openProject(project:Project){
    setDb(old=>({list:[...old.list,project],current:old.list.length}))
    go('studio')
    window.scrollTo(0,0)
  }
  function selectProject(index:number,step?:Step){
    setDb(old=>({current:index,list:step===undefined?old.list:old.list.map((item,i)=>i===index?{...item,step}:item)}))
    go('studio')
    window.scrollTo(0,0)
  }
  function openExample(step:Step,settings=options){
    const index=db.list.findIndex(item=>pristineExample(item,settings))
    if(index<0)openProject(makeProject(example,settings,step))
    else selectProject(index,step)
  }
  function start(){
    if(!idea.trim()||idea.trim()===example)openExample(Stage.script)
    else openProject(makeProject(idea,options))
  }
  function checkLibrary(){
    if(blocked.current)throw Error('浏览器里有旧记录无法读取。请先保留原浏览器数据，再恢复备份')
    if(latest.current!==db||localStorage.getItem(storage)!==lastSaved.current){
      throw Error('项目库已变更或无法读取，请先备份当前编辑，再刷新重试')
    }
    return latest.current
  }
  function appendLibrary(copy:Library){
    const current=checkLibrary()
    const merged={list:[...current.list,...copy.list],current:current.list.length+copy.current}
    const data=JSON.stringify(merged)
    try{localStorage.setItem(storage,data)}
    catch{throw Error('浏览器没有足够的可用存储，原项目已保留。请在空项目库恢复。')}
    lastSaved.current=data
    setDb(merged)
    go('studio')
    notify('已追加 '+copy.list.length+' 个项目副本，原项目保留')
  }
  function projects(){
    setMenu(false)
    show({title:'我的项目',body:<>
      {hasLocalService?<LibraryBackup db={db} blocked={blocked.current} check={checkLibrary} append={appendLibrary}/>:
        <p className="copy">项目保存在当前浏览器中。项目库备份与恢复需从本机 AI 工作台打开。</p>}
      <div className="projects">{db.list.length?db.list.map((item,index)=>
        <button key={index} onClick={()=>selectProject(index)}>
          <Frame index={2} type={item.type} local={item.engine===LOCAL} src={imageUrl(item.character)}/><span><b>{item.title}</b>
            <small>{item.engine===LOCAL?'本机 AI · ':''}{films[item.type]} · {item.shots.length} 个分镜 · {steps[item.step]}</small></span>
          <Icon name="right"/>
        </button>
      ).reverse():<p className="muted">还没有项目，试一试《云上来信》示例。</p>}</div>
      <div className="line actions">
        <button className="outline" onClick={()=>openExample(Stage.board)}>打开示例</button>
        <button className="primary" onClick={focus}><Icon name="plus"/>新建项目</button>
      </div>
    </>})
  }
  function watch(project:Project,index=0){
    show({title:project.title+' · '+films[project.type]+'分镜预演',wide:true,body:<>
      <Player project={project} start={index} autoplay/>
      <p className="hint">{project.shots.some(adopted)?'已采用片段与静帧':project.engine===LOCAL?'本机分镜':'示例静帧'}按分镜时长播放，含字幕；配音在「配音设置」中试听，导出 MP4 时合成。</p>
    </>})
  }

  async function importScript(source:File){
    if(!/\.(txt|md)$/i.test(source.name)||source.size>1000000)return notify('请导入 1 MB 以内的 TXT 或 MD 文本')
    try{
      const text=(await source.text()).trim()
      if(!text||text.length>20000)return notify('演示支持 1 至 20,000 字，请分段导入')
      if(page==='studio') update({idea:text,confirmed:false})
      else {setIdea(text);focus()}
      notify('已导入剧本')
    }catch{notify('文件读取失败，请改用粘贴文本')}
  }
  const upload=()=>file.current?.click()
  const home=()=>go('home')
  const showPlans=()=>go('plans')
  const links=tabs.map(([id,label])=><button key={id} onClick={()=>go(id)} aria-current={id===page?'page':undefined}
    className={id===page?'sel':''}>{label}</button>)
  const navIcons={home:'film',tools:'wand',examples:'image',workflow:'layers',plans:'crown'} as const
  const sideLinks=tabs.map(([id,label])=><button key={id} onClick={()=>go(id)} aria-current={id===page?'page':undefined}
    className={id===page?'sel':''}>
    <Icon name={navIcons[id as keyof typeof navIcons]}/><span>{label}</span></button>)
  const logo=<Logo home={home}/>
  const projectButton=<button onClick={projects}><Icon name="folder"/>我的项目</button>
  return <>
    <LocalTasks db={db} setDb={setDb}/>
    <BrandDefs/>
    {page==='studio'&&p?<Studio key={db.current} modalOpen={!!overlay} library={db.list}
      home={home}
      topbar={<header id="top" className="commandbar">
        <div className="crumbs">{projectButton}<Icon name="right"/><b>{p.title}</b>
          <button className="tag" title="切换生成模式" onClick={modes}>{p.engine===LOCAL?'本机 AI':'演示模式'}</button></div>
        <div className="end">
          <span className="muted saved"><Icon name="check"/><span>{saved?'已保存到本机':'仅本次有效'}</span></span>
          <button onClick={showPlans}><Icon name="crown"/>年度授权</button>
          <button className="outline" onClick={home}>返回首页</button>
        </div>
      </header>}
      {...{p,edit,update,run,generate,cancel,changeMode,notify,projects,upload,watch,show,close,removeShot}}/>:
      <div className="site-shell">
        <aside className="site-sidebar" aria-label="应用导航">
          <div className="sidebar-brand">{logo}</div>
          <div className="sidebar-label">工作空间</div>
          <nav className="side-nav">{sideLinks}</nav>
          <div className="sidebar-label sidebar-projects-label">项目</div>
          <div className="sidebar-projects">
            {db.list.length?db.list.map((item,index)=>({item,index})).slice(-4).reverse().map(({item,index})=>
              <button key={index} title={item.title} onClick={()=>selectProject(index)}>
                <span className={`project-status${item.engine===LOCAL?' is-local':''}`}/>
                <span>{item.title}</span>
              </button>
            ):<span className="sidebar-empty">暂无项目</span>}
          </div>
          <div className="sidebar-foot">
            <button onClick={projects}><Icon name="folder"/><span>我的项目</span></button>
            <button className="primary" onClick={()=>go('studio')}>进入工作台<Icon name="ne"/></button>
          </div>
        </aside>
        <div className="site-main">
          <header id="top" className="mobile-top">
            <div className="nav wrap">
              {logo}<nav className={menu?'opened':''}>{links}<span className="navProjects">{projectButton}</span></nav>
              <div className="end">{projectButton}<button className="dark" onClick={()=>go('studio')}>进入工作台<Icon name="ne"/></button>
                <button className="menu" aria-label="展开导航" aria-expanded={menu} onClick={()=>setMenu(!menu)}><Icon name="menu"/></button>
              </div>
            </div>
          </header>
          {page==='home'&&<Home {...{demo,setDemo,options,setOptions,idea,setIdea,library:db.list,resume:selectProject,manageProjects:projects,showPlans,watch,openExample,start,focus,upload,notify}}/>}
          {page==='plans'&&<Plans choose={engine=>{
            const settings={...options,engine}
            setOptions(settings)
            openExample(Stage.board,settings)
          }}/>}
          <footer id="bottom"><div className="wrap">
            <div>{logo}<p className="muted">短剧与漫剧创作平台</p></div>
            <div className="footlinks">{links.slice(1)}</div>
            <button onClick={home}>回到首页<Icon name="up"/></button>
          </div></footer>
        </div>
      </div>}
    <input type="file" hidden ref={file} accept=".txt,.md,text/plain" onChange={e=>{
      const source=e.target.files?.[0]
      e.target.value=''
      if(source)void importScript(source)
    }}/>
    {overlay&&<Modal overlay={overlay} close={close} project={p}/>}
    <div id="toast" role="status" aria-live="polite" className={message?'vis':''}>{message}</div>
  </>
}

createRoot(document.getElementById('root')!).render(<App/>)
