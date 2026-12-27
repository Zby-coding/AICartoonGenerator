import type {CSSProperties} from 'react'
import {artwork} from './artwork'
import {engines,films,ratios,LOCAL,DEMO_CLOUD,type Options,type Shot,type Project} from './project'
import {imageUrl} from './images'
import {hasLocalService} from './LocalTasks'

const path={
 previous:'M5 5v14M19 5 8 12l11 7Z',next:'M19 5v14M5 5l11 7-11 7Z',
 arrow:'M4 12h16m-7-7 7 7-7 7',up:'M12 20V4m-7 7 7-7 7 7',back:'M20 12H4m7-7-7 7 7 7',ne:'M5 19 19 5M6 5h13v13',down:'m6 9 6 6 6-6',right:'m9 6 6 6-6 6',
 plus:'M12 5v14M5 12h14',x:'m6 6 12 12M6 18 18 6',check:'m4 12 5 5L20 6',menu:'M3 5h18M3 12h18M3 19h18',
 circleplay:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M10 8l6 4-6 4Z',play:'M6 4 20 12 6 20Z',pause:'M8 5v14m8-14v14',
 folder:'M3 6q0-2 2-2h5l2 3h7q2 0 2 2v9q0 2-2 2H5q-2 0-2-2zM3 10h18',
 calendar:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM7 3v4m10-4v4M3 10h18m-13 5 3 3 5-5',
 coin:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M8 8h8m-4 0v9',
 infinity:'M12 12C8 6 6 6 4 7.5c-4 3-2 10 2 9.5 4 0 8-10 12-10s6 7 2 9.5c-2 1.5-4 1.5-8-4.5Z',
 wand:'m3 18 13-13 3 3L6 21zM12 9l3 3M5 3v5M2.5 5.5h5M19 14v6M16 17h6',
 spark:'M10 3q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9ZM19 2v6m-3-3h6',
 film:'M3 10h18v9q0 2-2 2H5q-2 0-2-2ZM3 10 2 6l18-4 1 4ZM7 5l3 3m3-4 3 3M9 14h6',
 screen:'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM6 8v3m0-3h3m9 8v-3m0 3h-3',
 pc:'M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM8 21h8m-4-3v3',
 cloud:'M7 19a5 5 0 0 1-1-10 7 7 0 0 1 13 2 4 4 0 0 1-1 8Z',
 script:'M14 3H6q-2 0-2 2v14q0 2 2 2h12q2 0 2-2V9ZM14 3v6h6M8 13h8m-8 4h5',
 person:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 21v-1a8 6 0 0 1 16 0v1Z',
 grid:'M3 4h7v6H3zm11 0h7v6h-7zM3 14h7v6H3zm11 0h7v6h-7z',
 layers:'m2 7 10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5',
 image:'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM3 17l6-6 6 6m-2-2 4-4 4 4M16 7a1 1 0 1 1-2 0 1 1 0 1 1 2 0',
 time:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
 redo:'M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6m-5 5a8 8 0 0 0 14 4l3-3m0 6v-6h-6',
 save:'M12 3v12m-5-5 5 5 5-5M4 16v3q0 2 2 2h12q2 0 2-2v-3',
 crown:'m2 6 6 5 4-7 4 7 6-5-3 12H5Zm4 15h12',
 edit:'M13 5 4 14l-1 6 6-1 12-12-5-5-3 3 5 5M14 21h7',
 lock:'M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM8 10V7a4 4 0 0 1 8 0v3m-4 4v3',
};
export type SymbolName = keyof typeof path

export function Icon({name}: {name: SymbolName}) {
  return <svg aria-hidden="true" className="i" viewBox="0 0 24 24" stroke="currentColor"
    strokeWidth={name==='pause' ? 3 : 1.8} fill={name==='play' ? 'currentColor' : 'none'}
    strokeLinecap="round" strokeLinejoin="round"><path d={path[name]} /></svg>
}

export function BrandDefs() {
  return (<svg className="defs" aria-hidden="true" xmlns="http://www.w3.org/2000/svg">
<defs>
  <linearGradient id="wing" x1=".3" y1="0" x2=".58" y2="1"><stop stopColor="#ba85ff"/><stop offset=".55" stopColor="#8652ff"/><stop offset="1" stopColor="#5231d4"/></linearGradient>
  <linearGradient id="shade" x2="1" y2=".9"><stop stopColor="#8052fc"/><stop offset="1" stopColor="#4327b2"/></linearGradient>
  <symbol id="brand" viewBox="0 0 48 44">
    <path d="M1 13 16 19 30 4 25 23 11 36 10 22Z" fill="url(#wing)"/>
    <path d="m11 36 14-13 20-15-7 21-13 11-3-12Z" fill="url(#shade)"/>
    <path d="m11 36 11-8 3 12Z" fill="#ac7cff"/><path d="m22 28 9-7-1 8Z" fill="white"/>
    <path d="M38 0c1 4 2 5 6 5-4 1-5 2-6 6-1-4-2-5-6-6 4 0 5-1 6-5" fill="#8655fc"/>
  </symbol>
</defs></svg>)
}

export function Logo({home}: {home: () => void}) {
  return <button className="logo" onClick={home} aria-label="漫AI 首页">
    <svg viewBox="0 0 48 44" aria-hidden="true"><use href="#brand"/></svg>漫AI
  </button>
}

export function Frame({index,type=0,cards=false,local=false,src}:{
  index:number;type?:number;cards?:boolean;local?:boolean;src?:string
}) {
  if(local)return <span className="frame generated">{src?<img src={src} alt="本机生成图"/>:<Icon name="grid"/>}</span>
  const {url,column,row}=artwork(index,type,cards)
  return <span aria-hidden="true" className="frame" style={{
    '--src': 'url("'+url+'")', '--x': (column*50)+'%', '--y': (row*100)+'%'
  } as CSSProperties}/>
}

export function ShotFrame({p,shot}:{p:Project;shot:Shot}){
  return <Frame index={shot.img} type={p.type} local={p.engine===LOCAL} src={imageUrl(shot.job)}/>
}

const settings = {type: films, ratio: ratios, engine: engines}
const labels = {type:'创作类型',ratio:'画面比例',engine:'生成方式'}
export type SetOption = (field:keyof Options, value:number) => void
export function Pick({field,value,change}: {field:keyof Options; value:number; change:SetOption}) {
  const icon = field==='type' ? 'film' : field==='ratio' ? 'screen' : value===DEMO_CLOUD ? 'cloud' : 'pc'
  return <label className="pick"><Icon name={icon}/>{settings[field][value]}<Icon name="down"/>
    <select aria-label={labels[field]} value={value} onChange={e=>change(field,Number(e.target.value))}>
      {settings[field].map((text,i)=>field==='engine'&&i===LOCAL&&!hasLocalService?null:
        <option key={i} value={i}>{text}{field==='engine'&&hasLocalService?(i===LOCAL?'（真实生成）':'（演示）'):''}</option>)}
    </select>
  </label>
}

export function OptionsBar({options,change}: {options:Options; change:SetOption}) {
  return <>{(['type','ratio','engine'] as const).map(field=>
    <Pick key={field} field={field} value={options[field]} change={change}/>)}</>
}

export function StyleTabs({type,change,id}: {type:number; change:(value:number)=>void; id?:string}) {
  return <div id={id} className="seg">{films.map((film,i)=>
    <button key={film} aria-pressed={type===i} className={type===i?'on':''} onClick={()=>change(i)}>{film}</button>
  )}</div>
}
