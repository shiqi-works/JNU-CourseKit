import {prepare,conflict,issues,groupIssues,openingTime,chinaTime,solve,unique,escape as e,periods,campusPeriods,setPeriods} from './scheduler.js'
import {openManual,closeManual} from './manual.js'
import {timetable,ghostMarkup} from './timetable.js'
import {calendar,download,png} from './exporter.js'
import {shell,planner,library,seatLeft,smart,command,radar,stage2Panel,settings,results,diagList,tool,btn,chip} from './views.js'
import {welcome,tourBody,retryProgress} from './welcome.js'

const $=selector=>document.querySelector(selector), dialog=$('dialog')
const ui={q:'',tab:0,cell:'',expanded:new Set(),safe:false,open:false,star:false,
  sort:'default',grouped:true,bundleToggle:new Map(),expandAll:null}
const watch={on:false,count:0,updated:'',error:'',busy:false}
const newRun=()=>({active:false,live:false,armed:false,log:[],steps:{}})
let s,data,all,by,page=0,offset=0,ws,run=newRun(),options,solutions,drag,toastTimer,audio
let auth={connected:false,source:'none',cdp_open:false,clock_synced:false,server_offset_ms:0,rtt_ms:null}
let diag=null
let previewId=null, previewTimer=null, confirmation=null
const pending={items:[],error:'',busy:false}
let intro=null, tourPage=0
const envelope=()=>({fixed:[...s.fixed],credit_limit:s.creditLimit||null,catalog_id:data.catalog_id})

const plan=()=>s.plans[s.active]
const fixed=()=>s.fixed.map(i=>by[i]).filter(Boolean)
const primary=()=>plan().groups.map(g=>by[g[0]]).filter(c=>c && !fixed().some(x=>x.key===c.key))
const list=()=>[...fixed(),...primary()]
const batch=()=>data.batches.find(b=>b.code===s.batch)||data.batches[0]||{}
const registeredWish=id=>by[id]?.batch_type==='01'&&s.registered.some(t=>by[t]?.key===by[id].key&&by[t]?.batch_code===by[id].batch_code)
const activeGroups=()=>plan().groups.filter(g=>by[g[0]]&&!fixed().some(c=>c.key===by[g[0]].key)&&!g.some(registeredWish))
const nextOpening=()=>run.active?run.begin:openingTime(activeGroups(),by,data.batches)
const checkGroups=groups=>groupIssues(groups.map(g=>g.map(id=>by[id])),fixed(),s.creditLimit)
const online=()=>ws?.readyState===1
const stageTarget=()=>auth.managed_edge&&auth.connected&&data&&!data.demo&&auth.stage2?.class_id?auth.stage2:null
const bellCampus=()=>Object.keys(campusPeriods).find(k=>campusPeriods[k].join()===periods.join())
const context=()=>({s,data,all,by,page,ui,list:list(),plan:plan(),run,online:online(),offset,batch:batch(),opening:nextOpening(),problems:checkGroups(activeGroups()),watch,auth,diag,pending,stage2:stageTarget(),bellCampus:bellCampus()})
const toggle=(a,k)=>a.includes(k)?a.filter(x=>x!==k):[...a,k]
const icons=()=>window.lucide?.createIcons()
const effectiveOffsetMs=()=>auth?.clock_synced?(offset+(auth.server_offset_ms||0)):offset
const time=()=>new Date(Date.now()+effectiveOffsetMs()).toLocaleTimeString('zh-CN',{hour12:false})

function notify(text) {
  const box=$('#toast')
  if(dialog.open)dialog.append(box)
  else document.body.append(box)
  box.textContent=text
  clearTimeout(toastTimer)
  toastTimer=setTimeout(()=>box.textContent='',3600)
}
async function api(url,opts) {
  const r=await fetch('/api/'+url,opts)
  if(!r.ok) {
    const txt=await r.text().catch(()=>'')
    throw Error(txt||('本地服务请求失败 '+r.status))
  }
  return r.json()
}
const postApi=(url,body={})=>api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})

// Only the service follows school rounds. The UI reads local status and can
// explicitly arm or stop one versioned target, never submit on a timer.
let stageConfirmation=null,stageSaving=false,stageReading=false,stageReload=false
let stageReadId=0
function updateStage(result) {
  if(!result?.ok||!Object.hasOwn(result,'stage2'))throw Error('自动补选状态暂时无法核对')
  if(JSON.stringify(auth.stage2)===JSON.stringify(result.stage2))return
  auth.stage2=result.stage2
  const card=$('#stage2Card')
  if(!card)return
  const target=stageTarget()
  card.hidden=!target
  card.innerHTML=stage2Panel(target,page!==2)
}

async function refreshStage(afterSync=false){
  if(leaving||stageSaving||!online())return
  if(stageReload){
    await writes
    if(leaving||dirty||run.active||intro?.busy||stageSaving||dialog.open||
      document.querySelectorAll('dialog[open]').length||document.activeElement?.matches('input[data-bind],textarea,[contenteditable]'))return
    stageReload=false
    return location.reload()
  }
  if(intro||!auth.connected||!auth.managed_edge||!data||data.demo)return
  if(!afterSync&&(stageReading||![1,2].includes(page)||(!stageTarget()&&!s.registered.length)))return
  const session=auth,previous=auth.stage2,readId=++stageReadId
  stageReading=true
  try {
    const res=await api('stage2',{signal:AbortSignal.timeout(6000)})
    if(readId===stageReadId&&!leaving&&!stageSaving&&auth===session&&auth.stage2===previous&&!intro)updateStage(res)
  } catch {
    if(readId===stageReadId&&previous&&auth===session&&auth.stage2===previous&&!intro&&!stageSaving)
      updateStage({ok:true,stage2:{...previous,stale:true,can_enable:false,detail:'暂时无法更新状态，请检查工作台连接。'}})
  } finally {if(readId===stageReadId)stageReading=false}
}

async function syncStageAfterSave(){
  if(!auth.managed_edge||intro||!data||data.demo)return
  const session=auth,model=s
  await writes
  if(!dirty&&!leaving&&!intro&&session===auth&&model===s)await refreshStage(true)
}

function confirmStage(id){
  const t=stageTarget()
  if(!t||id!==t.class_id||t.enabled||!t.can_enable||!t.revision||stageSaving)return
  if(run.active)return notify('请先结束当前任务')
  stageConfirmation={session:auth,id,revision:t.revision}
  show('确认启用第二阶段自动补选',`<div class="stack">
    <strong>${e(t.course_name)} · ${e(t.teacher)}</strong>
    <p>课程号 ${e(t.course_number)} · 班号 ${e(id)}<br>${e(t.opens_at)} 至 ${e(t.ends_at)}（北京时间）</p>
    <p>只有学校明确落选、未选同课且没有冲突时，才会在有余量并通过资格核验后自动提交本班申请，无需再次确认。</p>
    <p>已选中就停止。结果不明时不重发，不退课，不换班。请保持电脑唤醒、工作台打开和网络连接。</p>
    <div class="flow">${btn('close','取消','','tone5')}${btn('stage2Confirm','确认启用',id,'primary')}</div>
  </div>`)
}

async function changeStage(id,enabled){
  const session=auth,t=stageTarget(),checked=stageConfirmation
  stageConfirmation=null
  if(enabled){
    if(!checked||!dialog.open)return
    dialog.close()
    if(checked.session!==session||checked.id!==id||checked.revision!==t?.revision||!t?.can_enable||run.active)
      return notify('任务或登录状态已变化，请重新核对')
  }
  if(!t||id!==t.class_id||!t.revision||t.enabled===enabled||stageSaving||!online())return
  stageSaving=true
  try {
    const res=await postApi('stage2',{enabled,class_id:id,revision:t.revision})
    if(auth!==session||leaving||intro)return
    updateStage(res)
    notify(res.stage2?.enabled?'第二阶段自动补选已启用':'自动补选已停止，请核对任务状态')
  } finally {stageSaving=false}
}

function edgeMessage(message){
  return new Promise(resolve=>{
    if(!window.chrome?.runtime?.sendMessage)return resolve(null)
    const timer=setTimeout(()=>resolve(null),message.type==='coursekit-status'?2500:22000)
    try{
      chrome.runtime.sendMessage(auth.extension_id,message,result=>{
        clearTimeout(timer)
        resolve(chrome.runtime.lastError?null:result)
      })
    }catch{clearTimeout(timer);resolve(null)}
  })
}
function setupEdge(){
  show('连接扩展以核验账号（可选）',`<div class="stack">
    <p>直接打开官网、识别登录页面均无需扩展。只有核验本人账号和读取课程时才需要连接。</p>
    <ol><li>点击下方「打开扩展文件夹」，记下这个文件夹的位置。</li>
    <li>在 Edge 地址栏打开 <b>edge://extensions</b>，打开「开发人员模式」。</li>
    <li>点「加载解压缩的扩展」，选择整个 <b>EdgeExtension-1.3.0</b> 文件夹，回来点「已安装，连接学校」。</li></ol>
    <small>扩展需要 Edge 代理权限。只将暨大域名送往本机直连服务，不会修改 Windows 或 VPN 设置。可在扩展图标中随时关闭直连。</small>
    <div class="flow">${btn('edgeFolder','打开扩展文件夹','','tone0')}${btn('edgeConnect','已安装，连接学校','','primary')}</div>
  </div>`)
}
async function linkEdge(){
  const ext=await edgeMessage({type:'coursekit-status'})
  if(!ext?.version)throw Error('未检测到选课助手扩展。请在当前 Edge 个人资料中启用扩展，或直接打开学校登录页。')
  const data=await postApi('edge/prepare')
  const reply=await edgeMessage({type:'coursekit-connect',nonce:data.nonce})
  if(!reply?.ok)throw Error(reply?.error||'未能连接 Edge 扩展，请检查扩展是否已启用。')
  localStorage.setItem('coursekit-edge','1')
  return {ok:true,auth:await api('auth/status')}
}

let writes=Promise.resolve(),dirty=false
function save() {
  s.scope_id=data.scope_id
  const body=JSON.stringify(s)
  dirty=true
  writes=writes.then(()=>api('state',{method:'PUT',headers:{'Content-Type':'application/json'},body}))
    .then(()=>{if(body===JSON.stringify(s))dirty=false})
    .catch(()=>notify('保存失败，请检查本地服务并导出备份'))
}
window.addEventListener('beforeunload',ev=>{if(dirty){ev.preventDefault();ev.returnValue=true}})

async function sync() {
  const start=Date.now()
  const res=await api('clock')
  offset=Math.round(res.now-(Date.now()+start)/2)
  if(res.clock_synced) {
    auth.clock_synced=true
    auth.server_offset_ms=res.server_offset_ms
    auth.rtt_ms=res.rtt_ms
  }
}

async function refreshAuth() {
  if(run.active)return notify('任务运行中，请结束后再验证登录')
  notify('正在核对学校标签页的登录状态…')
  watch.on=false
  clearTimeout(watch.timer)
  const old=auth
  auth=await postApi('auth/refresh')
  if(!auth.connected||auth.student_code!==old.student_code||auth.campus!==old.campus){
    return lockPlanner()
  }
  await sync()
  await refreshPending()
  render()
  notify(auth.connected?'已验证登录，请从教务刷新本学期课程目录':auth.error||'请在学校标签页完成登录并进入选课页')
}

function rememberResults(verified=[],registered=[],replace=false,unresolved=null) {
  // Only an authoritative full sync can resolve previously ambiguous official
  // entries. An unrelated pending-list refresh must not lift the block.
  if(unresolved!==null&&!Array.isArray(unresolved))throw Error('无法核实班号清单，保留原有记录')
  s.unresolved=unique([...(replace&&Array.isArray(unresolved)?[]:s.unresolved),...(unresolved||[]).map(id=>String(id||'班号不明'))])
  const unknown=new Set(s.unresolved)
  const confirmed=verified.map(String).filter(id=>!unknown.has(id))
  const wishes=registered.map(String).filter(id=>!unknown.has(id)&&!confirmed.includes(id))
  const unsettled=new Set([...s.unresolved,...pending.items.map(row=>String(row.cid))])
  const ids=unique([...(replace?[]:s.fixed),...confirmed]).filter(id=>!unsettled.has(id)&&!wishes.includes(id))
  s.fixed=ids.filter(id=>Object.hasOwn(data.courses,id))
  s.missingFixed=unique([...(replace?[]:s.missingFixed),...ids.filter(id=>!Object.hasOwn(data.courses,id))])
  s.registered=unique([...(replace?[]:s.registered),...wishes]).filter(id=>!unsettled.has(id)&&!ids.includes(id))
  for(const step of Object.values(run.steps)) {
    if(!run.live)continue
    if(unknown.has(step.cid))step.phase='需人工核对'
    else if(unsettled.has(step.cid))step.phase='待核验'
    else if(confirmed.includes(step.cid))step.phase='已核实选中'
    else if(wishes.includes(step.cid))step.phase='志愿已登记'
  }
}

function applyOfficialResults(res) {
  if(!res?.ok||!Array.isArray(res.class_ids)||!Array.isArray(res.wish_ids))
    throw Error('暂时无法核对官方已选与志愿，保留已有记录')
  if(Array.isArray(res.pending_items))pending.items=res.pending_items
  rememberResults(res.class_ids,res.wish_ids,true,res.unresolved_ids)
  // School ranks are evidence of registration, separate from editable preferences.
  s.registeredRanks=Object.fromEntries((res.items||[]).filter(row=>row.batch_type==='01'&&
    s.registered.includes(row.class_id)&&['1','2','3'].includes(row.wish)).map(row=>[row.class_id,row.wish]))
}

async function refreshPending(recheck=false,releaseId=null) {
  if(pending.busy)return
  pending.busy=true
  try {
    const res=releaseId?await postApi('release',{cid:releaseId,confirmed:true}):recheck?await postApi('reconcile'):await api('pending')
    if(!Array.isArray(res.items)) throw Error('待核验记录格式异常')
    pending.items=res.items
    pending.error=res.error||''
    if(!data.demo && (res.items.length||res.verified?.length||res.wishes?.length||res.unresolved_ids?.length)) {
      rememberResults(res.verified,res.wishes,false,res.unresolved_ids)
      save()
      if(recheck||releaseId)await syncStageAfterSave()
    }
    if(releaseId&&!res.error)for(const step of Object.values(run.steps)){
      if(step.cid===releaseId&&step.phase==='待核验')step.phase='已手动解除'
    }
    if(releaseId)notify(res.error||'已解除待核验标记，没有进行选课')
    else if(recheck)notify(res.error||`复查完成，尚有 ${res.items.length} 个教学班待核验`)
  } catch(error) {
    pending.error='待核验列表读取失败，请重新检查。'+error.message
    if(recheck||releaseId)notify(pending.error)
  } finally {
    pending.busy=false
  }
}

function tick() {
  if(!s)return
  const eff=effectiveOffsetMs()
  if($('#clock')) {
    const tag=auth?.clock_synced?`${(auth.server_offset_ms/1000)>=0?'+':''}${(auth.server_offset_ms/1000).toFixed(2)}s`:`${offset>=0?'+':''}${offset}ms`
    $('#clock').textContent=`${time()} (${tag})`
  }
  if(!$('#countdown')&&!run.armed)return
  if(data.demo) {
    if($('#countdown'))$('#countdown').textContent='离线彩排'
    return
  }
  const target=nextOpening()
  if(!run.active&&run.live&&!target){
    if($('#countdown'))$('#countdown').textContent='本轮已结束'
    return
  }
  const ms=Math.max(0,chinaTime(target)-Date.now()-eff)
  if($('#countdown'))$('#countdown').textContent=!Number.isFinite(ms)?'时间待核':ms===0?'已到开始时间':
    [Math.floor(ms/3600000),Math.floor(ms/60000)%60,Math.floor(ms/1000)%60]
      .map(n=>String(n).padStart(2,'0')).join(':')+'.'+String(ms%1000).padStart(3,'0')
  if(run.armed && !run.live && ms===0) {run.armed=false;sendRehearse()}
}

let leaving=false,reconnectTimer
window.addEventListener('pagehide',()=>{
  leaving=true
  clearTimeout(reconnectTimer)
  if(ws&&ws.readyState<2)ws.close(1000,'page closed')
})
window.addEventListener('pageshow',ev=>{
  if(ev.persisted)location.reload()
})
function connect() {
  if(leaving)return
  ws=new WebSocket(`ws://${location.host}/ws`)
  ws.onopen=async()=>{
    if(intro?.disconnected)return location.reload()
    if(intro&&autoScanPending(auth))return advanceIntro('welcomeScan')
    if(intro&&auth.restore==='available')return advanceIntro('welcomeRestore')
    if(intro&&auth.everyday_edge&&!auth.cdp_open&&!auth.connected&&
      localStorage.getItem('coursekit-edge')==='1'&&!intro.busy){
      const state=await edgeMessage({type:'coursekit-status'})
      if(state?.allowRestore&&intro&&!intro.busy&&!state.connected)return advanceIntro('welcomeRestore')
    }
    if(!intro){await refreshPending();render()}
  }
  ws.onclose=()=>{
    if(leaving)return
    if(run.active)run.log.unshift('WebSocket 连接断开，任务已停止')
    run.active=run.armed=false
    if(!intro)lockPlanner()
    intro.disconnected=true
    intro.error='工作台连接已中断。请保持启动窗口打开，连接恢复后会自动重新加载。'
    render()
    reconnectTimer=setTimeout(connect,2500)
  }
  ws.onmessage=ev=>{
    const m=JSON.parse(ev.data)
    if(m.type==='stage2_refresh'){
      stageReload=true
      return refreshStage()
    }
    if(m.type==='step'||m.phase==='checking'){
      run.armed=false
      run.checking=m.phase==='checking'
    }
    if(m.type==='step') {
      run.steps[m.group]=m
      run.log.unshift(`${time()}  ${m.cid}  P${m.rank} ${m.phase}${m.detail?' · '+m.detail:''}`)
    } else if(m.type==='log') {
      run.log.unshift(`${time()}  ${m.text}`)
    } else if(m.type==='verified') {
      const waiting=(m.pending_ids||[]).map(String)
      pending.items=pending.items.filter(p=>!(m.class_ids||[]).includes(p.cid)&&!(m.wish_ids||[]).includes(p.cid))
      for(const cid of waiting)if(!pending.items.some(p=>p.cid===cid))
        pending.items.push({cid,name:by[cid]?.name,reason:'请复查教务结果'})
      rememberResults(m.class_ids,m.wish_ids,false,m.unresolved_ids)
      save()
      void syncStageAfterSave()
      run.log.unshift(`${time()}  已选 ${m.class_ids?.length||0} 班 · 已登记志愿 ${m.wish_ids?.length||0} 班 · 待核验 ${waiting.length} 班`)
    } else {
      run.active=run.armed=false
      run.log.unshift(`${time()}  `+(m.type==='done'?`${m.live?'实操':'彩排'}结束 · ${m.ms} ms`:m.message||'任务已停止'))
      if(m.type==='error') notify(m.message||'执行出错')
      if(run.live)refreshPending().then(()=>render())
    }
    run.log.splice(160)
    if(page===1)render()
  }
}

function sendRehearse() {
  if(!online()){run.active=false;return notify('本地服务离线')}
  ws.send(JSON.stringify({type:'rehearse',dry_run:true,groups:run.groups,delay:s.delay,...run.envelope}))
}

function reservedForStage(id) {
  const target=stageTarget()
  return target&&(target.enabled||['pending','selected'].includes(target.phase))&&
    (target.class_id===id||target.course_number&&target.course_number===by[id]?.course_number)
}

function prepareGroups(mode,singleId=null) {
  const isGeneral=id=>by[id]?.batch_type==='01'
  let groups=singleId?[[singleId]]:activeGroups().map(g=>[...g])
  if(mode==='generalRun'||mode==='liveGeneral')groups=groups.filter(g=>isGeneral(g[0]))
  if(mode.startsWith('live')&&groups.some(g=>g.some(reservedForStage))){
    groups=groups.filter(g=>!g.some(reservedForStage))
    notify('已跳过第二阶段自动补选的同一门课，请在余量页查看状态')
    if(!groups.length)return null
  }
  if(!groups.length){notify('当前没有可提交的课程');return null}
  if(checkGroups(groups).length){review(groups);return null}
  if(groups.flat().some(id=>!Object.hasOwn(data.courses,id))){
    notify('导入目录只用于排课，请在教务目录中确认目标教学班');return null
  }
  if(s.defer)groups.sort((a,b)=>Number(isGeneral(a[0]))-Number(isGeneral(b[0])))
  return groups
}

function startDry(mode) {
  if(run.active)return notify('已有任务正在运行')
  if(!online())return notify('本地服务离线')
  const groups=prepareGroups(mode)
  if(!groups)return
  const begin=openingTime(groups,by,data.batches)
  if(mode==='arm'&&!begin)return notify('请核对批次开放时间')
  run={...newRun(),groups,active:true,live:false,armed:mode==='arm',begin,envelope:envelope()}
  run.log.push(time()+(run.armed?'  倒计时待命 · 离线彩排':'  开始离线彩排'))
  if(!run.armed)sendRehearse()
  page=1
  render()
}

function maySubmit() {
  if(data.demo)throw Error('当前为离线示例，请登录并更新教务目录后再选课')
  if(run.active)throw Error('已有任务正在运行，请先停止')
  if(!online())throw Error('本地服务离线')
  if(!auth.connected){openConnectionModal();throw Error('请先手动登录并验证会话')}
  if(!data.catalog_id||data.complete===false)throw Error('目录标识缺失，请刷新教务目录')
  if(s.unresolved.length)throw Error('请在官网核对未能匹配的班号，更新目录后重新同步已选')
  if(s.missingFixed.length)throw Error('有已选班不在目录中，请补全目录并重新同步已选')
  if(pending.busy||pending.error||pending.items.length)throw Error('请先在指挥室复查待核验记录')
}

function askConfirmLive(mode,singleId=null) {
  maySubmit()
  if(singleId&&(watch.error||!(seatLeft(by[singleId])>0)))throw Error('请重新探测余量后核对提交')
  const groups=prepareGroups(mode,singleId)
  if(!groups)return
  if(groups.flat().some(registeredWish))
    throw Error('队列中已有登记志愿，请核对后移除该班，避免重复申请')
  const begin=openingTime(groups,by,data.batches)
  if(!begin||!Number.isFinite(chinaTime(begin)))throw Error('有课程缺少批次开放时间，请更新目录')
  const scheduled=mode==='liveArm'
  const future=chinaTime(begin)>Date.now()+effectiveOffsetMs()
  if(!scheduled&&future)throw Error('批次还未开放。请点「确认后定时提交」提前待命。')
  const courses=groups.flat().map(id=>by[id])
  const needsCheck=c=>['0',false,'',null,undefined].includes(c.can_select)
  const deferred=courses.some(needsCheck)
  const ambiguous=courses.find(c=>c.variants?.length||![false,'0'].includes(c.is_conflict)||
    c.review_reasons?.some(reason=>!(needsCheck(c)&&reason==='缺少可选标记')))
  if(ambiguous){detail(ambiguous);throw Error('请核对教学班信息和官方冲突标记')}
  if(deferred){
    if(!scheduled||!future)throw Error('目录尚未明确允许选课。请更新教务目录，核对资格后再提交。')
    if(courses.some(c=>chinaTime(openingTime([[c.id]],by,data.batches))!==chinaTime(begin)))
      throw Error('待复核的队列中，所有主备班必须同时开放。请分开安排。')
  }
  const timing=deferred?`${e(begin)} 开放。届时先向学校复核登录和全部主备班。资格仍不明确、信息变化或查询失败，整队都不会提交。`:
    scheduled&&future?`最早批次从 ${e(begin)} 开放，届时只处理已开放的批次。请单独安排更晚开放的课程。`:
    '确认后仅提交当前已开放的批次。未开放的课程需要单独安排。'
  confirmation={mode,groups,begin,envelope:envelope(),student:auth.student_code,wishes:{...s.wishes}}
  show(scheduled?'确认定时选课':'确认提交选课',`<div class="stack">
    <p>${timing}</p>
    ${scheduled&&future?'<small>保持电脑唤醒和工作台在线。可随时停止待命，刷新或关闭工作台会取消等待。</small>':''}
    <div class="flow">
      ${chip(e(`本人账号 ${auth.student_name||''} (${auth.student_code||''})`),0)}
      ${chip(`共 ${groups.length} 组`,2)}
      ${chip(s.creditLimit?`学分上限 ${s.creditLimit}`:'未设上限，请自行核对可选学分',s.creditLimit?1:4)}
    </div>
    <div class="confirmation">${groups.map(g=>g.map((id,i)=>{
      const c=by[id]
      return `<div>P${i+1} · ${e(c.name)} · ${e(c.teacher)} · 班号 ${e(id)}${c.test_class_id?' · 实验班 '+e(c.test_class_id):''} ${c.batch_type==='01'?' · 志愿 '+e(s.wishes[id]||1):''} ${needsCheck(c)?chip('开选后复核资格',1):''}<small>${e(c.short)} · ${e(c.batch_name||c.batch_code)} · ${e(openingTime([[id]],by,data.batches))}</small></div>`
    }).join('')).join('<hr>')}</div>
    <small>将提交真实选课申请。请核对所有主备班、志愿顺序及本人学分额度。志愿登记后仍需等待学校筛选。</small>
    <div class="flow">${btn('close','取消','','tone5')}${btn('confirmLive',scheduled?'确认定时提交':'确认立即提交','','primary')}</div>
  </div>`)
}

function executeLive({mode,groups,begin,envelope:checked,student,wishes}) {
  maySubmit()
  if(groups.flat().some(reservedForStage))throw Error('自动补选状态已变化，请重新核对')
  if(mode==='liveSingle'&&(watch.error||!(seatLeft(by[groups[0][0]])>0)))throw Error('当前余量已失效，请重新探测')
  if(student!==auth.student_code||JSON.stringify(checked)!==JSON.stringify(envelope())||checkGroups(groups).length)
    throw Error('课程或登录信息已变动，请重新核对')
  const modeMap={liveArm:'live_arm',liveNow:'live_now',liveGeneral:'live_general',liveSingle:'live_single'}
  run={...newRun(),groups,active:true,live:true,armed:mode==='liveArm',begin}
  run.log.push(`${time()}  ${run.armed?'已确认定时选课':'已确认提交'} · ${groups.length} 组`)
  ws.send(JSON.stringify({type:'snatch',confirm_live:true,groups,wishes,...checked,
    options:{mode:modeMap[mode],begin_time:begin}}))
  page=1
  render()
}

function indexCourses() {
  all=Object.values({...s.extra,...data.courses}).map(prepare)
  by=Object.fromEntries(all.map(c=>[c.id,c]))
}
function initial() {
  const groups=new Map()
  for(const id of data.reference||[]) {
    const c=data.courses[id]
    if(!c)continue
    if(!groups.has(c.course_number))groups.set(c.course_number,[])
    groups.get(c.course_number).push(id)
  }
  return {version:1,plans:[{name:'我的方案',groups:[...groups.values()].map(a=>a.slice(0,3))}],active:0,
    seed:0,theme:0,density:0,batch:(data.batches.find(b=>b.type_code==='02')||data.batches[0])?.code||'',
    stars:[],banned:[],notes:{},fixed:[],wishes:{},extra:{},history:[],radar:[],interval:30,
    delay:350,notify:false,sound:true,defer:true,
    creditLimit:null,registered:[],missingFixed:[],unresolved:[],recovery:null,demo:!!data.demo,
    browser:data.browsers[0]||'',monday:''}
}
function validate(p) {
  if(typeof p?.name!=='string'|| !Array.isArray(p.groups) || p.groups.length>100)throw Error('方案格式不正确')
  const keys=new Set()
  for(const g of p.groups) {
    if(!Array.isArray(g)||!g.length||g.length>3||unique(g).length!==g.length||
      !g.every(id=>typeof id==='string'&&Object.hasOwn(by,id)&&by[id].key===by[g[0]].key)||
      keys.has(by[g[0]].key)) throw Error('方案含未知或重复教学班，请先核对课程目录')
    keys.add(by[g[0]].key)
  }
}
function isolateStaleState() {
  // A missing P1 must never silently promote P2. Quarantine whole plans and
  // preserve valid ones. An invalid active plan is replaced by an empty one.
  const active=plan(),bad=[]
  const valid=s.plans.filter(p=>{
    try{validate(p);return true}catch{bad.push(p);return false}
  })
  const missingFixed=s.fixed.filter(id=>!Object.hasOwn(data.courses,id))
  const missingRadar=s.radar.filter(id=>!Object.hasOwn(by,id))
  const missingWishes=s.registered.filter(id=>!Object.hasOwn(data.courses,id))
  if(!bad.length&&!missingFixed.length&&!missingRadar.length&&!missingWishes.length)return false
  const old=s.recovery||{plans:[],fixed:[],radar:[],registered:[]}
  s.recovery={
    plans:[...old.plans,...bad],
    fixed:unique([...old.fixed,...missingFixed]),
    radar:unique([...old.radar,...missingRadar]),
    registered:unique([...old.registered,...missingWishes])
  }
  s.plans=valid
  s.active=valid.indexOf(active)
  if(s.active<0)s.active=s.plans.push({name:'待重新核对',groups:[]})-1
  s.fixed=s.fixed.filter(id=>!missingFixed.includes(id))
  s.missingFixed=unique([...s.missingFixed,...missingFixed])
  s.radar=s.radar.filter(id=>!missingRadar.includes(id))
  s.registered=s.registered.filter(id=>!missingWishes.includes(id))
  s.unresolved=unique([...s.unresolved,...missingWishes])
  run=newRun()
  return true
}

function showRecovery() {
  const r=s.recovery
  if(!r)return
  show('目录已变化，部分记录已隔离',`<div class="stack">
    <p>原方案中有教学班在新目录里找不到。受影响的整套方案已暂停使用，备选班不会自动变成首选。</p>
    ${r.plans.map((p,i)=>btn('exportRecovery',`导出原方案 · ${e(p.name)}`,i,'tone0')).join('')}
    ${r.fixed.length?`<small>原固定班号 ${r.fixed.map(e).join('、')}</small>`:''}
    ${r.registered.length?`<small>原志愿班号 ${r.registered.map(e).join('、')}</small>`:''}
    ${r.radar.length?`<small>原余量提醒班号 ${r.radar.map(e).join('、')}</small>`:''}
    <p>请先更新教务目录，再同步已选与志愿。核对班号后，在设置页导入导出的原方案，重新添加余量提醒。</p>
    <small>从工作台更新目录前，旧方案会备份到本地数据目录中的 workbench_state_${e(data.scope_id)}_previous.json 或其带版本号的副本。</small>
    <div class="flow">${btn('close','先查看工作台','','tone0')}${btn('openCloudScan','更新教务目录','','primary')}</div>
  </div>`)
}

function render(animatePage=false) {
  if(intro){
    document.body.className='welcoming'
    $('header').innerHTML='<h1><i data-lucide="graduation-cap"></i>暨大选课助手</h1><div class="grow"></div><small>'+
      (auth.connected?'已验证本人账号':auth.page_state==='signed_in'?'已识别学校登录 · 账号未核验':'尚未验证账号')+'</small>'
    $('nav').innerHTML=''
    $('main').innerHTML=welcome(auth,intro)
    icons()
    return
  }
  const scrolls=[...document.querySelectorAll('main .scroll')].map(el=>el.scrollTop)
  document.body.className=`seed${s.seed} ${s.theme===1||s.theme===2&&dark.matches?'dark':''} ${s.density?'comfort':''}`
  const ctx=context()
  shell(ctx)
  $('main').innerHTML=[planner,command,radar,settings][page](ctx)
  if(!animatePage) $('main').firstElementChild?.classList.remove('pageEnter')
  if(!page)grid()
  icons()
  tick()
  document.querySelectorAll('main .scroll').forEach((el,i)=>el.scrollTop=scrolls[i]||0)
}
function commit(reset=false) {
  if(reset&&!run.active)run=newRun()
  save()
  render()
}
function grid(forceDays=0,extraPeriod=false) {
  if(!$('#grid'))return
  previewId=null
  clearTimeout(previewTimer)
  const courses=list()
  const times=extraPeriod&&periods.length===12?[...periods,'核对校区']:periods
  $('#grid').innerHTML=timetable(courses,null,ui.cell,forceDays,{times})
  for(const el of document.querySelectorAll('#grid .lesson')) {
    if(s.fixed.includes(el.dataset.id))el.classList.add('locked')
  }
  const hint=$('#hint')
  if(hint){hint.className='';hint.textContent=''}
}

function applyPreview(ghost) {
  const sched=$('#grid .schedule')
  const hint=$('#hint')
  if(!sched||!hint)return
  const nextId=ghost?ghost.id:null
  if(nextId===previewId)return

  const curDays=Number(sched.dataset.days||5)
  const courses=list()
  const baseNeeds7=courses.some(c=>c.slots.some(sl=>sl.day>=5))
  const ghostNeeds7=ghost?.slots?.some(sl=>sl.day>=5)
  const daysNeeded=baseNeeds7||ghostNeeds7?7:5
  const extra=periods.length===12&&[...courses,ghost].some(c=>c?.slots.some(sl=>sl.end===13))
  if(curDays!==daysNeeded||Number(sched.dataset.periods)!==(extra?13:periods.length)){
    grid(daysNeeded,extra)
    return ghost?applyPreview(ghost):undefined
  }

  previewId=nextId
  const layer=sched.querySelector('.previewLayer')
  if(!layer)return

  for(const old of layer.querySelectorAll('.ghost:not(.ghost-exit)')) {
    old.classList.remove('ghost-enter')
    old.classList.add('ghost-exit')
    setTimeout(()=>old.remove(),210)
  }

  sched.classList.toggle('previewing',Boolean(ghost))
  for(const el of sched.querySelectorAll('.lesson:not(.ghost)')) {
    el.classList.remove('selfFocus','replacing','clashFocus')
  }

  if(!ghost) {
    hint.classList.remove('show','isBad','isInfo')
    return
  }

  if(courses.some(c=>c.id===ghost.id)) {
    for(const el of sched.querySelectorAll(`.lesson[data-id="${CSS.escape(ghost.id)}"]`)) el.classList.add('selfFocus')
    hint.textContent=`已在课表中 · ${ghost.name} (${ghost.teacher} · ${ghost.short||'时间待核'})`
    hint.className='show isInfo'
    return
  }

  const isLockedCourse=fixed().some(c=>c.key===ghost.key)
  const sameCourse=isLockedCourse?null:courses.find(c=>c.key===ghost.key)
  const checkAgainst=sameCourse?courses.filter(c=>c.key!==ghost.key):courses
  const clashes=checkAgainst.filter(c=>conflict(c,ghost))

  if(sameCourse) {
    for(const el of sched.querySelectorAll(`.lesson[data-id="${CSS.escape(sameCourse.id)}"]`)) el.classList.add('replacing')
  }
  for(const hit of clashes) {
    for(const el of sched.querySelectorAll(`.lesson[data-id="${CSS.escape(hit.id)}"]`)) el.classList.add('clashFocus')
  }

  const html=ghostMarkup(ghost,clashes,Boolean(sameCourse))
  if(html) layer.insertAdjacentHTML('beforeend',html)

  if(clashes.length) {
    const msgs=clashes.map(c=>`${conflict(c,ghost)}：${c.name} (${c.teacher})`)
    hint.textContent=`⚠ ${msgs.join(' / ')}`
    hint.className='show isBad'
  } else if(sameCourse) {
    hint.textContent=`替换预览 · ${ghost.name}：${sameCourse.teacher} (${sameCourse.short})  →  ${ghost.teacher} (${ghost.short||'时间待核'})`
    hint.className='show isInfo'
  } else {
    hint.textContent=`新增预览 · ${ghost.name} (${ghost.teacher} · ${ghost.short||'时间待核'})`
    hint.className='show isInfo'
  }
}

function schedulePreview(ghost) {
  clearTimeout(previewTimer)
  if(ghost) previewTimer=setTimeout(()=>applyPreview(ghost),previewId?20:35)
  else previewTimer=setTimeout(()=>applyPreview(null),75)
}

function show(title,body,wide=false) {
  const toast=$('#toast')
  document.body.append(toast)
  dialog.className=wide?'wide':''
  dialog.innerHTML=`<div class="row dialogTitle"><h2>${title}</h2><div class="grow"></div>${tool('close','x','关闭')}</div>${body}`
  if(!dialog.open)dialog.showModal()
  icons()
}

function openConnectionModal() {
  show('本人登录与课程目录',`<div class="stack">
    <div class="flow">
      ${chip(auth.connected?e(`已验证 · ${auth.student_name||''} (${auth.student_code||''})`):'尚未验证会话',auth.connected?0:1)}
      ${data.demo?chip('示例课程仅供排课和彩排',4):''}
    </div>
    ${auth.error?`<small class="bad">${e(auth.error)}</small>`:''}
    <p>${auth.managed_edge?'独立 Edge 默认在后台运行。学校要求登录时会自动显示窗口。手动打开学校窗口后，助手将重新核验账号。':'请保留学校选课标签页。工作台通过浏览器核验本人账号，再读取课程目录。'}</p>
    <div class="flow">
      ${btn('launchCdp',auth.managed_edge?'打开学校窗口':'打开登录浏览器','','primary')}
      ${btn('refreshCdp','验证本人会话','','tone0')}
      ${btn('openCloudScan','更新教务目录','','tone3')}
    </div>
  </div>`)
}

function openCloudScanModal() {
  if(!auth.connected)return openConnectionModal()
  show('更新教务课程目录',`<div class="stack">
    <small>使用当前认证状态直连 jwxk.jnu.edu.cn 实时拉取课程与余量，自动更新本地目录（不触发任何选课/退课接口）。</small>
    <div class="flow">
      ${btn('scanNormal','抓常规全部批次（方案内/推荐/通选）','','primary')}
      ${btn('syncSelected','同步官方已选课表','','tone0')}
    </div>
    <hr>
    <label>按关键字云端搜全校课 (QXKC，如 体育 / Python / 艺术)</label>
    <div class="row">
      <input id="scanKeyword" class="grow" placeholder="输入关键字，如：体育">
      ${btn('scanKeyword','云端搜课并合并','','tone2')}
    </div>
  </div>`)
}

async function runDiagnostics(openModal=false) {
  if(!auth.connected)return openConnectionModal()
  notify('正在检查网络及教务连接…')
  const res=await postApi('diagnostics',{})
  diag={...res,open:true}
  if(res.auth) auth=res.auth
  if(!auth.connected)return lockPlanner()
  await sync()
  render()
  if(openModal || page!==1) {
    show(`网络全面自检 (${res.checked_at}) · ${res.all_ok?'全部通过 ✓':'存在提醒项'}`,
      `<div class="stack">${diagList(diag)}
        <div class="flow">
          ${!auth.connected?btn('launchCdp','打开登录浏览器','','primary'):''}
          ${btn('refreshCdp','验证本人会话','','tone0')}
          ${btn('runDiag','重新自检','','tone2')}
        </div></div>`,true)
  } else {
    notify(res.all_ok?'检查完成':'自检完成，请查看下方诊断明细')
  }
}

function detail(c) {
  const star=(k,name)=>btn('star',(s.stars.includes(k)?'★ ':'☆ ')+name,k,'tone1')
  show(e(c.name),`<div class="stack details">
    <div class="flow">${chip(e(c.teacher))}${chip(c.credits+' 学分',1)}${chip(e(c.nature),2)}${chip(e(c.teaching_class_type),3)}</div>
    <small>课号 ${e(c.key)} · 教学班 ${c.id}</small><div>${e(c.time_place)}</div>
    <div>考试 ${e(c.examText||'未提供')}</div><small>${e(c.batch_name)} · ${e(c.batch_type)}<br>${e(c.batch_code)}</small>
    ${c.eligibility_source==='canchoose'&&c.can_select==='1'?chip('官网资格检查通过，提交前会复核',0):''}
    ${c.can_select==='0'?chip(c.eligibility_source==='conflict'?'官网标记时间冲突':c.eligibility_source==='canchoose'?'官网检查未通过':'当前不可选，请核对已选记录或选课条件。',4):''}
    ${c.test_class_id?chip('实验班 '+e(c.test_class_id),1):''}
    ${c.has_test&&!c.test_class_id?'<small>未确定实验班，请在教务官网核对并完成实验班选择。本工具不会自动代选。</small>':''}
    ${c.also_listed?.length?'<small>同一班也出现在 '+e(c.also_listed.join('、'))+'，按方案内入口处理。</small>':''}
    ${(c.review_reasons||[]).map(reason=>chip(e(reason),4)).join('')}
    ${c.variants?.length?chip('当前班号有多条记录，须在官网核对',4):''}
    <div class="flow">${star(c.key,'课程')}${star(c.teacher,'教师')}${btn('ban',s.banned.includes(c.teacher)?'取消屏蔽':'屏蔽教师',c.id,'tone4')}</div>
    <textarea maxlength="500" data-note="${c.id}" placeholder="本地备注">${e(s.notes[c.id])}</textarea>
    <div class="flow">${btn('first','设为首选',c.id,'primary')}${btn('backup','加入备选',c.id,'tone0')}
      ${btn('radar',s.radar.includes(c.id)?'移出雷达':'加入雷达',c.id,'tone2')}
      ${data.demo?'':btn('syncSelected','同步官方已选','','tone3')}</div></div>`)
  dialog.dataset.course=c.id
}
function review(groups=activeGroups()) {
  const warnings=checkGroups(groups)
  show('主备班与固定课核对',`<div class="stack">
    ${warnings.length?warnings.map(x=>chip(e(x),4)).join(''):chip('未发现时间冲突')}
    ${!s.creditLimit?chip('未设置个人学分上限，请核对教务系统中的额度',1):''}
    ${groups.flatMap(g=>g.slice(1).map((id,i)=>{
      const c=by[id]
      return btn('preview',`${e(c.name)} P${i+2} · ${e(c.teacher)} · ${e(c.short)}`,id,'tone0')
    })).join('')}
    ${btn('nav','调整学分上限',3,'tone2')}
  </div>`)
}
function preview(courses,action) {
  show('课表预览',`<div class="preview">${timetable(courses)}</div><div class="flow">${action}${issues(courses,s.creditLimit).map(x=>chip(e(x),4)).join('')}</div>`,true)
}
function choose(c,backup) {
  if(fixed().some(x=>x.key===c.key))return notify('该课程已有官方已选标记')
  const groups=plan().groups, g=groups.find(g=>by[g[0]].key===c.key)
  if(!g&&backup)return notify('请先为同一门课设置首选')
  if(!g)groups.push([c.id])
  else if(backup) {
    if(g.includes(c.id)||g.length>=3)return notify('已在队列中或备选已满')
    g.push(c.id)
    ui.expanded.add(c.key)
  } else {
    if(!g.includes(c.id)&&g.length===3)return notify('请先移除一项备选')
    g.splice(0,g.length,c.id,...g.filter(id=>id!==c.id))
  }
  ui.cell=''
  dialog.close()
  commit(true)
}
function editPlans() {
  show('管理课表方案',`<div class="stack"><input id="planName" maxlength="28" value="${e(plan().name)}">
    <div class="flow">${btn('rename','重命名','','tone0')}${btn('copy','复制','','tone2')}${btn('new','新建空白','','primary')}${btn('delete','删除方案','','tone4')}</div></div>`)
}
function editPeriods(values) {
  show('节次时间 · 北京时间',`<div class="stack">${values.map((v,i)=>{
    const [a,b]=v.split('-')
    return `<label>第 ${i+1} 节<div class="grow"></div><input type="time" value="${a}"> 至 <input type="time" value="${b}"></label>`
  }).join('')}<div class="flow">${btn('defaults','珠海预设','zhuhai','tone1')}${btn('defaults','番禺预设','panyu','tone1')}${btn('savePeriods','应用到课表与日历','','primary')}</div></div>`)
}
function openSmart() {
  if(!options)options={required:primary().map(c=>c.key),weights:[90,65,80,50,75],backups:true,locks:0,...s.preferences}
  show('✦ 智能排课引擎',smart(context(),options),true)
  compute()
}
function compute() {
  solutions=solve(all,{...options,fixed:fixed(),stars:s.stars,banned:s.banned,creditLimit:s.creditLimit})
  $('#results').innerHTML=results(solutions)
  icons()
}
function rememberPreferences() {
  const {required,...prefs}=options
  s.preferences=prefs
  save()
}
function history(text) {
  s.history.unshift({time:new Date().toLocaleString('zh-CN'),text})
  s.history.splice(100)
}
function enableSound() {
  if(!window.AudioContext)return
  audio??=new AudioContext()
  audio.resume()
}
function alertSeat(c,left) {
  const text=`${c.name} · ${c.teacher} 余量 ${left}`
  notify('🎯 '+text)
  if(s.notify && window.Notification?.permission==='granted')new Notification('暨大选课助手 · 发现余量',{body:text})
  if(s.sound && audio) {
    const osc=audio.createOscillator(),gain=audio.createGain()
    osc.frequency.value=880
    gain.gain.setValueAtTime(.14,audio.currentTime)
    gain.gain.exponentialRampToValueAtTime(.001,audio.currentTime+.28)
    osc.connect(gain).connect(audio.destination)
    osc.start()
    osc.stop(audio.currentTime+.3)
  }
}

async function refresh(auto=false) {
  if(run.active)throw Error('当前任务尚未结束，请稍后刷新目录')
  const latest=await api('catalog')
  if(latest.locked||latest.needs_scan){auth=await api('auth/status');return lockPlanner()}
  if(!!data.demo!==!!latest.demo || data.scope_id!==latest.scope_id) {
    watch.on=false
    clearTimeout(watch.timer)
    location.reload()
    return
  }
  const changed=data.catalog_id!==latest.catalog_id
  data=latest
  watch.updated=latest.updated
  indexCourses()
  if(changed){
    run=newRun()
    options=solutions=confirmation=null
  }
  if(watch.error)for(const id of s.radar)if(by[id])by[id].stale=true
  const isolated=isolateStaleState()
  if(isolated){
    watch.on=false
    clearTimeout(watch.timer)
    render()
    showRecovery()
  } else {
    if(!auto||changed||page===2)render()
    if(!auto)notify('本地目录已刷新')
  }
}

function failRadar(reason) {
  watch.on=false
  clearTimeout(watch.timer)
  watch.error='余量数据失效，已暂停提醒。'+reason+'。上次数据仅供参考，请重新探测。'
  for(const id of s.radar)if(by[id])by[id].stale=true
  render()
  notify('余量查询不完整，提醒已暂停')
}

async function probeRadarOnce(auto=false) {
  if(watch.busy)return
  if(!s.radar.length) {
    watch.on=false
    if(!auto)notify('请先添加要关注的课程')
    return
  }
  if(!auth.connected||data.demo){
    // A catalog snapshot has no live transition semantics.
    await refresh(auto)
    return
  }
  watch.busy=true
  const ids=[...s.radar],catalog=data.catalog_id
  try {
    const res=await postApi('cloud/capacities',{class_ids:ids})
    if(data.catalog_id!==catalog||ids.join()!==s.radar.join()||(auto&&!watch.on))return
    if(!res.ok||!res.live||res.partial||ids.some(id=>seatLeft(res.capacities?.[id])===null)) {
      failRadar('教务未返回完整人数')
      return
    }
    const baselineOnly=!!watch.error
    watch.error=''
    watch.updated=res.checked_at||time()
    let changed=false
    for(const id of ids) {
      const c=by[id],cap=res.capacities[id]
      const oldLeft=seatLeft(c),newLeft=seatLeft(cap)
      Object.assign(c,{capacity:cap.capacity,selected:cap.selected,is_full:cap.is_full,stale:false})
      if(data.courses[id])Object.assign(data.courses[id],cap)
      if(!baselineOnly&&oldLeft!==null&&newLeft!==oldLeft) {
        changed=true
        history(`[教务] ${c.name} · ${c.teacher} 余量 ${oldLeft} → ${newLeft}`)
        if(newLeft>0&&oldLeft===0)alertSeat(c,newLeft)
      }
    }
    if(changed)save()
    if(page===2||page===0)render()
    if(!auto)notify(`已更新 ${ids.length} 个教学班的余量`)
  } catch {
    failRadar('连接异常或登录失效')
  } finally {
    watch.busy=false
  }
}

async function poll() {
  if(!watch.on)return
  watch.count++
  try{await probeRadarOnce(true)}catch(error){notify(error.message)}
  if(watch.on)watch.timer=setTimeout(poll,Math.max(30,s.interval||30)*1000)
}

function importFile(kind) {
  const input=$('#import')
  input.value=''
  input.onchange=async()=>{
    try {
      const file=input.files[0]
      if(!file)return
      if(file.size>1024*1024)throw Error('文件过大')
      const obj=JSON.parse(await file.text())
      if(kind==='importPlan') {
        validate(obj)
        s.active=s.plans.push({name:obj.name.slice(0,28),groups:obj.groups})-1
        for(const id of obj.groups.flat())if([1,2,3].includes(+obj.wishes?.[id]))s.wishes[id]=+obj.wishes[id]
      } else {
        const extra={...s.extra}
        if(!obj.courses||!Object.keys(obj.courses).length)throw Error('缺少课程数据')
        for(const c of Object.values(obj.courses)) {
          if(!/^\d+$/.test(c.class_id)||typeof c.course_name!=='string'||typeof c.teacher!=='string'||
            typeof c.time_place!=='string'||!Number.isFinite(+c.credit)||!Number.isFinite(+c.capacity)||!Number.isFinite(+c.selected))throw Error('课程字段不完整')
          prepare(c)
          if(!data.courses[c.class_id])extra[c.class_id]=c
        }
        if(JSON.stringify(extra).length>300000)throw Error('合并目录过大')
        s.extra=extra
        indexCourses()
      }
      commit(true)
      notify('导入成功')
    } catch(error){notify('导入失败 · '+error.message)}
  }
  input.click()
}
function updateLibraryOnly() {
  const lib=library(context())
  $('#library').innerHTML=lib.rows
  $('#library').scrollTop=0
  $('#count').textContent=`(${lib.courseCount} 门 · ${lib.count} 班)`
  icons()
  applyPreview(null)
}
document.addEventListener('click',async ev=>{
  const button=ev.target.closest('[data-act]')
  if(!button)return
  const {act,id}=button.dataset, c=by?.[id],p=s&&plan()
  const go=n=>{const changed=n!==page;dialog.close();page=n;render(changed)}
  document.querySelectorAll('details[open]').forEach(x=>x.open=false)
  try {
    switch(act){
      case 'manual':{
        if(run.active)return notify('请先停止当前任务，再编辑手动课表')
        const signed=!intro&&auth.connected&&!data?.demo&&data?.scope_id
        return await openManual({api,scope:signed||'guest',plan:signed?list():[],campus:signed?bellCampus():null})
      }
      case 'tour':case 'tourNext':case 'tourPrev':case 'advanceTour':{
        tourPage=act==='tour'?0:tourPage+(act==='tourPrev'?-1:1)
        show('排课图解 · 虚构示例，仅供练习',tourBody(tourPage),true)
        return
      }
      case 'welcomeShow':case 'welcomeLaunch':case 'welcomePageCheck':case 'welcomeStopRetry':case 'welcomeRestore':case 'welcomeVerify':case 'welcomeScan':case 'welcomeCached':case 'welcomeEnter':
        return await advanceIntro(act,true)
      case 'nav':return go(+id)
      case 'close':stageConfirmation=null;return dialog.close()
      case 'stage2Start':return confirmStage(id)
      case 'stage2Confirm':return await changeStage(id,true)
      case 'stage2Stop':return await changeStage(id,false)
      case 'command':return go(1)
      case 'recovery':return showRecovery()
      case 'exportRecovery':{
        const p=s.recovery.plans[+id]
        const wishes=Object.fromEntries(p.groups.flat().filter(cid=>s.wishes[cid]).map(cid=>[cid,s.wishes[cid]]))
        return download('Recovered_Plan_'+(+id+1)+'.json',new Blob([JSON.stringify({...p,wishes},null,2)],{type:'application/json'}))
      }
      case 'edgeFolder':await postApi('edge/folder');return notify('扩展文件夹已打开。请在 Edge 中选择该文件夹。')
      case 'edgeSetup':{
        const ext=await edgeMessage({type:'coursekit-status'})
        return ext?.version?await advanceIntro('welcomeRestore',true):setupEdge()
      }
      case 'edgeConnect':{
        const ext=await edgeMessage({type:'coursekit-status'})
        if(!ext?.version)return notify('当前 Edge 还没检测到扩展。请确认已加载并启用，或关闭这里直接打开学校官网。')
        dialog.close()
        return await advanceIntro('welcomeRestore',true)
      }
      case 'connection':return openConnectionModal()
      case 'launchCdp':{
        if(run.active)return notify('请先结束当前任务')
        if(auth.managed_edge){
          await writes
          if(run.active||dirty)return notify('请先结束任务并保存当前课表')
        }
        const res=auth.everyday_edge?await linkEdge():await postApi('auth/launch-browser',auth.managed_edge?{manual:true,show:true}:{})
        if(!res)return
        auth=res.auth||auth
        dialog.close()
        if(!auth.connected){
          lockPlanner()
          intro.notice=res.message||''
          return render()
        }
        render()
        return notify(res.message||(auth.managed_edge?'已打开学校窗口。完成操作后助手会自动核验。':'请在学校标签页登录，完成后点击验证本人会话'))
      }
      case 'refreshCdp':dialog.close();return await refreshAuth()
      case 'reconcile':{
        if(run.active||pending.busy)return notify('请等待当前任务结束')
        if(!auth.connected)return openConnectionModal()
        notify('正在只读复查选课结果…')
        await refreshPending(true)
        return render()
      }
      case 'releasePending':{
        if(run.active||pending.busy)return notify('请等待当前任务结束')
        const row=pending.items.find(p=>String(p.cid)===id)
        if(!row?.can_release)return notify('请先只读复查')
        if(!confirm(`已在官网核对 ${row.name||''}（班号 ${id}）没有选中、未登记志愿？解除后将允许重新提交。本次操作仅取消待核验标记。`))return
        await refreshPending(false,id)
        return render()
      }
      case 'openCloudScan':return openCloudScanModal()
      case 'scanNormal':case 'scanKeyword':{
        if(run.active)return notify('请先结束当前任务')
        if(!auth.connected)return openConnectionModal()
        await writes
        const kw=act==='scanKeyword'?($('#scanKeyword')?.value||'').trim():''
        if(act==='scanKeyword'&&!kw) return notify('请先输入搜索关键字')
        dialog.close()
        notify(kw?`正在云端搜索「${kw}」并合并目录...`:'正在云端抓取全部可选批次课程...')
        const res=await postApi('cloud/scan',{keyword:kw,include_qxkc:false})
        await refresh(true)
        render()
        return notify(`云端抓课完成：本次获取 ${res.scanned_count} 班，目录共 ${res.total_catalog} 班`)
      }
      case 'syncSelected':{
        if(run.active||pending.busy)return notify('请等待当前任务结束')
        if(!auth.connected)return openConnectionModal()
        if(data.demo)return notify('请先更新教务课程目录')
        dialog.close()
        notify('正在同步已选课程与预选志愿…')
        const session=auth,model=s
        const official=await postApi('cloud/selected')
        if(session!==auth||model!==s||leaving||intro)return
        applyOfficialResults(official)
        save()
        await syncStageAfterSave()
        if(session!==auth||model!==s||leaving||intro)return
        render()
        if(s.unresolved.length){go(1);return notify('有班号需人工核对，已暂停提交')}
        return notify(`正式已选 ${s.fixed.length} 班，已登记志愿 ${s.registered.length} 班`+(s.missingFixed.length?'，部分已选班不在当前目录中':''))
      }
      case 'runDiag':dialog.close();return await runDiagnostics(false)
      case 'sync':await sync();dialog.close();render();return notify('对时完成')
      case 'reload':dialog.close();return await refresh()
      case 'fixed':ui.tab=4;ui.q='';ui.cell='';ui.safe=ui.open=ui.star=false;ui.bundleToggle.clear();ui.expandAll=null;return go(0)
      case 'tab':ui.tab=+id;ui.cell='';ui.bundleToggle.clear();ui.expandAll=null;render();$('#library').scrollTop=0;return
      case 'starOnly':ui.star=!ui.star;return render()
      case 'toggleGroup':ui.grouped=!ui.grouped;ui.bundleToggle.clear();ui.expandAll=null;return render()
      case 'toggleExpandAll':{
        const bundles=[...document.querySelectorAll('#library .bundle')]
        const anyClosed=bundles.some(el=>!el.classList.contains('open'))
        ui.expandAll=anyClosed
        ui.bundleToggle.clear()
        for(const el of bundles) {
          el.classList.toggle('open',anyClosed)
          el.querySelector('.bundleHead')?.setAttribute('aria-expanded',String(anyClosed))
        }
        return
      }
      case 'toggleBundle':{
        const sec=button.closest('.bundle')
        if(!sec)return
        const nowOpen=!sec.classList.contains('open')
        sec.classList.toggle('open',nowOpen)
        button.setAttribute('aria-expanded',String(nowOpen))
        ui.bundleToggle.set(id,nowOpen)
        return
      }
      case 'clearCell':ui.cell='';return render()
      case 'cell':
        if(dialog.open)return
        ui.cell=ui.cell===id?'':id
        if(ui.cell){ui.tab=3;ui.q='';ui.open=ui.star=false;ui.bundleToggle.clear();ui.expandAll=null}
        render();$('#library').scrollTop=0;return
      case 'detail':return detail(c)
      case 'star':s.stars=toggle(s.stars,id);commit();return detail(by[dialog.dataset.course])
      case 'ban':s.banned=toggle(s.banned,c.teacher);break
      case 'unban':s.banned=toggle(s.banned,id);break
      case 'first':case 'backup':return choose(c,act==='backup')
      case 'expand':{
        const open=!ui.expanded.has(id)
        open?ui.expanded.add(id):ui.expanded.delete(id)
        const sec=button.closest('.group')
        if(sec){sec.classList.toggle('open',open);return}
        return render()
      }
      case 'remove':p.groups=p.groups.map(g=>g.filter(x=>x!==id)).filter(g=>g.length);break
      case 'preview':return preview([...list().filter(x=>x.key!==c.key),c],btn('first','设为首选',id,'primary'))
      case 'review':return review()
      case 'plans':return editPlans()
      case 'rename':case 'new':case 'copy':{
        const name=$('#planName').value.trim()
        if(!name)return notify('请输入方案名称')
        if(act==='rename')p.name=name
        else s.active=s.plans.push({name:name===p.name?(act==='copy'?name+' 副本':'方案 '+(s.plans.length+1)):name,
          groups:act==='copy'?structuredClone(p.groups):[]})-1
        break
      }
      case 'delete':
        if(s.plans.length===1)return notify('至少保留一套方案')
        if(!confirm('删除当前方案？'))return
        s.plans.splice(s.active,1);s.active=0;break
      case 'smart':options=null;return openSmart()
      case 'lock':options.locks^=1<<+id;rememberPreferences();return openSmart()
      case 'unrequire':options.required=options.required.filter(x=>x!==id);return openSmart()
      case 'previewSmart':return preview(solutions.top[id].list,btn('returnSmart','返回比较','','tone2')+btn('applySmart','套用方案',id,'primary'))
      case 'returnSmart':return openSmart()
      case 'applySmart':
        s.active=s.plans.push({name:'智能方案 '+(s.plans.length+1),groups:solutions.top[id].groups})-1
        break
      case 'dry':case 'arm':case 'generalRun':return startDry(act)
      case 'liveArm':case 'liveNow':case 'liveGeneral':return askConfirmLive(act)
      case 'snatchOne':return askConfirmLive('liveSingle',id)
      case 'confirmLive':{
        const request=confirmation
        confirmation=null
        dialog.close()
        if(request)executeLive(request)
        return
      }
      case 'stop':if(online())ws.send(JSON.stringify({type:'stop'}));run.armed=false;return
      case 'miss':{
        const missed=Object.values(run.steps).filter(m=>m.phase==='模拟未中'||m.phase==='已拒绝').map(m=>m.cid)
        if(!missed.length)return notify('暂无未中课程')
        s.radar=unique([...s.radar,...missed]);page=2;break
      }
      case 'radar':
        s.radar=toggle(s.radar,id)
        history(`${s.radar.includes(id)?'加入':'移除'} · ${c.name} ${c.teacher}`)
        break
      case 'probeRadar':return await probeRadarOnce(false)
      case 'watch':
        watch.on=!watch.on
        clearTimeout(watch.timer)
        if(watch.on){enableSound();poll()}
        history(watch.on?(auth.connected&&!data.demo?'开始云端余量提醒':'开始本地目录雷达巡航'):'暂停雷达巡航')
        break
      case 'addWatch':return show('添加蹲守课',`<div class="stack"><input type="search" id="watchSearch" placeholder="搜索课程 / 教师">
        <div id="watchList" class="stack scroll">${watchList('')}</div></div>`)
      case 'periods':return editPeriods(periods)
      case 'defaults':return editPeriods(campusPeriods[id])
      case 'savePeriods':{
        const values=[...dialog.querySelectorAll('label')].map(l=>[...l.querySelectorAll('input')].map(x=>x.value).join('-'))
        setPeriods(values)
        s.periods=values
        indexCourses()
        break
      }
      case 'set':{const [key,v]=id.split(':');s[key]=+v;break}
      case 'json':{
        const wishes=Object.fromEntries(p.groups.flat().filter(id=>s.wishes[id]).map(id=>[id,s.wishes[id]]))
        return download(p.name+'.json',new Blob([JSON.stringify({...p,wishes},null,2)],{type:'application/json'}))
      }
      case 'importPlan':case 'importCatalog':return importFile(act)
      case 'png':return png(list(),p.name)
      case 'ics':return download(p.name+'.ics',new Blob([calendar(list(),s.monday)],{type:'text/calendar;charset=utf-8'}))
    }
    dialog.close()
    commit(['new','copy','delete','remove','applySmart'].includes(act))
  }catch(error){notify(error.message)}
})
function watchList(q) {
  return all.filter(c=>!s.radar.includes(c.id)&&[c.name,c.teacher,c.time_place,c.id].join(' ').includes(q))
    .map(c=>btn('radar',`${e(c.name)} · ${e(c.teacher)} ${e(c.short)}`,c.id,'tone0')).join('')||'无匹配课程'
}
document.addEventListener('input',({target:t})=>{
  if(t.id==='query') {
    ui.q=t.value
    updateLibraryOnly()
  } else if(t.id==='watchSearch')$('#watchList').innerHTML=watchList(t.value)
  else if(t.dataset.note){s.notes[t.dataset.note]=t.value;save()}
  else if(t.dataset.weight!=null)t.nextElementSibling.textContent=t.value+'%'
})
document.addEventListener('change',async({target:t})=>{
  const {bind:k,weight}=t.dataset,v=t.type==='checkbox'?t.checked:t.value
  if(weight!=null){options.weights[weight]=+v;rememberPreferences();return compute()}
  if(!k)return
  if(k==='bellCampus'&&Object.hasOwn(campusPeriods,v)){
    if(s.periods&&!bellCampus()&&!confirm('切换将替换自定义节次时间，继续吗？'))return render()
    setPeriods(campusPeriods[v])
    s.periods=[...periods]
    indexCourses()
    return commit()
  }
  if(k==='sort'){ui.sort=v;return updateLibraryOnly()}
  if(k in ui){ui[k]=v;return render()}
  if(k==='require'){if(v)options.required.push(v);return openSmart()}
  if(['sport','general','backups'].includes(k)){options[k]=v;rememberPreferences();return compute()}
  if(k==='monday'&&new Date(v+'T00:00:00Z').getUTCDay()!==1){render();return notify('请选择星期一')}
  if(k==='notify'&&v&&(!window.Notification||await Notification.requestPermission()!=='granted')){
    render();return notify('未获得桌面通知权限')
  }
  if(k==='sound'&&v)enableSound()
  if(k.startsWith('wish:'))s.wishes[k.slice(5)]=+v
  else if(k==='delay')s.delay=Math.min(2000,Math.max(50,+v))
  else if(['active','interval'].includes(k))s[k]=+v
  else if(k==='creditLimit'){
    if(t.validity.badInput || v!==''&&(!Number.isFinite(+v)||+v<=0)){render();return notify('请输入大于零的个人学分上限，或留空')}
    s.creditLimit=v===''?null:+v
  }
  else s[k]=v
  if(k==='batch')ui.tab=batch().type_code==='01'?1:0
  commit(k==='active')
})
for(const event of ['mouseover','mouseout'])document.addEventListener(event,ev=>{
  const row=ev.target.closest('[data-hover]')
  if(row&&!row.contains(ev.relatedTarget))schedulePreview(event==='mouseover'?by[row.dataset.hover]:null)
})
document.addEventListener('dragstart',ev=>{
  const g=ev.target.closest('[data-group]')
  if(!g)return
  drag={group:+g.dataset.group,rank:ev.target.closest('[data-rank]')?.dataset.rank}
  ev.dataTransfer.setData('text/plain',g.dataset.group)
})
document.addEventListener('dragover',ev=>{if(drag&&ev.target.closest('[data-group]'))ev.preventDefault()})
document.addEventListener('dragend',()=>drag=null)
document.addEventListener('drop',ev=>{
  const g=ev.target.closest('[data-group]')
  if(!drag||!g)return
  ev.preventDefault()
  const i=+g.dataset.group,j=ev.target.closest('[data-rank]')?.dataset.rank
  const arr=plan().groups
  if(drag.rank==null)arr.splice(i,0,...arr.splice(drag.group,1))
  else if(i===drag.group&&j!=null)arr[i].splice(+j,0,...arr[i].splice(+drag.rank,1))
  drag=null
  commit(true)
})
dialog.addEventListener('close',()=>{confirmation=null;document.body.append($('#toast'));if(!page)render()})
const dark=matchMedia('(prefers-color-scheme: dark)')
dark.onchange=()=>render()
function restoreCatalog(catalog,stored){
  data=catalog
  watch.updated=data.updated
  s={...initial(),...(stored?.scope_id===data.scope_id?stored:{})}
  s.scope_id=data.scope_id
  if(!(Number.isFinite(s.creditLimit)&&s.creditLimit>0))s.creditLimit=null
  s.interval=Math.max(30,Number(s.interval)||30)
  const preset=/番禺|华文/.test(data.campus)?'panyu':'zhuhai'
  try { setPeriods(s.periods||campusPeriods[preset]) }
  catch { delete s.periods; setPeriods(campusPeriods[preset]) }
  indexCourses()
  return isolateStaleState()
}
// The service grants one refresh per verified school session, shared by all tabs.
const autoScanPending=a=>a.managed_edge&&a.connected&&a.auto_scan===true
const sameAccount=(a,b)=>a.connected&&b.connected&&a.student_code===b.student_code&&a.campus===b.campus
function lockPlanner(){
  stageConfirmation=null
  closeManual()
  watch.on=false
  clearTimeout(watch.timer)
  if(dialog.open)dialog.close()
  page=0
  s=data=options=solutions=confirmation=diag=null
  all=[]
  by={}
  run=newRun()
  Object.assign(pending,{items:[],error:'',busy:false})
  intro={busy:'',error:'',scanned:false,done:false,retry:auth.restore==='checking'?'checking':'idle'}
  render()
  if(online()&&autoScanPending(auth))advanceIntro('welcomeScan')
  else if(online()&&auth.restore==='available')advanceIntro('welcomeRestore')
  else if(shouldCheckWindow())scheduleLoginCheck()
}
// The service owns the retry loop. Only read local status here, even after refocusing.
let checkGeneration=0,loginTimer
function shouldCheckWindow(){
  if(auth.managed_edge&&auth.edge_switching)return true
  if(auth.everyday_edge&&auth.page_watching&&!auth.connected)return true
  if(auth.connected||auth.restore==='available'||auth.restore==='unavailable')return false
  return auth.cdp_open||auth.restore==='checking'
}
function cancelLoginCheck(){
  clearTimeout(loginTimer)
  return ++checkGeneration
}
function applyLoginStatus(f,status){
  if(status.managed_edge&&status.edge_switching){
    const changed=!auth.edge_switching||f.retry!=='checking'
    auth={...status,restore:'checking',connected:false}
    Object.assign(f,{retry:'checking',gateway:'',attempts:0,seconds:0,error:'',notice:''})
    if(changed)render()
    return
  }
  if(status.connected){
    cancelLoginCheck()
    if(autoScanPending(status)&&online()){
      auth=status
      return advanceIntro('welcomeScan')
    }
    return location.reload()
  }
  const pageChanged=status.managed_edge&&(auth.page_kind!==status.page_kind||auth.round_step!==status.round_step||
    auth.background_edge!==status.background_edge||auth.edge_switching!==status.edge_switching)
  if(status.managed_edge){
    auth.background_edge=status.background_edge
    auth.edge_switching=status.edge_switching
    auth.page_kind=status.page_kind
    auth.round_step=status.round_step
    auth.cdp_open=Boolean(status.cdp_open)
    auth.direct_ready=status.direct_ready
    auth.direct_used=status.direct_used
    auth.error=status.error||''
  }
  if(status.everyday_edge&&!status.cdp_open&&status.page_state&&status.page_state!=='idle'){
    const changed=auth.page_state!==status.page_state||auth.page_error!==status.page_error||auth.page_watching!==status.page_watching
    auth=status
    Object.assign(f,{gateway:'',retry:'idle',attempts:0,seconds:0})
    if(changed)render()
    return
  }
  let retry=status.retry||'idle'
  if(retry==='idle'&&status.restore==='checking')retry='checking'
  if(retry==='idle'&&status.restore==='login')retry='ready'
  const code=String(status.gateway||'')
  const gateway=['502','503','504'].includes(code)?code:''
  const previous=retryProgress(f)
  const restore=retry==='stopped'||retry==='closed'?'none':status.restore==='unavailable'?'unavailable':retry==='ready'?'login':
    status.restore||(retry==='checking'||retry==='waiting'?auth.restore:'none')
  const changed=pageChanged||f.retry!==retry||f.gateway!==gateway||auth.restore!==restore||Boolean(status.managed_edge&&status.error&&status.error!==f.error)
  auth.restore=restore
  Object.assign(f,{retry,gateway,attempts:Number(status.attempts)||0,seconds:Number(status.seconds)||0})
  if(retry==='closed'){
    auth.cdp_open=false
    auth.error=f.error=f.notice=''
  }else if(restore==='unavailable'){
    f.notice=''
    f.error=status.error||''
  }else if(retry==='ready'){
    auth.cdp_open=true
    f.error=status.error||''
    f.notice=f.error||auth.managed_edge?'':'请在学校窗口完成登录。'
  }else if(gateway||retry==='stopped'||retryProgress(f)){
    f.notice=''
  }
  // Update the timer in place so keyboard focus and clicks survive the countdown.
  const progress=retryProgress(f),timer=$('#loginRetry')
  if(previous&&progress&&timer){
    if(timer.textContent!==progress)timer.textContent=progress
  }else if(changed||Boolean(previous)!==Boolean(progress))render()
}
function scheduleLoginCheck(delay=800){
  const f=intro,generation=cancelLoginCheck()
  const current=()=>f&&f===intro&&generation===checkGeneration&&!leaving&&!f.busy&&!f.disconnected&&shouldCheckWindow()
  async function inspect(){
    if(!current())return
    const status=await api('auth/status?window=1',{signal:AbortSignal.timeout(5000)}).catch(()=>null)
    if(!current())return
    if(status)applyLoginStatus(f,status)
    if(current()&&(auth.page_watching||f.retry==='checking'||f.retry==='waiting'||((auth.everyday_edge||auth.managed_edge)&&f.retry==='ready')))loginTimer=setTimeout(inspect,1200)
  }
  loginTimer=setTimeout(inspect,delay)
}
async function advanceIntro(action,manual=false){
  if(!intro||intro.busy||intro.disconnected)return
  if(auth.managed_edge&&auth.edge_switching)return
  const show=action==='welcomeShow'
  if(show&&(!auth.managed_edge||!manual))return
  const f=intro
  const current=()=>intro===f&&!f.disconnected&&!leaving
  const automatic=action==='welcomeScan'&&!manual&&autoScanPending(auth)
  cancelLoginCheck()
  f.error=''
  f.notice=''
  const busy=text=>{f.busy=text;render()}
  const resumeLogin=async()=>{
    Object.assign(f,{gateway:'',retry:'idle',attempts:0,seconds:0,scanned:false,done:false})
    auth={...auth,connected:false,restore:'checking',error:''}
    busy('正在检查登录状态…')
    const result=await postApi('auth/restore',{manual})
    if(f!==intro||f.disconnected||leaving)return
    if(result.connected)return location.reload()
    auth=result
    if(auth.restore==='checking')f.retry='checking'
    if(shouldCheckWindow())scheduleLoginCheck(0)
  }
  try{
    if(auth.everyday_edge&&(action==='welcomeLaunch'||action==='welcomePageCheck')&&!auth.cdp_open){
      const checkOnly=action==='welcomePageCheck'
      busy(checkOnly?'正在检测学校页面…':'正在打开日常 Edge…')
      const res=await postApi(checkOnly?'edge/watch':'edge/open')
      if(f!==intro||f.disconnected||leaving)return
      auth=res.auth
      Object.assign(f,{retry:'idle',gateway:'',attempts:0,seconds:0,scanned:false,done:false})
      if(auth.page_watching)scheduleLoginCheck()
    }else if(auth.everyday_edge&&(action==='welcomeLaunch'||action==='welcomeRestore')){
      busy('正在连接本机 Edge…')
      const res=await linkEdge()
      if(!res)return
      auth=res.auth
      if(auth.connected)return location.reload()
      Object.assign(f,{retry:'ready',gateway:'',attempts:0,seconds:0})
      scheduleLoginCheck()
    }else if(action==='welcomeRestore'){
      await resumeLogin()
    }else if(action==='welcomeStopRetry'){
      if(auth.everyday_edge)localStorage.removeItem('coursekit-edge')
      busy('正在停止重试…')
      const status=await postApi('auth/stop-retry')
      if(f===intro)applyLoginStatus(f,status)
    }else if(action==='welcomeLaunch'||show){
      Object.assign(f,{gateway:'',retry:'idle',attempts:0,seconds:0,done:false,scanned:false,cached:false})
      busy(show?'正在打开学校窗口…':auth.managed_edge?'正在后台检查登录状态…':'正在打开学校登录窗口…')
      const res=await postApi('auth/launch-browser',show?{manual:true,show:true}:{manual})
      if(f!==intro||f.disconnected||leaving)return
      auth=res.auth||auth
      if(auth.connected)return location.reload()
      if(!res.ok)f.error=res.message||'暂时无法打开学校窗口，请稍后重新检测。'
      else {f.notice=res.message||'';f.retry='checking';scheduleLoginCheck()}
    }else if(action==='welcomeVerify'){
      Object.assign(f,{gateway:'',retry:'idle',attempts:0,seconds:0})
      busy('正在核对本人账号…')
      f.scanned=false
      auth=await postApi('auth/refresh')
      if(f!==intro||f.disconnected||leaving)return
      if(autoScanPending(auth))return location.reload()
      // The tab may have closed between refocusing and clicking Verify.
      if(auth.managed_edge&&auth.edge_switching)return scheduleLoginCheck()
      if(manual&&!auth.connected&&!auth.cdp_open)return await resumeLogin()
      if(!auth.connected){
        f.error=auth.error||'请先在学校窗口完成登录，进入选课页再验证。'
        if(shouldCheckWindow())scheduleLoginCheck()
      }
    }else if((action==='welcomeScan'||(action==='welcomeCached'&&f.cached))&&auth.connected){
      let reuse=action==='welcomeCached'
      if(!reuse&&!f.scanned){
        busy('正在读取课程，可能需要几分钟…')
        const result=await postApi('cloud/scan',{keyword:'',include_qxkc:false,...(automatic?{auto:true}:{})})
        if(!current())return
        if(!result.ok)throw Error('课程读取失败。请在学校窗口核对账号和开放批次。')
        reuse=automatic&&result.skipped===true
        f.scanned=true
      }
      busy(reuse?'正在打开已保存的课程目录…':'正在核对已选课程与志愿…')
      const selected=reuse?null:await postApi('cloud/selected')
      if(!current())return
      // Fetch the plan after the slow school calls, never from before the scan.
      const [cat,stored,session]=await Promise.all([api('catalog'),api('state'),api('auth/status')])
      if(!current())return
      if(cat.locked||cat.needs_scan||!cat.complete||!sameAccount(auth,session)){
        f.scanned=false
        throw Error('账号或目录已变化，请重新验证后读取。')
      }
      if(!reuse&&(!selected?.ok||!Array.isArray(selected.class_ids)||!Array.isArray(selected.wish_ids)))throw Error('未能核对已选与志愿，请重试。')
      auth=session
      f.isolated=restoreCatalog(cat,stored)
      if(!reuse)applyOfficialResults(selected)
      await refreshPending()
      if(!current())return
      if(!reuse)save()
      await writes
      if(!current())return
      Object.assign(f,{done:true,count:Object.keys(cat.courses).length,fixed:s.fixed.length,wishes:s.registered.length})
      if(s.unresolved.length||s.missingFixed.length)f.error='部分已选课仍需核对。进入指挥室查看班号，补全目录后重新同步。'
      if(dirty)f.error='本地保存失败。进入工作台后请导出方案备份。'
      if((automatic||reuse)&&!f.error)action='welcomeEnter'
    }
    if(action==='welcomeEnter'&&f.done&&auth.connected){
      const latest=await api('auth/status')
      if(!current())return
      if(!sameAccount(auth,latest)){
        auth=latest
        return lockPlanner()
      }
      // This is the first status read after the verified wish was saved.
      auth=latest
      intro=null
      render(true)
      if(f.isolated)showRecovery()
      else notify('已进入本人课表。左侧搜索课程，点「+首选」开始排课。')
    }
  }catch(error){
    if(!auth.everyday_edge&&(action==='welcomeRestore'||auth.restore==='checking')){
      auth={...auth,connected:false,restore:'unavailable'}
      f.error='本次检测未完成，请稍后重试。'
      return
    }
    f.error=error.message
    const latest=await api('auth/status').catch(()=>null)
    if(!current())return
    if(latest){
      if(!sameAccount(auth,latest)){f.scanned=f.done=f.cached=false}
      else if(automatic){
        const cat=await api('catalog').catch(()=>null)
        f.cached=cat?.complete&&!cat.locked&&!cat.needs_scan
      }
      auth=latest
    }
    if(f===intro&&shouldCheckWindow())scheduleLoginCheck()
  }finally{
    if(intro===f){f.busy='';render()}
  }
}
async function init() {
  const [session]=await Promise.all([api('auth/status').catch(()=>({connected:false,restore:'unavailable'})),sync()])
  if(session)auth=session
  // Never fetch a previous owner's saved plan before startup verification.
  if(auth.restore&&auth.restore!=='none')auth.connected=false
  const [catalog,stored]=auth.connected&&!autoScanPending(auth)?await Promise.all([api('catalog'),api('state')]):[]
  const ready=auth.connected&&catalog&&!catalog.locked&&!catalog.needs_scan
  const isolated=ready?restoreCatalog(catalog,stored):false
  if(!ready)lockPlanner()
  else render(true)
  if(isolated)showRecovery()
  connect()
  setInterval(tick,80)
  setInterval(refreshStage,12000)
}
window.addEventListener('focus',async()=>{
  if(intro&&!intro.busy&&shouldCheckWindow()){
    scheduleLoginCheck(0)
    return
  }
  if(intro||!auth.connected||!online()||leaving)return
  const current=await api('auth/status').catch(()=>null)
  if(current&&(!current.connected||current.student_code!==auth.student_code||current.campus!==auth.campus)){
    auth=current
    lockPlanner()
  }
})
init().catch(error=>{$('main').textContent='无法打开工作台 · '+error.message})
