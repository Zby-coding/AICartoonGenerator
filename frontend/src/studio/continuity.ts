import {example,seed,Stage,clearShot,type Cue,type Project,type Shot} from './project.ts'

export const presenceLabels={actor:'主角出镜',back:'主角背影',hands:'仅双手',none:'无人'}
const bridge='晨雾中的白石拱桥，雕花栏杆，延伸至云海深处的金顶天宫，淡紫云霞'
const windowScene='云中驿站，深色木窗与菱形窗棂，晨光穿过窗格，窗外淡紫云海'
const crane='一只悬空的紫色折纸千纸鹤，硬挺的三角形纸翼、尖折细颈、金色细星纹，清晰的几何折痕'
const map='同一张紫色信纸展开成方形，交叉的折痕，金色星点和连线组成星图'
const letter:Cue[]=[
  {presence:'none',scene:bridge,prop:''},
  {presence:'none',scene:'云中驿站的深色木廊檐，淡紫云海，飘散的粉色花瓣',prop:crane},
  {presence:'actor',scene:windowScene,prop:crane},
  {presence:'hands',scene:windowScene,prop:map},
  {presence:'actor',scene:windowScene,prop:'画面下沿仅露出一角紫色信纸，金色星纹'},
  {presence:'back',scene:bridge,prop:''}
]

// Custom stories use editable text suggestions, independent of repeated artwork indices.
export function cueFor(p:Project,s:Shot):Cue{
  if(s.cue)return s.cue
  if(p.idea.trim()===example&&s.title===seed[s.img]?.[0])return letter[s.img]
  const text=s.prompt
  const presence=/空镜|无人|不出镜/.test(text)?'none':/双手|手部特写/.test(text)?'hands':
    /背影|背对/.test(text)?'back':/纸鹤|风景|全景/.test(text)&&!text.includes(p.role)&&!/[她他人]/.test(text)?'none':'actor'
  const scene=text.match(/[^，。！？、\s]{0,8}(?:窗前|海边|桥上|山谷|森林|街头|房间|驿站|教室|客厅|花园|室内|屋顶)/)?.[0]??'沿用剧本环境'
  const prop=/星图|信纸/.test(text)?'信纸':/纸鹤/.test(text)?'折纸千纸鹤':
    text.match(/(?:拿着|握着|捧着|举起|打开)([^，。！？]{1,12})/)?.[1]??''
  return {presence,scene,prop}
}

export const needsPortrait=(cue:Cue)=>cue.presence==='actor'||cue.presence==='back'

export function changeStyle(p:Project,type:number):Project{
  if(type===p.type)return p
  const shots=p.shots.map((s):Shot=>({...s,job:s.otherJob,otherJob:s.job,cut:s.otherCut,otherCut:s.cut,
    status:s.otherJob?.status==='success'?'已完成':'草稿'}))
  return {...p,type,shots,otherCharacter:p.character,character:p.otherCharacter,
    locked:!!p.otherLocked,otherLocked:p.locked,approveOnReady:false,
    step:p.step===Stage.script?Stage.script:Stage.role}
}

export function clearBoth(s:Shot):Shot{
  return {...clearShot(s),otherJob:undefined}
}

export function editCue(p:Project,index:number,patch:Partial<Cue>):Project{
  const shots=p.shots.slice()
  const shot=shots[index]
  shots[index]={...clearBoth(shot),cue:{...cueFor(p,shot),...patch}}
  return {...p,shots}
}

export function visualFor(p:Project,shots:Shot[],i:number){
  const cue=cueFor(p,shots[i])
  if(!needsPortrait(cue))return
  for(let j=i-1;j>=0;j--){
    const ref=cueFor(p,shots[j])
    if(ref.presence!=='none'&&!(ref.presence==='hands'&&cue.prop.trim()))continue
    if(cue.prop?ref.prop===cue.prop:!ref.prop&&ref.scene===cue.scene){
      const job=shots[j].job
      if(job&&job.status!=='failed'&&job.status!=='cancelled')return job
    }
  }
}
