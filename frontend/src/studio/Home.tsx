import {films,seed,example,makeProject,num,Stage,defaults,steps,LOCAL,type Step,type Options,type Project} from './project'
import {imageUrl} from './images'
import {Frame,Icon,OptionsBar,StyleTabs,type SymbolName} from './ui'

const entries=[
  {name:'真人短剧',copy:'把剧本拍成真人故事',icon:'film',tone:'violet',action:{type:0}},
  {name:'动漫漫剧',copy:'用动漫讲述完整故事',icon:'spark',tone:'blue',action:{type:1}},
  {name:'角色设定',copy:'统一人物造型与参考',icon:'person',tone:'rose',action:{step:Stage.role}},
  {name:'分镜设计',copy:'逐镜调整画面与台词',icon:'grid',tone:'mint',action:{step:Stage.board}},
  {name:'批量生成',copy:'多镜排队，集中预览',icon:'layers',tone:'amber',action:{step:Stage.queue}}
] as const satisfies ReadonlyArray<{name:string;copy:string;icon:SymbolName;tone:string;action:{type:number}|{step:Step}}>

const guideItems=[
 ['script','剧本拆解','从一句灵感或一份剧本开始。','清晨，一只纸鹤飞进云中驿站。','查看剧本',1,Stage.script],
 ['person','角色设定','确认服饰、发型和人物特征。','云笙　·　银色花簪，淡紫轻纱。','设定角色',4,Stage.role],
 ['grid','分镜编辑','调整每个镜头的景别、运镜和台词。','云笙在窗前侧过脸，注视着悬停的纸鹤。','编辑分镜',2,Stage.board],
 ['layers','批量生成','切换本地或云端，统一管理进度。','6 个分镜，共 24 秒，可逐镜预览。','查看队列',5,Stage.queue]
] as const

export interface Demo {type:number;shot:number;guide:number}
interface Props {
  demo:Demo
  setDemo:(value:Demo)=>void
  options:Options
  setOptions:(o:Options)=>void
  idea:string
  setIdea:(text:string)=>void
  library:Project[]
  resume:(index:number)=>void
  manageProjects:()=>void
  showPlans:()=>void
  watch:(project:Project,index:number)=>void
  openExample:(step:Step,options:Options)=>void
  start:()=>void
  focus:()=>void
  upload:()=>void
  notify:(text:string)=>void
}

export function Home({demo,setDemo,options,setOptions,idea,setIdea,library,resume,manageProjects,showPlans,watch,openExample,start,focus,upload,notify}:Props){
  const {type,shot,guide}=demo
  const [,title,,description,cta,frame,target]=guideItems[guide]
  const preview=(start:number)=>watch(makeProject(undefined,{...defaults,type}),start)
  const recent=library.map((project,index)=>({project,index})).slice(-3).reverse()
  const engine=options.engine===LOCAL?'本机 AI 已就绪':options.engine===0?'本地演示':'云端演示'
  const engineTone=options.engine===LOCAL?'local':options.engine===0?'local-demo':'cloud'
  function shortcut(action:typeof entries[number]['action']) {
    if('step' in action)return openExample(action.step,options)
    setOptions({...options,type:action.type})
    focus()
    notify('已选择'+films[action.type]+'，可输入剧本或试试示例')
  }
  return <main id="home">
    <section className="opening">
      <div className="wrap home-workspace">
        <div className="agent-heading">
          <span className="agent-emblem" aria-hidden="true"><Icon name="spark"/></span>
          <h1>和<span>漫AI</span>一起</h1>
          <div className="agent-modes" role="group" aria-label="快捷切换真人短剧或动漫漫剧">
            {films.map((film,index)=><button key={film} aria-pressed={options.type===index}
              className={options.type===index?'on':''} onClick={()=>setOptions({...options,type:index})}>{film}</button>)}
          </div>
          <span className="agent-tagline">把灵感变成可交付的故事</span>
        </div>
        <div id="compose" className="agent-compose">
          <div className="composer-head">
            <label htmlFor="idea"><span className={`compose-status ${engineTone}`}/><Icon name="script"/>创作 Agent
              <small>{engine}</small></label>
            <button className="samplefill" onClick={()=>{setIdea(example);document.getElementById('idea')?.focus()}}>
              <Icon name="wand"/>试试《云上来信》
            </button>
          </div>
          <div className="thought">
            <textarea id="idea" aria-label="故事或剧本" maxLength={20000} value={idea} onChange={e=>setIdea(e.target.value)}
              placeholder="想做什么？写下一句话、一场戏，或粘贴完整剧本，漫AI会把它拆成可生成的分镜…"/>
          </div>
          <div className="bar">
            <button className="attach pick-like" title="导入 TXT / Markdown 剧本" aria-label="导入剧本" onClick={upload}><Icon name="plus"/></button>
            <div id="selectors"><OptionsBar options={options} change={(key,value)=>setOptions({...options,[key]:value})}/></div>
            <span className="composer-note">草稿自动保存</span>
            <button className="primary start" onClick={start}><Icon name="spark"/>开始创作</button>
          </div>
        </div>
        <div className="compose-footline">
          <span><Icon name="lock"/>内容仅保存在当前浏览器</span>
          <span>支持 TXT / Markdown · 1 至 20,000 字 · 自动拆分镜头</span>
        </div>
      </div>
      <div className="wrap home-section tools-section" id="tools">
        <div className="section-title">
          <div><span className="eyebrow">创作捷径</span><h2>选择你的工作方式</h2></div>
          <p>从成熟模板进入，或直接编辑已有项目。</p>
        </div>
        <div className="tool-dock">
          {entries.map(entry=>
            <button className={`tool-tile tone-${entry.tone}`} key={entry.name} onClick={()=>shortcut(entry.action)}>
              <span className="tool-icon"><Icon name={entry.icon}/></span>
              <span className="tool-copy"><strong>{entry.name}</strong><small>{entry.copy}</small></span>
              <Icon name="ne"/>
            </button>)}
        </div>
      </div>
    </section>
    {recent.length>0&&<section className="home-section recent-section">
      <div className="wrap">
        <div className="section-title">
          <div><span className="eyebrow">我的项目</span><h2>继续创作</h2></div>
          <button className="section-link" onClick={manageProjects}>全部项目<Icon name="arrow"/></button>
        </div>
        <div className="recent-projects">
          {recent.map(({project,index})=>{
            const active=project.shots[project.index]??project.shots[0]
            return <button className="recent-card" key={index} onClick={()=>resume(index)}>
              <span className="recent-art">
                <Frame index={active?.img??0} type={project.type} local={project.engine===LOCAL} src={imageUrl(active?.job)}/>
                <span className="recent-mode">{project.engine===LOCAL?'本机 AI':films[project.type]}</span>
              </span>
              <span className="recent-copy"><strong>{project.title}</strong>
                <small>{steps[project.step]} · {project.shots.length} 个分镜</small></span>
              <span className="recent-action"><Icon name="right"/></span>
            </button>
          })}
        </div>
      </div>
    </section>}
    <section className="showcase" id="examples">
      <div className="wrap">
        <div className="section-title">
          <div><span className="eyebrow">灵感样板</span><h2>一个故事，两种画风</h2>
            <p className="sub">切换真人与动漫，看看《云上来信》的同一组分镜。</p></div>
          <StyleTabs id="compare" type={type} change={value=>setDemo({...demo,type:value})}/>
        </div>
        <div id="showfilm">
          <div className="film-shelf">
            {seed.map(([name],index)=>
              <button key={name} className={index===shot?'film-card active':'film-card'} aria-pressed={index===shot}
                aria-label={name} onClick={()=>setDemo({...demo,shot:index})}>
                <span className="film-image"><Frame index={index} type={type}/><span className="film-number">{num(index+1)}</span></span>
                <span className="film-copy"><strong>{name}</strong><small>{index===shot?'当前预览':'切换镜头'}</small></span>
              </button>)}
          </div>
          <div className="film-now">
            <div><span className="eyebrow">当前分镜 · {num(shot+1)}</span><strong>{seed[shot][0]}</strong><p>{seed[shot][4]}</p></div>
            <button className="primary" onClick={()=>preview(shot)}><Icon name="circleplay"/>播放当前分镜</button>
          </div>
        </div>
      </div>
    </section>
    <section id="workflow" className="workflow">
      <div className="wrap">
        <div className="section-title">
          <div><span className="eyebrow">创作流程</span><h2>从剧本到成片</h2>
            <p className="sub">先定角色，再逐镜打磨。满意的镜头保留，需要调整的单独重做。</p></div>
        </div>
        <div className="stepshow">
          <div id="guide">{guideItems.map(([icon,name,copy],index)=>
            <button key={name} className={index===guide?'on':''} aria-pressed={index===guide} onClick={()=>setDemo({...demo,guide:index})}>
              <span className="guide-icon"><Icon name={icon}/></span>
              <span className="guide-copy"><small>{num(index+1)}</small><strong>{name}</strong><span>{copy}</span></span>
              <Icon name="right"/>
            </button>)}</div>
          <div id="guidepic"><div className="mini">
            <div className="line"><b>{title}</b><small className="muted">云上来信　/　第 01 集</small></div>
            <Frame index={frame} type={type}/><p>{description}</p>
            <div className="line"><small className="muted">{films[type]}示例</small>
              <button className="primary" onClick={()=>openExample(target,{...options,type})}>{cta}<Icon name="ne"/></button>
            </div>
          </div></div>
        </div>
      </div>
    </section>
    <section className="home-plans">
      <button className="glass" onClick={showPlans}><Icon name="crown"/><span><strong>年度授权</strong><small>查看云端生成与商用授权方案</small></span><Icon name="arrow"/></button>
    </section>
  </main>
}
