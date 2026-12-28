import {campusPeriods,days,escape as e,seq} from './scheduler.js'
import {timetable} from './timetable.js'
import {png} from './exporter.js'

const campuses={zhuhai:'珠海',panyu:'番禺'}
const button=(action,text,cls='')=>`<button type="button" data-edit="${action}" class="${cls}">${text}</button>`
function weekList(text) {
  const result=new Set()
  for(const part of text.split(',')){
    const match=/^(\d{1,2})(?:-(\d{1,2}))?$/.exec(part)
    const start=Number(match?.[1]),end=Number(match?.[2]??start)
    if(!match||start<1||start>end||end>53)throw Error('周次应在 1 至 53 之间，例如 1-8,10,12')
    for(let i=start;i<=end;i++)result.add(i)
  }
  return [...result].sort((a,b)=>a-b)
}

function compactWeeks(weeks){
  const parts=[]
  for(let i=0;i<weeks.length;i++){
    const first=weeks[i]
    while(weeks[i+1]===weeks[i]+1)i++
    parts.push(first===weeks[i]?first:first+'-'+weeks[i])
  }
  return parts.join(',')
}

const clock=(row,times)=>[row.from||times[row.start-1].slice(0,5),row.to||times[row.end-1].slice(-5)]
function buildCourses(rows,times){
  const slots=rows.map(r=>({...r,weeks:weekList(r.weeks),range:r.weeks+'周'}))
  return slots.map((r,i)=>{
    const [start,end]=clock(r,times)
    const clash=slots.some((q,j)=>{
      if(i===j||q.day!==r.day)return false
      const [a,b]=clock(q,times)
      return start<b&&a<end&&q.weeks.some(w=>r.weeks.includes(w))
    })
    const tone=Array.from(r.name).reduce((n,c)=>(n+c.codePointAt(0))%5,0)
    return {id:String(i),key:String(i),name:r.name,teacher:r.teacher,tone,slots:[r],clash}
  })
}

// Imported rows contain no teaching class identifiers or application flags.
function copiedRows(plan,rows,times){
  const next=[...rows]
  let skipped=0
  for(const c of plan){
    if(!c.slots.length)skipped++
    for(const slot of c.slots){
      if(slot.end>times.length){skipped++;continue}
      const {day,start,end,room}=slot
      const row={name:c.name,teacher:c.teacher||'',room,day,start,end,
        weeks:compactWeeks([...slot.weeks].sort((a,b)=>a-b)),from:'',to:''}
      if(!next.some(r=>Object.keys(row).every(k=>r[k]===row[k])))next.push(row)
    }
  }
  return {next,skipped}
}

let active=null
export function closeManual(){
  if(active)active.close()
}

export async function openManual({api,scope,plan,campus}){
  if(active)return
  const book=document.createElement('dialog')
  const edit=document.createElement('dialog')
  book.className='manualBook'
  book.setAttribute('aria-label','手动课表')
  edit.className='manualEdit'
  edit.setAttribute('aria-labelledby','editTitle')
  document.body.append(book,edit)
  let current=scope,data,busy=false,undo=null
  const isGuest=()=>current==='guest'
  const rows=()=>data[data.campus]
  const times=()=>campusPeriods[data.campus]
  const headers=()=>({'X-Plan-Scope':current,'Content-Type':'application/json'})
  const tell=(message,error=false)=>{
    const el=(edit.open?edit:book).querySelector('[role="status"]')
    if(el){el.textContent=message;el.classList.toggle('manualError',error)}
  }
  active={close(){
    edit.close()
    book.close()
    edit.remove()
    book.remove()
    active=null
  }}
  book.oncancel=ev=>{ev.preventDefault();if(!busy)closeManual()}
  edit.oncancel=ev=>{if(busy)ev.preventDefault()}
  async function load(next){
    const fresh=await api('manual',{headers:{...headers(),'X-Plan-Scope':next}})
    current=next
    data=fresh
    undo=null
    if(!isGuest()&&campus&&!fresh.zhuhai.length&&!fresh.panyu.length)data.campus=campus
    render()
  }
  function render(message=''){
    const {scrollTop=0,scrollLeft=0}=book.querySelector('.manualScroll')||{}
    const courses=buildCourses(rows(),times())
    const clashes=courses.filter(c=>c.clash).length
    book.innerHTML=`<div class="manualTop">
      <h2>手动课表</h2>
      <div class="campusSwitch" role="group" aria-label="切换校区">${Object.entries(campuses).map(([key,label])=>
        `<button data-edit="campus" data-id="${key}" aria-pressed="${key===data.campus}">${label}</button>`).join('')}</div>
      ${scope==='guest'?'<small>免登录 · 本机保存</small>':
        `<select aria-label="课表归属" id="manualScope"><option value="account" ${!isGuest()?'selected':''}>本人课表</option><option value="guest" ${isGuest()?'selected':''}>免登录课表</option></select>`}
      <div class="grow"></div>
      ${!isGuest()&&plan.length?button('copy','复制当前方案','tone2'):''}
      ${courses.length?button('png','导出图片'):''}
      ${button('add','＋ 新增课程','primary')}${button('close','完成','outline')}
    </div>
    <div class="manualGuide"><span>点空格新增，点课程修改或删除。仅保存在本机，不影响教务选课。</span>
      <b>${courses.length} 条安排</b>${clashes?`<b class="manualError">${clashes} 条时间冲突</b>`:''}
    </div>
    <div class="manualScroll">${timetable(courses,null,'',7,{manual:true,times:times()})}</div>
    <div class="manualBottom">
      <a href="https://jwc.jnu.edu.cn/2021/0831/c6760a645743/page.htm" target="_blank" rel="noreferrer">${campuses[data.campus]}作息 · ${times().length} 节 ↗</a>
      <span role="status">${e(message)}</span>${undo?button('undo','撤销上一步','tiny tone2'):''}
    </div>`
    book.querySelector('.manualScroll').scrollTo(scrollLeft,scrollTop)
  }

  async function save(changes,message,canUndo=true){
    const before=rows()
    const updated=await api('manual',{method:'PUT',headers:headers(),body:JSON.stringify({...data,...changes})})
    data=updated
    undo=canUndo?before:null
    edit.close()
    render(message)
  }
  const saveRows=(items,tip,canUndo)=>save({[data.campus]:items},tip,canUndo)

  function editor(index,day=0,period=1){
    const old=rows()[index], title=old?'编辑课程':'新增课程'
    const row=old||{name:'',teacher:'',room:'',day,start:period,end:period,weeks:'1-16'}
    const [from,to]=clock(row,times())
    const options=(selected,items)=>items.map(([value,text])=>
      `<option value="${value}" ${value===selected?'selected':''}>${text}</option>`).join('')
    const sections=times().map((_,i)=>[i+1,`第 ${i+1} 节`])
    edit.innerHTML=`<form class="stack">
      <div class="row"><h2 id="editTitle">${title}</h2><div class="grow"></div><small>${campuses[data.campus]}校区</small></div>
      <label>课程名称<input name="name" required maxlength="120" placeholder="填写课程名称" value="${e(row.name)}"></label>
      <div class="manualFields">
        <label>教室<input name="room" maxlength="160" value="${e(row.room)}" placeholder="可稍后填写"></label>
        <label>教师<input name="teacher" maxlength="100" value="${e(row.teacher)}" placeholder="选填"></label>
      </div>
      <div class="manualFields">
        <label>星期<select name="day">${options(row.day,seq(7).map(i=>[i,'周'+days[i]]))}</select></label>
        <label>起始节<select name="start">${options(row.start,sections)}</select></label>
        <label>结束节<select name="end">${options(row.end,sections)}</select></label>
      </div>
      <div class="manualFields">
        <label>上课时间<input required type="time" name="from" value="${from}"></label>
        <label>下课时间<input required type="time" name="to" value="${to}"></label>
      </div>
      <small>可直接修改时分，切换节次会恢复对应的校区作息。</small>
      <label>上课周次<input name="weeks" required maxlength="160" value="${e(row.weeks)}" placeholder="例如 1-8,10,12"></label>
      <span role="status">连续周用短横线，单独的周用逗号隔开。</span>
      <div class="row">${old?button('delete','删除课程','bad'):''}<div class="grow"></div>${button('cancel','取消')}
        <button type="submit" class="primary">保存课程</button></div>
    </form>`
    const form=edit.querySelector('form')
    const f=form.elements
    form.onchange=ev=>{
      const key=ev.target.name
      if(key==='start'||key==='end'){
        if(+f.start.value>+f.end.value){
          if(key==='start')f.end.value=f.start.value
          else f.start.value=f.end.value
        }
        f.from.value=times()[f.start.value-1].slice(0,5)
        f.to.value=times()[f.end.value-1].slice(-5)
      }
    }
    form.onsubmit=ev=>{
      ev.preventDefault()
      guard(async()=>{
        const item=Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,v.trim()]))
        if(!item.name)throw Error('请填写课程名称')
        if(item.from>=item.to)throw Error('下课时间应晚于上课时间')
        item.weeks=compactWeeks(weekList(item.weeks.replace(/[，、]/g,',').replace(/\s/g,'')))
        item.day=+item.day
        // Map exact clock edits to the intersecting periods. For a break or an
        // off-hours class keep its nearest grid position and the exact times.
        const hit=times().flatMap((t,i)=>t.slice(0,5)<item.to&&item.from<t.slice(-5)?[i+1]:[])
        const next=times().findIndex(t=>t.slice(0,5)>=item.to)
        item.start=hit[0]??(next<0?times().length:next+1)
        item.end=hit.at(-1)??item.start
        if(item.from===times()[item.start-1].slice(0,5)&&item.to===times()[item.end-1].slice(-5))
          item.from=item.to=''
        const result=[...rows()]
        result[old?index:result.length]=item
        await saveRows(result,'已保存 · '+item.name)
        book.querySelector(`.lesson[data-id="${old?index:result.length-1}"]`)?.scrollIntoView({block:'nearest',inline:'nearest'})
      })
    }
    edit.onclick=ev=>{
      const action=ev.target.closest('[data-edit]')?.dataset.edit
      if(action==='cancel'&&!busy)edit.close()
      if(action==='delete')guard(()=>saveRows(rows().filter((_,i)=>i!==index),'已删除 · '+old.name))
    }
    edit.showModal()
    form.querySelector('input').focus()
  }

  async function guard(action){
    if(busy)return
    busy=true
    const target=edit.open?edit:book
    target.setAttribute('aria-busy','true')
    try{await action()}
    catch(error){tell(error.message,true)}
    finally{
      busy=false
      target.removeAttribute('aria-busy')
      const selector=book.querySelector('#manualScope')
      if(selector)selector.value=isGuest()?'guest':'account'
    }
  }
  book.onchange=ev=>{
    if(ev.target.id==='manualScope')guard(()=>load(ev.target.value==='guest'?'guest':scope))
  }
  book.onclick=ev=>{
    const control=ev.target.closest('[data-edit]')
    if(!control)return
    const {edit:action,id}=control.dataset
    guard(async()=>{
      switch(action){
        case 'close':return closeManual()
        case 'campus':
          if(id!==data.campus)return save({campus:id},'已切换到'+campuses[id]+'校区',false)
          return
        case 'edit':return editor(+id)
        case 'add':return editor(-1,...(id?id.split('-').map(Number):[]))
        case 'undo':if(undo)return saveRows(undo,'已撤销',false);return
        case 'copy':{
          const {next,skipped}=copiedRows(plan,rows(),times())
          const total=next.length-rows().length
          const note=skipped?`，有 ${skipped} 条缺少时间或超出当前校区节次`:''
          if(!total)return tell('没有可新增的课程'+note)
          return saveRows(next,`已复制 ${total} 条安排${note}`)
        }
        case 'png':return png(buildCourses(rows(),times()),campuses[data.campus]+'手动课表',times())
      }
    })
  }
  try{
    await load(scope)
    if(book.isConnected)book.showModal()
  }catch(error){
    if(book.isConnected)closeManual()
    throw error
  }
}
