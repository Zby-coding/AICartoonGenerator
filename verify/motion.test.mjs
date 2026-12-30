import {test} from 'node:test'
import assert from 'node:assert/strict'
import {makeProject, LOCAL} from '../frontend/src/studio/project.ts'
import {adopted, cutList, finishTask, hasCurrentTake, loopPoints, matchingTakes, needsVideo, shotName, sourceTime, startTasks} from '../frontend/src/studio/motion.ts'

function ready(){
  const p=makeProject()
  p.engine=LOCAL
  p.shots.forEach((s,i)=>{
    s.job={id:'board'+i,kind:'board',status:'success'}
    s.cut={motion:'树叶飘落'}
  })
  return p
}

test('loop previews use the adopted source and stop inside the shot without changing the cut',()=>{
  const p=ready()
  p.shots=[...Array(6)].map((_,i)=>({
    ...p.shots[0],seconds:[3,5,6,6,5,5][i],
    cut:{selected:'v'+i,takes:[{id:'v'+i,board:'board0'}],tail:i===2?'hold':'loop',offset:.5}
  }))
  const before=cutList(p)
  assert.deepEqual(loopPoints(p),[{index:3,at:19,end:20-1/24}])
  assert.equal(sourceTime(p.shots[3],4.75),4.75)
  assert.equal(sourceTime(p.shots[3],5.25),.25)
  assert.deepEqual(cutList(p),before)
  p.shots[3].cut.selected=undefined
  assert.deepEqual(loopPoints(p),[])
  p.shots[3].cut.selected='v3'
  p.shots[3].job={...p.shots[3].job,id:'changed'}
  assert.deepEqual(loopPoints(p),[])
  p.shots[0].seconds=10
  p.shots[1].seconds=8
  assert.deepEqual(loopPoints(p),[{index:0,at:5,end:6},{index:1,at:15,end:16}])
})

test('shot labels follow the timeline order while preserving a creative title',()=>{
  assert.equal(shotName(0,'镜头 01'),'镜头 01')
  assert.equal(shotName(2,'镜头 01'),'镜头 03')
  assert.equal(shotName(9,'重新点亮'),'镜头 10 · 重新点亮')
})

test('draft selection is captured for the batch and render time never changes the edit',()=>{
  const p=ready()
  assert.equal(p.model,'wan')
  const batch=startTasks({...p,profile:'draft'},[0,2],'video')
  assert.equal(batch.shots[1],p.shots[1])
  assert.equal(batch.shots[2].cut.job.profile,'draft')
  const job=batch.shots[0].cut.job
  const changed=structuredClone(batch)
  changed.shots[0].job.id='new-board'
  assert.equal(finishTask(changed,{id:job.id,status:'success'}),changed)
  const first=finishTask({...batch,model:'h3',profile:undefined},{id:job.id,status:'success',elapsed:132.6})
  const take=adopted(first.shots[0])
  assert.equal(take.profile,'draft')
  assert.equal(take.model,'wan')
  assert.equal(take.elapsed,132.6)
  assert.equal(first.shots[0].seconds,4)
  const redo=startTasks(first,[0],'video')
  assert.equal(redo.shots[0].cut.job.model,'h3')
  assert.equal(redo.shots[0].cut.job.profile,undefined)
  assert.equal(finishTask(redo,{id:job.id,status:'success'}),redo)
  const done=finishTask(redo,{id:redo.shots[0].cut.job.id,status:'success'})
  assert.equal(adopted(done.shots[0]),take)
  assert.equal(done.shots[0].cut.takes[1].version,2)
  assert.equal(needsVideo(done.shots[0]),false)
})

test('legacy models, motion text and failed or cancelled retries keep their semantics',()=>{
  const p=ready()
  delete p.model
  assert.equal(startTasks(p,[0],'video').shots[0].cut.job.model,'h3')
  const draft={...p,profile:'draft',model:'wan'}
  assert.equal(startTasks(draft,[0],'motion',true).shots[0].cut.job.profile,undefined)
  const queued=startTasks(draft,[0],'video')
  const id=queued.shots[0].cut.job.id
  for(const status of ['failed','cancelled']){
    const stopped=finishTask(queued,{id,status})
    assert.equal(adopted(stopped.shots[0]),undefined)
    assert.equal(finishTask(stopped,{id,status:'success'}),stopped)
  }
  p.shots[1].cut.motion=' '
  assert.throws(()=>startTasks(p,[0,1],'video'),/第 2 镜/)
  assert.equal(p.shots[0].cut.job,undefined)
})

test('only ready shots without a video for the current board need generation',()=>{
  const {shots}=ready()
  shots[0].cut.takes=[{board:shots[0].job.id}]
  shots[1].cut.takes=[{board:'old'}]
  shots[2].cut.job={status:'queued'}
  shots[3].cut.motion='  '
  shots[4].job.status='failed'
  assert.deepEqual(shots.map(hasCurrentTake),[true,false,false,false,false,false])
  assert.deepEqual(shots.map(needsVideo),[false,true,false,false,false,true])
})

test('reuse matches the current frame, motion and exact render profile without changing the cut',()=>{
  const p=ready(), s=p.shots[0]
  const base={id:'wan',board:s.job.id,model:'wan',motion:'树叶飘落',version:1}
  s.cut={motion:'  树叶飘落\n',selected:base.id,takes:[base,
    {...base,id:'draft',profile:'draft'}, {...base,id:'h3',model:'h3'},
    {...base,id:'old',board:'old'}, {...base,id:'wrong',motion:'下雪'},
    {...base,id:'missing',motion:undefined}]}
  const ids=()=>matchingTakes(p,s).map(t=>t.id)
  assert.deepEqual(ids(),['wan'])
  p.profile='draft'
  assert.deepEqual(ids(),['draft'])
  delete p.model
  assert.deepEqual(ids(),['h3'])
  assert.equal(adopted(s),base)
  s.job.status='failed'
  assert.deepEqual(ids(),[])
})

test('voice settings are optional and can be overridden per shot',()=>{
  const p=ready()
  assert.equal(cutList(p).shots[0].voice,undefined)
  p.voice={mode:'preset',speaker:'Serena'}
  p.shots[1].voice={mode:'preset',speaker:'Vivian'}
  p.shots[2].voice={mode:'clone',reference:'a'.repeat(32),referenceText:'参考'}
  const cut=cutList(p)
  assert.deepEqual(cut.shots[0].voice,p.voice)
  assert.deepEqual(cut.shots[1].voice,p.shots[1].voice)
  assert.deepEqual(cut.shots[2].voice,p.shots[2].voice)
})
