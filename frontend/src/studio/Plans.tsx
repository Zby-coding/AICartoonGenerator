import {Icon} from './ui'
import {DEMO_CLOUD,DEMO_LOCAL,type Engine} from './project'

function PlanIllustration({cloud}:{cloud:boolean}){
 const id=cloud?'c':'m',dark=cloud?'#7550ee':'#4880da',light=cloud?'#b5a3ff':'#9cceff';
 return <svg viewBox="0 0 210 153" className="planicon" aria-hidden="true">
 <defs>
  <linearGradient id={'face'+id} x1="0" y1="0" x2=".57" y2="1"><stop stopColor="white"/><stop offset=".65" stopColor={light}/><stop offset="1" stopColor={dark}/></linearGradient>
  <linearGradient id={'slip'+id} x2=".9" y2=".65"><stop stopColor={dark}/><stop offset=".5" stopColor={light}/><stop offset="1" stopColor={dark}/></linearGradient>
 </defs>
 <ellipse cx="107" cy="126" rx="73" ry="12" fill={light} opacity=".35"/>
 {cloud?<g transform="rotate(-9 110 80)">
 <path d="M59 114c-43-6-36-58 0-61C72 6 134 1 152 58c48 0 49 63-1 62Z" fill="url(#slipc)"/>
 <path d="M61 106c-42-2-43-56 3-60C77 2 138 2 152 54c42 2 47 55 4 57Z" stroke="#faf8ff" strokeWidth="3" fill="url(#facec)"/>
 <path fill="#fff" d="M105 87V67l-12 10-7-8 26-23 24 26-9 7-11-12v21Z"/>
 </g>:<g transform="matrix(1 -.16 .04 1 -8 16)">
 <path d="M90 95v21l-22 6 43 9 29-7-27-9V96" fill="url(#facem)"/>
 <rect x="39" y="21" width="129" height="89" rx="10" fill="url(#slipm)"/>
 <rect x="45" y="18" width="129" height="88" rx="10" fill="#e4f1ff" stroke="white" strokeWidth="2"/>
 <rect x="50" y="23" width="119" height="72" rx="6" fill="url(#facem)"/>
 <path d="M50 85q28-45 65-29t54-16v52H50Z" fill="#e8f9ff" opacity=".52"/>
 <path d="M101 43 128 59 101 75Z" fill="white"/>
 </g>}
 <path d="M30 22q1 11 11 12-10 1-11 12-1-11-11-12 10-1 11-12m147 78q1 9 10 10-9 1-10 10-1-9-10-10 9-1 10-10" fill={light}/>
 </svg>
}

const faq=[
 ['年费包含什么？','两版都提供一年软件使用权，支持短剧、漫剧、批量排队和单镜重做。云端年版另含固定并发的云端生成服务。当前只演示权益，价格和具体并发数尚未确定。'],
 ['不限条数，为什么云端还需要排队？','条数是累计产量，并发数是同时处理的任务数。比如同时运行 2 个任务时，第 3 个会等到有空位再开始。2 个仅用于演示，正式并发数待定。'],
 ['本地生成要准备什么？','本地年版需要自备兼容的电脑和模型运行环境，硬件、电费与存储费用由使用者承担。实际速度取决于显卡、显存、分辨率与镜头长度。'],
 ['重做镜头会扣点吗？','不会。授权有效期内，重做和首次生成都不扣点，不按 Token 或视频条数结算。新任务照常占用本地资源或云端并发。']
];
const features=[
  ['使用自有设备在本地生成','支持真人短剧与动漫漫剧','批量生成，支持单镜重做','授权期内不限制累计生成条数'],
  ['包含本地年版全部功能','可切换至平台云端生成','云端按固定并发自动排队','授权期内不限制累计生成条数']
]

export function Plans({choose}:{choose:(engine:Engine)=>void}){
  return <main id="plans">
    <section className="planArt">
      <div className="ptitle"><h2>按年授权，全年不限量</h2>
        <p className="sub">短剧、漫剧都能做。免 Token 计费，生成和重做都不按条收费。</p>
      </div>
      <div className="editions">{['本地年版','云端年版'].map((name,i)=>
        <article key={name} className={'edition '+(i?'cloud':'local')}>
          <div className="banner">
            <PlanIllustration cloud={i===1}/><h3>{name}</h3>
            <p>{i?'适合需要持续出片的小工作室':'适合自备显卡的个人创作者'}</p>
            <div className="price">价格待定<span> / 年</span></div>
          </div>
          <div className="bullets">
            {features[i].map(t=><div key={t}><Icon name="check"/>{t}</div>)}
            <p>{i?'同时运行的任务数固定，具体并发数待定。':'实际速度取决于本机性能，设备和电费自理。'}</p>
            <button className={i?'primary':'outline'} onClick={()=>choose(i?DEMO_CLOUD:DEMO_LOCAL)}>体验{i?'云端':'本地'}工作台<Icon name="arrow"/></button>
          </div>
        </article>)}
      </div>
      <p className="planfoot">两种年版均为演示，体验无需付款。实际产量取决于可用算力和单个镜头的生成时间。</p>
    </section>
    <section className="faqs">
      <h2>关于年度授权</h2>
      {faq.map(([q,a],i)=><details key={q} open={i===1}><summary>{q}<Icon name="plus"/></summary><p>{a}</p></details>)}
    </section>
  </main>
}
