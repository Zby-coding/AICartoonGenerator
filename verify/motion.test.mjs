import {test} from 'node:test'
import assert from 'node:assert/strict'
import {makeProject, LOCAL} from '../frontend/src/studio/project.ts'
import {adopted, finishTask, hasCurrentTake, needsVideo, startTasks} from '../frontend/src/studio/motion.ts'

function ready(){
  const p=makeProject()
  p.engine=LOCAL
  p.shots.forEach((s,i)=>{
    s.job={id:'board'+i,kind:'board',status:'success'}
    s.cut={motion:'树叶飘落'}
  })
  return p
}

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
