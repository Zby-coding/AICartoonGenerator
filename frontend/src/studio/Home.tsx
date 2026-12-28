import {films,seed,example,makeProject,num,Stage,defaults,type Step,type Options,type Project} from './project'
import {Frame,Icon,OptionsBar,StyleTabs} from './ui'

const entries=[
  ['真人短剧','把剧本拍成真人故事',{type:0}],
  ['动漫漫剧','用动漫讲述故事',{type:1}],
  ['角色设定','统一人物造型',{step:Stage.role}],
  ['分镜设计','逐镜调整画面与台词',{step:Stage.board}],
  ['批量生成','多镜排队，集中预览',{step:Stage.queue}]
] as const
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
  showPlans:()=>void
  watch:(project:Project,index:number)=>void
  openExample:(step:Step,options:Options)=>void
  start:()=>void
  focus:()=>void
  upload:()=>void
  notify:(text:string)=>void
}

export function Home({demo,setDemo,options,setOptions,idea,setIdea,showPlans,watch,openExample,start,focus,upload,notify}:Props){
  const {type,shot,guide}=demo
  const [,title,,description,cta,frame,target]=guideItems[guide]
  const preview=(start:number)=>watch(makeProject(undefined,{...defaults,type}),start)
  function shortcut(action:typeof entries[number][2]) {
    if('step' in action)return openExample(action.step,options)
    setOptions({...options,type:action.type})
    focus()
    notify('已选择'+films[action.type]+'，可输入剧本或试试示例')
  }
  return <main id="home">
    <section className="opening">
      <div className="lead">
        <div className="poster" role="img" aria-label="云笙的真人与动漫形象"/>
        <div className="wrap leadin">
          <span className="lead-kicker"><Icon name="film"/>真人短剧　 /　动漫漫剧</span>
          <h1>把你的故事，<br/><strong>拍成短剧</strong></h1>
          <p>从剧本到分镜，逐镜设计动作，剪出完整故事。</p>
          <div className="leadbtn">
            <button className="glass" aria-label="观看样片" onClick={()=>preview(0)}><Icon name="circleplay"/>观看样片 <small>00:24</small></button>
            <button onClick={showPlans}>查看年度授权<Icon name="ne"/></button>
          </div>
        </div>
      </div>
      <div id="compose">
        <div className="line script-heading">
          <label htmlFor="idea"><Icon name="script"/>故事或剧本</label>
          <button className="samplefill" onClick={()=>{setIdea(example);document.getElementById('idea')?.focus()}}>
            <Icon name="wand"/>试试示例
          </button>
        </div>
        <div className="thought">
          <textarea id="idea" aria-label="故事或剧本" placeholder="写下一句话，或粘贴剧本，开始创作你的故事…" maxLength={20000}
            value={idea} onChange={e=>setIdea(e.target.value)}/>
        </div>
        <div className="bar">
          <button className="attach" title="导入 TXT / Markdown 剧本" aria-label="导入剧本" onClick={upload}><Icon name="plus"/></button>
          <div id="selectors"><OptionsBar options={options} change={(key,value)=>setOptions({...options,[key]:value})}/></div>
          <button className="primary start" onClick={start}><Icon name="spark"/>开始创作</button>
        </div>
      </div>
      <div className="wrap" id="tools">
        <h2 className="smalltitle">创作工具</h2>
        <div className="shortcuts">{entries.map(([name,copy,action],i)=>
          <button className="short" key={name} onClick={()=>shortcut(action)}><Frame index={i} cards/>
            <span><strong>{name}</strong><small>{copy}</small></span><Icon name="ne"/>
          </button>)}</div>
      </div>
    </section>
    <section className="showcase" id="examples">
      <h2>一个故事，两种画风</h2>
      <p className="sub">切换真人与动漫，看看《云上来信》的同一组分镜。</p>
      <StyleTabs id="compare" type={type} change={value=>setDemo({...demo,type:value})}/>
      <div id="showfilm">
        <div className="cinema">
          <Frame index={shot} type={type}/>
          <div className="cinecopy"><h3>云上来信</h3><p>古风奇幻　/　分镜样片　/　00:24</p></div>
          <button className="playround" onClick={()=>preview(shot)} aria-label="从当前分镜播放"><Icon name="play"/></button>
        </div>
        <div className="rail landscape">{seed.map(([name],i)=>
          <button key={name} className={i===shot?'active':''} title={name} aria-label={name}
            aria-pressed={i===shot} onClick={()=>setDemo({...demo,shot:i})}><Frame index={i} type={type}/><small>{num(i+1)}</small></button>
        )}</div>
      </div>
    </section>
    <section id="workflow" className="workflow">
      <h2>从剧本到成片</h2>
      <p className="sub">先定角色，再逐镜打磨。满意的镜头保留，需要调整的单独重做。</p>
      <div className="stepshow">
        <div id="guide">{guideItems.map(([icon,name,copy],i)=>
          <button key={name} className={i===guide?'on':''} aria-pressed={i===guide} onClick={()=>setDemo({...demo,guide:i})}>
            <Icon name={icon}/><span><strong>{name}</strong><small>{copy}</small></span>
          </button>
        )}</div>
        <div id="guidepic"><div className="mini">
          <div className="line"><b>{title}</b><small className="muted">云上来信　/　第 01 集</small></div>
          <Frame index={frame} type={type}/><p>{description}</p>
          <div className="line"><small className="muted">{films[type]}示例</small>
            <button className="primary" onClick={()=>openExample(target,{...options,type})}>{cta}<Icon name="ne"/></button>
          </div>
        </div></div>
      </div>
    </section>
    <section className="outro">
      <h2>用漫AI，拍出你的下一部剧</h2>
      <button className="primary" onClick={focus}>开始创作<Icon name="arrow"/></button>
    </section>
  </main>
}
