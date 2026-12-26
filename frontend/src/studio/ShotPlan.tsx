import {clearBoth,cueFor,editCue,presenceLabels} from './continuity'
import {num,type Cue,type Project} from './project'

interface Props {
  p:Project
  update:(changes:Partial<Project>)=>void
  busy:boolean
  only?:number
}

export function ShotPlan({p,update,busy,only}:Props){
  return <fieldset disabled={busy} className={'shot-plan'+(only===undefined?'':' compact')}>
    {only===undefined&&<>
      <h3>出镜清单</h3>
      <p className="note">两版共用剧情、造型和清单，分别定妆。可逐镜调整，修改清单会让两版的该镜回到草稿。无人和手部镜头不引用人脸。</p>
    </>}
    {p.shots.map((s,i)=>{
      if(only!==undefined&&i!==only)return null
      const cue=cueFor(p,s)
      const label='第 '+(i+1)+' 镜'
      const edit=(patch:Partial<Cue>)=>update({shots:editCue(p,i,patch).shots})
      return <div className="cue" key={i}>
        {only===undefined&&<b><em>{num(i+1)}</em>{s.title}</b>}
        <label>出镜方式<select aria-label={label+'出镜方式'} value={cue.presence}
          onChange={e=>edit({presence:e.target.value as Cue['presence']})}>
          {Object.entries(presenceLabels).map(([key,text])=>
            <option key={key} value={key}>{key==='actor'?p.role||text:text}</option>)}
        </select></label>
        <label>场景<textarea rows={2} maxLength={300} aria-label={label+'场景'}
          value={cue.scene} onChange={e=>edit({scene:e.target.value})}/></label>
        <label>道具<textarea rows={2} maxLength={300} placeholder="无道具" aria-label={label+'道具'}
          value={cue.prop} onChange={e=>edit({prop:e.target.value})}/></label>
        {only===undefined&&<label className="cue-prompt">画面描述
          <textarea rows={1} maxLength={Math.max(500,s.prompt.length)} aria-label={label+'画面描述'}
            value={s.prompt} onChange={e=>update({shots:p.shots.map((shot,index)=>index===i?
              {...clearBoth(shot),cue,prompt:e.target.value}:shot)})}/>
        </label>}
      </div>
    })}
  </fieldset>
}
