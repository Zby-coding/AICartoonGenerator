import type {Cut,Model} from './motion.ts'
export const storage='manai.design.v1'
// Persisted screen numbers 0–4 are shared with pre-P2 projects.
export const Stage={script:0,role:1,board:2,queue:3,preview:4,motion:5,edit:6} as const
export type Step=typeof Stage[keyof typeof Stage]
export const DEMO_LOCAL=0
export const DEMO_CLOUD=1
export const LOCAL=2
export type Engine=typeof DEMO_LOCAL|typeof DEMO_CLOUD|typeof LOCAL
export interface Options { type:number; engine:Engine; ratio:number }
export interface ImageJob {
  previous?:ImageJob
  visual?:string
  id:string; kind:'character'|'board'
  status:'waiting'|'submitting'|'queued'|'running'|'cancelling'|'cancelled'|'failed'|'success'
  step?:number; total?:number; phase?:string; error?:string; retryOf?:string
  cancelRequested?:boolean; rejected?:boolean; offline?:boolean
}
export interface Cue {
  presence:'none'|'actor'|'hands'|'back'
  scene:string
  prop:string
}
export interface Voice {
  mode:'preset'|'clone'
  speaker?:string
  reference?:string
  referenceText?:string
  style?:string
}
export interface Shot {
  cut?:Cut
  otherCut?:Cut
  cue?:Cue
  otherJob?:ImageJob
  job?:ImageJob
  title:string; scale:string; move:string; prompt:string; caption:string
  seconds:number; img:number; status:'草稿'|'已完成'; from?:number; until?:number
  voice?:Voice
}
export interface Project extends Options {
  model?:Model
  profile?:'draft'
  otherCharacter?:ImageJob
  otherLocked?:boolean
  approveOnReady?:boolean
  character?:ImageJob
  title:string; idea:string; role:string; look:string; shots:Shot[]
  locked:boolean; confirmed:boolean; step:Step; index:number
  voice?:Voice
}
export interface Library {list:Project[]; current:number}

export const films=['真人短剧','动漫漫剧']
export const engines=['本地生成','云端生成','本机 AI']
export const ratios=['16:9','9:16','1:1']
export const steps=['剧本创作','角色设定','分镜编辑','生成队列','预览导出','动态视频','时间线精剪']
export const defaults:Options={type:0,engine:DEMO_CLOUD,ratio:0}
export const num=(n:number)=>String(n).padStart(2,'0')
export const time=(n:number)=>num(Math.floor(n/60))+':'+num(Math.floor(n%60))
export const duration=(p:Project, end=p.shots.length)=>p.shots.slice(0,end).reduce((n,s)=>n+s.seconds,0)
export const voiceFor=(p:Project,s:Shot):Voice|undefined=>s.voice??p.voice

export const example='清晨，一只纸鹤飞进云中驿站。守信人云笙拆开它，发现了失踪多年的姐姐留下的星图。她循着星光，走上通往天宫的长桥。';
export const seed=[
 ['云海初晓','远景','缓慢推进','晨光穿透淡紫色的云海，天宫与长桥渐渐显现。','天亮时，云上的路就会出现。'],
 ['纸鹤穿花','近景','跟随','纸鹤掠过廊檐，在纷飞的花瓣中留下一缕金光。','一封迟到了七年的信，终于到了。'],
 ['窗前相遇','中景','缓慢推进','云笙在窗前侧过脸，注视着悬停的纸鹤。晨光穿过窗棂，落在她的发梢。','是姐姐的纸鹤。'],
 ['展开星图','特写','固定','双手小心地展开信纸，金色星图沿着折痕亮起。','她把回家的路，藏在了星星里。'],
 ['含泪而笑','特写','缓慢推进','云笙垂眸，眼中映出星光，唇角轻轻扬起。','这一次，换我去找你。'],
 ['踏上云桥','远景','缓慢拉远','云笙踏上白石长桥，衣带随风扬起，云海深处洒下金光。','云海尽头，有人在等我。']
];
const roleDesc='云中驿站的守信人。黑发半束，银色花簪，白衣外罩淡紫轻纱。性格沉静，目光坚定。';

export function suggestLook(text:string){
  if(text.trim()===example)return roleDesc
  const details=text.match(/[^，。！？\n]{0,16}(?:长发|短发|发髻|马尾|身穿|身着|戴着|披着|着装)[^，。！？\n]{0,24}/g)
  return details?.join('，').slice(0,500)||'黑色短发，浅色上衣，深色外套。神态自然，目光坚定。'
}

export function splitStory(text:string,count?:number):Shot[] {
  const shots:Shot[]=seed.map(([title,scale,move,prompt,caption],img)=>
    ({title,scale,move,prompt,caption,seconds:4,status:'草稿',img}))
  if (text.trim()===example&&!count) return shots
  const parts=text.trim().split(/(?:\r?\n)+|(?<=[。！？!?])/u).map(s=>s.trim()).filter(Boolean)
  const group=Math.max(1,Math.ceil(parts.length/60))
  const output:Shot[]=[]
  const total=count??Math.ceil(parts.length/group)
  for(let index=0;index<total;index++){
    const start=count?Math.floor(index*parts.length/total):index*group
    const end=count?Math.max(start+1,Math.floor((index+1)*parts.length/total)):start+group
    const prompt=parts.slice(start,end).join('')
    output.push({...shots[index%shots.length], title:'镜头 '+num(index+1),prompt,caption:prompt.slice(0,60)})
  }
  return output
}

export function makeProject(text=example, options=defaults, step:Step=Stage.board):Project {
  const idea=text.trim()||example
  const demo=idea===example
  return {
    ...options, model:'wan', idea, title:demo?'云上来信':idea.split(/[\n，。！？]/)[0].slice(0,16)||'新故事',
    role:demo?'云笙':'主角', look:demo||options.engine===LOCAL?suggestLook(idea):'', shots:demo?splitStory(idea):[],
    confirmed:demo,locked:demo&&options.engine!==LOCAL,
    step:!demo?Stage.script:options.engine===LOCAL&&step>Stage.role?Stage.role:step,index:demo?2:0
  }
}

export function atTime(p:Project, t:number):Shot {
  for(const s of p.shots){
    if(t<s.seconds)return s
    t-=s.seconds
  }
  return p.shots[p.shots.length-1]
}

export function pristineExample(p:Project, options:Options){
  return p.engine!==LOCAL && p.idea===example && p.title==='云上来信' && p.role==='云笙' && p.look===roleDesc
    && p.confirmed && p.locked && p.type===options.type && p.ratio===options.ratio && p.engine===options.engine
    && p.shots.length===seed.length && p.shots.every((shot,i)=>shot.img===i && shot.prompt===seed[i][3]
       && shot.caption===seed[i][4] && shot.seconds===4 && shot.move===seed[i][2] && shot.scale===seed[i][1])
}

export function clearShot(shot:Shot):Shot{
  return {...shot,job:undefined,from:undefined,until:undefined,status:'草稿'}
}
