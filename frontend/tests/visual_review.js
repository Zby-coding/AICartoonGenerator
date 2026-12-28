'use strict'
const byId = id => document.getElementById(id)
const shotSelect = byId('shot')
const columns = byId('columns')
const dialog = document.querySelector('dialog')
const drafts = new Map()
const names = {wan:'Wan',h3:'H3'}
const statuses = {pending:'待评', pass:'通过', fail:'不合格'}
let data
let saving = false

// Treat operator entries, prompts and model metadata as plain text.
function el(tag, text='', css='') {
  const node = document.createElement(tag)
  node.textContent = text
  node.className = css
  return node
}

function fields(entries) {
  const list = el('dl')
  for (const [key, value] of Object.entries(entries)) {
    list.append(el('dt',key), el('dd',value == null ? '缺失' :
      typeof value === 'object' ? JSON.stringify(value,null,2) : String(value)))
  }
  return list
}

function details(title, content) {
  const node = el('details')
  node.append(el('summary',title), content)
  return node
}

function local(url) {
  const parsed = new URL(url,location.href)
  if (parsed.origin !== location.origin) throw Error('只允许打开本批次的本地素材')
  return parsed.href
}

function thumbnail(url,title) {
  const button = el('button',title)
  const image = el('img')
  image.src = local(url)
  image.alt = ''
  button.prepend(image)
  button.onclick = () => {
    dialog.querySelector('strong').textContent = title
    dialog.querySelector('img').src = image.src
    dialog.showModal()
  }
  return button
}
dialog.querySelector('button').onclick = () => dialog.close()

async function request(body) {
  const response = await fetch('/api/review', body ? {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
  } : {cache:'no-store'})
  const result = await response.json()
  if (!response.ok) throw Error(result.error || '操作失败，请检查服务')
  return result
}

function draftNotice() {
  byId('draft').textContent = drafts.size ? '当前有 '+drafts.size+' 条评价尚未保存。切换镜头会保留编辑，离开页面前请逐条保存。' : ''
}
window.addEventListener('beforeunload', event => {
  if (drafts.size || saving) { event.preventDefault(); event.returnValue = true }
})

function reviewForm(clip) {
  const form = el('form')
  const saved = clip.review
  const draft = drafts.get(clip.id) || {id:clip.id, revision:saved.revision,
    scores:{...saved.scores}, comments:{...saved.comments}, defects:[...saved.defects]}
  const head = el('div','','row spread rule')
  const average = saved.average == null ? '' : '　均分 '+Number(saved.average).toFixed(2)
  head.append(el('h3','人工评价'+average),el('strong',statuses[saved.status],saved.status))
  const group = el('fieldset')
  const note = el('span',drafts.has(clip.id) ? '未保存' : '已存版本 '+saved.revision,'note')
  note.setAttribute('role','status')
  function change() {
    drafts.set(clip.id,draft)
    note.textContent = '未保存'
    draftNotice()
  }
  for (const name of data.dimensions) {
    const row = el('div','','dimension')
    if (!clip.applicable.includes(name)) {
      row.append(el('span',name),el('span','不适用 · 不计均分','note'))
    } else {
      const label = el('label',name)
      const score = el('select')
      score.setAttribute('aria-label',name+'评分')
      score.add(new Option('待评',''))
      for (let i=1;i<=5;i++) score.add(new Option(i+' 分',String(i)))
      score.value = draft.scores[name] ?? ''
      score.onchange = () => {
        if (score.value) draft.scores[name] = Number(score.value)
        else delete draft.scores[name]
        change()
      }
      const comment = el('textarea')
      comment.setAttribute('aria-label',name+'评语')
      comment.placeholder = '填写评语'
      comment.rows = 2
      comment.value = draft.comments[name] ?? ''
      comment.oninput = () => {
        if (comment.value.trim()) draft.comments[name] = comment.value
        else delete draft.comments[name]
        change()
      }
      label.append(score)
      row.append(label,comment)
    }
    group.append(row)
  }
  const severe = el('div','','row')
  for (const defect of data.defects) {
    const box = el('input')
    box.type = 'checkbox'
    box.checked = draft.defects.includes(defect)
    box.onchange = () => {
      if (box.checked) draft.defects.push(defect)
      else draft.defects = draft.defects.filter(d=>d!==defect)
      change()
    }
    const label = el('label',defect)
    label.prepend(box)
    severe.append(label)
  }
  group.append(el('h3','严重缺陷 · 任一项直接判退','rule fail'),severe)
  const footer = el('div','','row spread rule')
  const submit = el('button','保存评价','primary')
  const error = el('p')
  error.setAttribute('role','alert')
  footer.append(submit,note)
  form.append(head,el('p','适用项均分至少 4 分，每项至少 3 分。缺评可先保存，人工结论以保存结果为准。','note'),group,footer,error)
  form.onsubmit = async event => {
    event.preventDefault()
    if (saving) return
    saving = true
    group.disabled = true
    error.textContent = ''
    note.textContent = '保存中…'
    const controls = document.querySelectorAll('#shot,section>div>select,button[type=submit],form button')
    controls.forEach(c=>c.disabled=true)
    try {
      clip.review = await request(draft)
      drafts.delete(clip.id)
      form.replaceWith(reviewForm(clip))
      draftNotice()
    } catch (err) {
      error.textContent = err.message
      note.textContent = '保存失败，编辑已保留'
    } finally {
      saving = false
      group.disabled = false
      controls.forEach(c=>c.disabled=false)
    }
  }
  return form
}

function panel(model, clips, chosen, refresh) {
  const clip = clips.find(c=>c.id===chosen[model])
  const section = el('section')
  section.setAttribute('aria-label',names[model])
  const heading = el('div','','row spread')
  const picker = el('select')
  picker.setAttribute('aria-label',names[model]+' 原片')
  clips.forEach((c,i)=>picker.add(new Option('原片 '+(i+1)+' · '+c.id.slice(0,10),c.id)))
  picker.value = clip.id
  picker.onchange = () => { chosen[model]=picker.value; refresh() }
  heading.append(el('h2',names[model]),picker)
  const video = el('video')
  video.controls = true
  video.muted = true
  video.playsInline = true
  video.preload = 'metadata'
  video.src = local(clip.video)
  video.setAttribute('aria-label',names[model]+' 完整原片')
  video.onerror = () => { byId('problem').textContent = names[model]+' 原片无法播放，请检查素材。' }
  const strip = el('div','','strip')
  strip.append(thumbnail(clip.board,'首帧'))
  clip.frames.forEach((url,index)=>strip.append(thumbnail(url,'关键帧 '+(index+1))))
  const meta = el('div','','meta')
  meta.append(details('采样参数',fields(clip.parameters)), details('自动检测',fields(clip.automatic)))
  section.append(heading,video,strip,fields({'任务':clip.id,'种子':clip.seed,'动作':clip.motion}),meta,reviewForm(clip))
  return section
}

const videos = () => [...columns.querySelectorAll('video')]
byId('pause').onclick = () => videos().forEach(v=>v.pause())
byId('play').onclick = async () => {
  byId('problem').textContent = ''
  const list = videos()
  list.forEach(v=>{v.pause(); v.currentTime=0; v.playbackRate=1})
  try { await Promise.all(list.map(v=>v.play())) }
  catch {
    list.forEach(v=>v.pause())
    if (list[0]?.isConnected) byId('problem').textContent = '重播失败，请检查原片是否可用。'
  }
}

function showShot() {
  const shot = data.shots[shotSelect.selectedIndex]
  const type = {actor:'人物出镜',back:'背影',hands:'手部',none:'无人'}
  byId('brief').replaceChildren(el('h2',shot.prompt),el('span',type[shot.presence] || shot.presence,'note'),
    details('剧情要求',el('p',shot.story)))
  const groups = Object.keys(names).map(model=>[model,shot.clips.filter(c=>c.model===model)]).filter(([,list])=>list.length)
  const chosen = Object.fromEntries(groups.map(([name,list])=>[name,list[0].id]))
  function refresh() {
    videos().forEach(v=>v.pause())
    byId('problem').textContent = ''
    columns.replaceChildren(...groups.map(([model,list])=>panel(model,list,chosen,refresh)))
    const pair = shot.pairs.find(p=>p.wan===chosen.wan && p.h3===chosen.h3)
    byId('pair').className = pair?.valid ? 'pass' : 'pending'
    byId('pair').textContent = pair?.valid ? '有效对照' : pair ?
        '无效对照 · '+pair.reasons.join('、') : groups.length<2 ? '缺少双模型对照' : '未确认对照条件'
    byId('play').disabled = byId('pause').disabled = !groups.length
  }
  refresh()
}

request().then(result=>{
  data = result
  byId('batch').textContent = data.batch
  if (!data.shots.length) {
    byId('pair').textContent = '本批次暂无可评价原片。'
    return
  }
  data.shots.forEach((s,i)=>{
    const label = [s.style==='film'?'真人':s.style==='anime'?'动漫':s.style,
      s.ratio,'第 '+s.number+' 镜',s.clips.length+' 条原片'].filter(Boolean).join(' · ')
    shotSelect.add(new Option(label,String(i)))
  })
  shotSelect.disabled = false
  shotSelect.onchange = showShot
  showShot()
}).catch(err=>{
  byId('pair').textContent = ''
  byId('problem').textContent = '读取失败 · '+err.message
})
