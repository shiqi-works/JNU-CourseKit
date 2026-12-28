// Exercise the actual module, including HTML and outbound actions, offline.
// The DOM stand-in checks state transitions, not CSS or browser layout.
import test from 'node:test'
import assert from 'node:assert/strict'
import {seatLeft} from './web/views.js'
import {setImmediate as flush} from 'node:timers/promises'

const course=(id,n,day,batch)=>({
  class_id:id,course_number:n,course_name:n,teacher:'老师'+id,
  time_place:'1-10周 星期'+day+' 第3节-第4节',credit:'2',
  capacity:40,selected:40,can_select:'1',is_conflict:false,batch_type:batch,batch_code:batch,teaching_class_type:batch==='01'?'XGXK':'FANKC'
})
let instance=0
async function app({demo=false,empty=false,conflict=false,stored=null,missing=false,setup,fixtures,onRequest}={}) {
  const catalog={demo,scope_id:'scope',catalog_id:'catalog',campus:'示例',browsers:[],
    reference:empty?[]:['1','2','3'],courses:{
      1:course('1','A','一','02'),2:course('2','A',conflict?'三':'二','02'),
      3:course('3','B','三','01'),4:course('4','C','四','02')
    },batches:[{code:'01',type_code:'01',begin_time:'2020-01-01 10:00:00'},
      {code:'02',type_code:'02',begin_time:'2020-01-02 10:00:00'}]}
  if(missing)catalog.courses['1'].selected=null
  setup?.(catalog)
  const nodes={},events={},requests=[],messages=[],timers=[],intervals=new Map()
  const get=k=>nodes[k]??={dataset:{},innerHTML:'',append(){},open:false,
    showModal(){this.open=true},close(){this.open=false},addEventListener(){}}
  let socket,record=null
  const replies={
    'catalog':catalog,'state':stored,'clock':{now:Date.now()},
    'auth/status':{connected:true,student_name:'测试用户',student_code:'demo'},
    'pending':{items:[]},'reconcile':{items:[]},'release':{items:[]},
    'cloud/capacities':{ok:true,live:true,capacities:{1:{selected:30,capacity:40,is_full:false}}},
    'cloud/selected':{ok:true,class_ids:['4'],wish_ids:[]}
  }
  fixtures?.(replies)
  const mock={
    window:{addEventListener(){}},document:{querySelector:get,querySelectorAll:()=>[],body:get('body'),
      addEventListener:(evt,cb)=>{events[evt]=cb}},
    location:{host:'mock.invalid',reload(){events.reloaded=true}},confirm:()=>true,
    matchMedia:()=>({matches:false}),setTimeout:cb=>timers.push(cb),setInterval:(cb,ms)=>intervals.set(ms,cb).size,
    WebSocket:class{constructor(){this.readyState=1;socket=this}
      send(text){messages.push(JSON.parse(text))}},
    fetch:async(url,opts={})=>{
      const path=url.slice(5)
      assert.ok(url.startsWith('/api/')&&Object.hasOwn(replies,path),url)
      requests.push({path,opts})
      onRequest?.(path,replies,opts)
      if(path==='state'&&opts.method==='PUT')record=JSON.parse(opts.body)
      return {ok:true,json:async()=>structuredClone(replies[path])}
    }
  }
  Object.assign(globalThis,mock)
  await import('./web/app.js?case='+(++instance))
  await flush()
  assert.ok(socket,get('main').textContent)
  await socket.onopen()
  const click=async(act,id='')=>{
    await events.click({target:{closest:()=>({dataset:{act,id}})}})
    await flush()
  }
  const message=async payload=>{
    socket.onmessage({data:JSON.stringify(payload)})
    await flush()
  }
  return {nodes,events,requests,messages,replies,click,message,timers,intervals,state:()=>record}
}

function managed(replies){
  Object.assign(replies['auth/status'],{managed_edge:true,auto_scan:true,campus:'1',restore:'none'})
  replies['cloud/scan']={ok:true}
  replies.catalog.complete=true
}

test('managed startup refreshes once before loading either a new or existing personal plan',async()=>{
  for(const cached of [true,false]){
    const stored=cached?{scope_id:'scope',plans:[{name:'原有方案',groups:[['2']]}],notes:{2:'保留'}}:null
    const a=await app({stored,fixtures(r){managed(r); r.catalog.complete=cached;r.catalog.needs_scan=!cached},
      onRequest(path,r){
        if(path==='cloud/scan'){
          r['auth/status'].auto_scan=false
          Object.assign(r.catalog,{complete:true,needs_scan:false})
        }
      }})
    const calls=a.requests.map(r=>r.path)
    assert.equal(calls.filter(x=>x==='cloud/scan').length,1)
    assert.deepEqual(JSON.parse(a.requests.find(r=>r.path==='cloud/scan').opts.body),{auto:true,keyword:'',include_qxkc:false})
    assert.ok(calls.indexOf('cloud/selected')>calls.indexOf('cloud/scan'))
    assert.ok(calls.indexOf('catalog')>calls.indexOf('cloud/scan'))
    assert.ok(calls.indexOf('state')>calls.indexOf('cloud/selected'))
    assert.deepEqual(a.state()?.fixed,['4'])
    if(cached){
      assert.deepEqual(a.state().notes,stored.notes)
      assert.deepEqual(a.state().plans,stored.plans)
    }
    assert.match(a.nodes.main.innerHTML,/id="library"/)
    assert.deepEqual(a.messages,[])
  }
})

test('managed startup never scans before verification or after the one-shot grant is spent',async()=>{
  for(const status of [{connected:false},{auto_scan:false},{managed_edge:false}]){
    const a=await app({fixtures(r){managed(r);Object.assign(r['auth/status'],status)}})
    assert.equal(a.requests.some(x=>x.path.startsWith('cloud/')),false)
    if(status.connected===false)assert.equal(a.requests.some(x=>['state','catalog'].includes(x.path)),false)
    assert.equal(a.state(),null)
    assert.deepEqual(a.messages,[])
  }
})

test('real startup sequence from restore through round polling enters planning without a click or reload',async()=>{
  const a=await app({fixtures(r){
    managed(r)
    r['auth/status']={managed_edge:true,connected:false,restore:'available'}
    r['auth/restore']={managed_edge:true,connected:false,cdp_open:true,restore:'checking'}
    r['auth/status?window=1']={managed_edge:true,connected:false,cdp_open:true,
      page_kind:'course',round_step:'selected',restore:'login',retry:'ready'}
  }})
  assert.equal(a.requests.filter(r=>r.path==='auth/restore').length,1)
  await a.timers.shift()()
  assert.match(a.nodes.main.innerHTML,/正在进入选课列表/)
  assert.equal(a.requests.some(r=>r.path==='catalog'||r.path==='state'||r.path.startsWith('cloud/')),false)
  a.replies['auth/status?window=1'].round_step='manual'
  await a.timers.shift()()
  assert.match(a.nodes.main.innerHTML,/请在学校窗口选择轮次/)
  const verified={connected:true,student_code:'demo',campus:'1',managed_edge:true,auto_scan:true,restore:'none'}
  a.replies['auth/status?window=1']=verified
  a.replies['auth/status']={...verified,auto_scan:false}
  await a.timers.shift()()
  await flush()
  assert.deepEqual(a.requests.filter(r=>r.path.startsWith('cloud/')).map(r=>r.path),['cloud/scan','cloud/selected'])
  assert.deepEqual(a.state()?.fixed,['4'])
  assert.match(a.nodes.main.innerHTML,/id="library"/)
  assert.ok(!a.events.reloaded)
  assert.deepEqual(a.messages,[])
})

test('background launch and restore never request show, polling survives the visible login handoff',async()=>{
  const opening={managed_edge:true,background_edge:true,connected:false,restore:'checking',cdp_open:true}
  const changing={...opening,edge_switching:true,cdp_open:false,retry:'checking'}
  const a=await app({fixtures(r){
    managed(r)
    r['auth/status']={managed_edge:true,connected:false,restore:'none'}
    r['auth/launch-browser']={ok:true,auth:opening}
    r['auth/status?window=1']=changing
  }})
  await a.click('welcomeLaunch')
  assert.deepEqual(JSON.parse(a.requests.find(r=>r.path==='auth/launch-browser').opts.body),{manual:true})
  await a.timers.shift()()
  assert.match(a.nodes.main.innerHTML,/正在切换学校窗口/)
  assert.doesNotMatch(a.nodes.main.innerHTML,/已关闭/)
  await a.click('welcomeVerify')
  await a.click('welcomeShow')
  assert.equal(a.requests.filter(r=>r.path==='auth/launch-browser').length,1)
  assert.equal(a.requests.filter(r=>r.path==='auth/refresh').length,0)
  a.replies['auth/status?window=1']={...opening,background_edge:false,restore:'login',page_kind:'login',retry:'ready'}
  await a.timers.shift()()
  assert.match(a.nodes.main.innerHTML,/请在学校窗口登录/)
  a.replies['auth/status?window=1']=changing
  await a.timers.shift()()
  assert.match(a.nodes.main.innerHTML,/正在切换学校窗口/)
  assert.equal(a.requests.some(r=>r.path==='catalog'||r.path.startsWith('cloud/')),false)
  const verified={...opening,connected:true,student_code:'demo',campus:'1',auto_scan:true,restore:'none'}
  a.replies['auth/status?window=1']=verified
  a.replies['auth/status']={...verified,auto_scan:false}
  await a.timers.shift()()
  await flush()
  assert.match(a.nodes.main.innerHTML,/id="library"/)
  assert.deepEqual(a.requests.filter(r=>r.path.startsWith('cloud/')).map(r=>r.path),['cloud/scan','cloud/selected'])
  assert.deepEqual(a.messages,[])
})

test('only a user-requested foreground window uses show, then the planner waits for revalidation',async()=>{
  for(const planner of [false,true]){
    const switching={managed_edge:true,edge_switching:true,connected:false,cdp_open:false,restore:'checking'}
    const a=await app({fixtures(r){
      managed(r)
      r['auth/status']=planner?{...r['auth/status'],auto_scan:false,background_edge:true}:
        {managed_edge:true,background_edge:true,connected:false,restore:'login',cdp_open:true,page_kind:'course',round_step:'manual'}
      r['auth/launch-browser']={ok:true,auth:switching}
      r['auth/status?window=1']={...switching,edge_switching:false,background_edge:false,cdp_open:true,restore:'login',
        retry:'ready',page_kind:'course',round_step:'manual'}
    }})
    if(planner){
      await a.click('connection')
      assert.match(a.nodes.dialog.innerHTML,/打开学校窗口/)
    }else assert.match(a.nodes.main.innerHTML,/手动选择轮次/)
    await a.click(planner?'launchCdp':'welcomeShow')
    const calls=a.requests.filter(r=>r.path==='auth/launch-browser')
    assert.equal(calls.length,1)
    assert.deepEqual(JSON.parse(calls[0].opts.body),{manual:true,show:true})
    assert.match(a.nodes.main.innerHTML,/正在切换学校窗口/)
    assert.doesNotMatch(a.nodes.main.innerHTML,/id="library"|已关闭/)
    while(a.timers.length&&!a.requests.some(r=>r.path==='auth/status?window=1'))await a.timers.shift()()
    assert.match(a.nodes.main.innerHTML,/请在学校窗口选择轮次/)
    assert.ok(a.timers.length>0)
    assert.equal(a.requests.some(r=>r.path.startsWith('cloud/')),false)
    assert.deepEqual(a.messages,[])
  }
})

test('a second tab reuses the completed catalog without a second selected sync or plan save',async()=>{
  const a=await app({fixtures(r){managed(r);r['cloud/scan'].skipped=true}})
  assert.equal(a.requests.some(x=>x.path==='cloud/selected'),false)
  assert.equal(a.state(),null)
  assert.match(a.nodes.main.innerHTML,/id="library"/)
  assert.deepEqual(a.messages,[])
})

test('auto refresh failure allows explicit retry or cached fallback, never overwrites the original plan',async()=>{
  for(const retry of [false,true]){
    const a=await app({fixtures(r){managed(r);r['cloud/scan'].ok=false}})
    assert.equal(a.state(),null)
    assert.equal(a.requests.some(x=>x.path==='cloud/selected'),false)
    assert.match(a.nodes.main.innerHTML,/data-act="welcomeCached"/)
    if(retry){
      a.replies['cloud/scan'].ok=true
      await a.click('welcomeScan')
      const calls=a.requests.filter(x=>x.path==='cloud/scan')
      assert.equal(calls.length,2)
      assert.deepEqual(JSON.parse(calls[1].opts.body),{keyword:'',include_qxkc:false})
      assert.deepEqual(a.state().fixed,['4'])
    }else{
      await a.click('welcomeCached')
      assert.match(a.nodes.main.innerHTML,/id="library"/)
      assert.equal(a.state(),null)
    }
    assert.deepEqual(a.messages,[])
  }
})

test('managed change of user or campus during selected lookup cannot write or reveal the plan',async()=>{
  for(const changed of [{student_code:'other'},{campus:'2'},{connected:false}]){
    const a=await app({fixtures:managed,onRequest(path,r){
      if(path==='cloud/selected')Object.assign(r['auth/status'],changed)
    }})
    assert.equal(a.state(),null)
    assert.doesNotMatch(a.nodes.main.innerHTML,/id="library"|welcomeCached|welcomeEnter/)
    assert.deepEqual(a.messages,[])
  }
})

test('offline sample, local startup only, no real submission controls',async()=>{
  const a=await app({demo:true})
  assert.deepEqual(a.requests.map(r=>r.path).sort(),['auth/status','catalog','clock','pending','state'])
  assert.ok(a.requests.every(r=>!r.opts.method))
  assert.match(a.nodes.header.innerHTML,/离线示例/)
  await a.click('nav','1')
  assert.doesNotMatch(a.nodes.main.innerHTML,/data-act="live/)
  await a.click('liveNow')
  await a.click('confirmLive')
  assert.equal(a.messages.length,0)
  await a.click('dry')
  assert.deepEqual(a.messages[0],{type:'rehearse',dry_run:true,groups:[['1','2'],['3']],delay:350,
    fixed:[],credit_limit:null,catalog_id:'catalog'})
  await a.message({type:'done',live:false,ms:102})
  a.replies.catalog.demo=false
  await a.click('reload')
  assert.equal(a.events.reloaded,true)
})

test('empty plan renders, and a backup conflict blocks rehearsal and real confirmation alike',async()=>{
  const a=await app({empty:true})
  await a.click('nav','1')
  assert.match(a.nodes.main.innerHTML,/先在排课页/)
  await a.click('dry')
  assert.equal(a.messages.length,0)
  const b=await app({conflict:true})
  for(const action of ['dry','liveNow']){
    b.nodes.dialog.innerHTML=''
    await b.click(action)
    assert.match(b.nodes.dialog.innerHTML,/撞课/)
    assert.doesNotMatch(b.nodes.dialog.innerHTML,/confirmLive/)
    assert.equal(b.messages.length,0)
  }
})

test('sync of an old pending public wish updates the command view without putting it back in the queue',async()=>{
  const a=await app({stored:{scope_id:'scope',plans:[{name:'我的方案',groups:[['4'],['3']]}]},
    fixtures(r){r.pending.items=[{cid:'3'}]}})
  a.replies['cloud/selected']={ok:true,class_ids:['4'],wish_ids:['3'],unresolved_ids:[],pending_items:[],
    items:[{class_id:'3',batch_type:'01',wish:'2'}]}
  await a.click('nav','1')
  await a.click('syncSelected')
  assert.deepEqual(a.state().registered,['3'])
  assert.deepEqual(a.state().fixed,['4'])
  assert.equal(a.requests.find(r=>r.path==='cloud/selected').opts.method,'POST')
  assert.match(a.nodes.main.innerHTML,/已登记志愿 1 班/)
  assert.match(a.nodes.main.innerHTML,/志愿已登记/)
  assert.match(a.nodes.main.innerHTML,/志愿 2/)
  assert.deepEqual(a.state().wishes,{})
  await a.click('liveGeneral')
  assert.doesNotMatch(a.nodes.dialog?.innerHTML||'',/confirmLive/)
  assert.deepEqual(a.messages,[])
})

test('timed submission requires confirmation, sends scope-specific goals and earliest opening, separates wishes',async()=>{
  const a=await app()
  await a.click('nav','3')
  assert.match(a.nodes.main.innerHTML,/creditLimit/)
  await a.events.change({target:{dataset:{bind:'creditLimit'},type:'number',value:'18.5',validity:{}}})
  await a.click('syncSelected')
  assert.deepEqual(a.state().fixed,['4'])
  assert.deepEqual(a.state().registered,[])
  assert.equal(a.state().scope_id,'scope')
  await a.click('liveArm')
  assert.equal(a.messages.length,0)
  assert.match(a.nodes.dialog.innerHTML,/2020-01-01/)
  await a.click('confirmLive')
  assert.equal(a.messages.length,1)
  const [msg]=a.messages
  assert.deepEqual(msg.groups,[['1','2'],['3']])
  assert.deepEqual(msg.fixed,['4'])
  assert.equal(msg.credit_limit,18.5)
  assert.equal(msg.catalog_id,'catalog')
  assert.deepEqual(msg.options,{mode:'live_arm',begin_time:'2020-01-01 10:00:00'})
  await a.message({type:'verified',class_ids:[],wish_ids:['3'],pending_ids:['1']})
  assert.deepEqual(a.state().fixed,['4'])
  assert.deepEqual(a.state().registered,['3'])
  a.replies.pending.items=[{cid:'1',reason:'结果不明确'}]
  await a.message({type:'done',live:true,ms:102})
  assert.match(a.nodes.main.innerHTML,/结果不明确/)
  assert.doesNotMatch(a.nodes.main.innerHTML,/releasePending/)
  await a.click('liveNow')
  await a.click('confirmLive')
  assert.equal(a.messages.length,1)
  a.replies.reconcile.items=[{cid:'1',can_release:true}]
  await a.click('reconcile')
  assert.match(a.nodes.main.innerHTML,/releasePending/)
  await a.click('releasePending','1')
  assert.deepEqual(JSON.parse(a.requests.find(r=>r.path==='release').opts.body),{cid:'1',confirmed:true})
  assert.equal(a.messages.length,1)
  await a.click('liveNow')
  await a.click('confirmLive')
  assert.equal(a.messages.length,2,'an unrelated released course remains available')
  assert.deepEqual(a.messages[1].groups,[['1','2']],'registered wishes must not be submitted again')
})

test('pre-opening confirmation can defer only eligibility and rejects mixed starts',async()=>{
  const prepare=(year=2090,mixed=false,conflict=false)=>app({setup({courses,batches}){
    Object.assign(courses['2'],{can_select:'',is_conflict:conflict,review_reasons:['缺少可选标记']})
    batches.forEach(b=>b.begin_time=b.begin_time.replace('2020',year))
    if(!mixed)batches[1].begin_time=batches[0].begin_time
  }})
  const action=async(a,act='liveArm')=>{
    await a.click(act)
    return a.nodes.dialog.innerHTML.includes('confirmLive')
  }
  assert.equal(await action(await prepare(2020),'liveNow'),false)
  assert.equal(await action(await prepare(2020)),false)
  assert.equal(await action(await prepare(2090,true)),false)
  assert.equal(await action(await prepare(2090,false,true)),false)
  const a=await prepare()
  assert.equal(await action(a,'liveNow'),false)
  assert.equal(await action(a),true)
  assert.match(a.nodes.dialog.innerHTML,/开选后复核资格/)
  assert.equal(a.messages.length,0)
  await a.click('confirmLive')
  assert.equal(a.messages[0].options.mode,'live_arm')
})

test('seat notifications never submit, and only exact verified classes become fixed',async()=>{
  const a=await app()
  await a.click('radar','1')
  await a.click('nav','2')
  await a.click('probeRadar')
  assert.match(a.nodes.main.innerHTML,/核对并提交/)
  assert.equal(a.messages.length,0)
  await a.click('snatchOne','1')
  assert.equal(a.messages.length,0)
  await a.click('confirmLive')
  assert.deepEqual(a.messages[0].groups,[['1']])
  await a.message({type:'verified',class_ids:['1'],wish_ids:['3'],pending_ids:[]})
  assert.deepEqual(a.state().fixed,['1'])
  assert.deepEqual(a.state().registered,['3'])
})

test('old plan, fixed courses and watch list survive a changed catalog without promoting backups', async()=>{
  const stored={scope_id:'scope',active:0,plans:[{name:'待恢复',groups:[['missing','1']]},
    {name:'保留方案',groups:[['2']]}],fixed:['unknown','4'],radar:['old','3']}
  const a=await app({stored})
  assert.match(a.nodes.dialog.innerHTML,/导出原方案 · 待恢复/)
  assert.match(a.nodes.dialog.innerHTML,/workbench_state_scope_previous/)
  assert.match(a.nodes.main.innerHTML,/保留方案/)
  await a.click('dry')
  assert.equal(a.messages.length,0)
  await a.click('radar','1')
  assert.deepEqual(a.state().recovery.plans,[stored.plans[0]])
  assert.deepEqual(a.state().recovery.fixed,['unknown'])
  assert.deepEqual(a.state().recovery.radar,['old'])
  assert.deepEqual(a.state().plans[a.state().active].groups,[])
  assert.deepEqual(a.state().fixed,['4'])
  assert.deepEqual(a.state().radar,['3','1'])
  const b=await app()
  delete b.replies.catalog.courses['1']
  b.replies.catalog.catalog_id='new'
  await b.click('reload')
  assert.match(b.nodes.dialog.innerHTML,/隔离/)
  assert.match(b.nodes.main.innerHTML,/待重新核对/)
})

test('unresolved class cannot become fixed through pending refresh or unlock until a clean sync',async()=>{
  const a=await app()
  a.replies['cloud/selected']={ok:true,class_ids:['4'],wish_ids:['3'],unresolved_ids:['4','3','6']}
  await a.click('syncSelected')
  assert.match(a.nodes.main.innerHTML,/需要人工核对/)
  assert.deepEqual(a.state().fixed,[])
  assert.deepEqual(a.state().registered,[])
  a.replies.reconcile={items:[],verified:['4'],wishes:['3']}
  await a.click('reconcile')
  assert.deepEqual(a.state().fixed,[])
  assert.deepEqual(a.state().registered,[])
  await a.click('syncSelected')
  await a.click('liveArm')
  await a.click('confirmLive')
  assert.equal(a.messages.length,0)
  a.replies['cloud/selected']={ok:true,class_ids:['4'],wish_ids:[],unresolved_ids:[]}
  await a.click('syncSelected')
  assert.deepEqual(a.state().fixed,['4'])
  assert.deepEqual(a.state().unresolved,[])
  await a.click('liveNow')
  await a.click('confirmLive')
  assert.equal(a.messages.length,1)
})

const stageTarget={enabled:false,phase:'off',detail:'已找到预选志愿',course_name:'动画 <测试>',teacher:'张老师',
  class_id:'009',course_number:'00123',can_enable:true,opens_at:'2027-01-04 10:00:00',ends_at:'2027-01-08 10:00:00',revision:'v1'}
function stageFixture(r,target=stageTarget){
  Object.assign(r['auth/status'],{managed_edge:true,campus:'1',stage2:target})
  r.stage2={ok:true,stage2:target}
}
test('fresh managed login discovers the official wish without adding it or reloading',async()=>{
  const target={...stageTarget,class_id:'3',course_number:'B'}
  const a=await app({empty:true,fixtures(r){
    managed(r)
    r.catalog.complete=false
    r.catalog.needs_scan=true
    r['cloud/selected']={ok:true,class_ids:[],wish_ids:['3'],unresolved_ids:[],pending_items:[],
        items:[{batch_type:'01',class_id:'3',wish:'1'}]}
    r.stage2={ok:true,stage2:null}
  },onRequest(path,r,opts){
    if(path==='cloud/scan'){
      r['auth/status'].auto_scan=false
      Object.assign(r.catalog,{complete:true,needs_scan:false})
    }
    if(path==='state'&&opts.method==='PUT'&&JSON.parse(opts.body).registered.includes('3'))
      stageFixture(r,target)
  }})
  assert.deepEqual(a.state().registered,['3'])
  assert.deepEqual(a.state().plans[0].groups,[])
  assert.ok(a.nodes.main.innerHTML.includes('第二阶段自动补选'))
  assert.match(a.nodes.main.innerHTML,/data-act="nav" data-id="2"/)
  await a.click('nav','2')
  assert.ok(a.nodes.main.innerHTML.includes('data-act="stage2Start" data-id="3"'))
  assert.match(a.nodes.main.innerHTML,/未启用/)
  await a.click('stage2Start','3')
  assert.match(a.nodes.dialog.innerHTML,/明确落选/)
  await a.click('close')
  assert.equal(a.requests.some(x=>x.path==='stage2'&&x.opts.method==='POST'),false)
  assert.deepEqual(a.messages,[])
  assert.ok(!a.events.reloaded)
})

test('official resync adds and removes the automatic follow-up card while the planner stays unchanged',async()=>{
  const a=await app({empty:true,fixtures:r=>stageFixture(r,null)})
  await a.click('nav','1')
  a.replies['cloud/selected']={ok:true,class_ids:[],wish_ids:['3'],unresolved_ids:[],
    items:[{batch_type:'01',class_id:'3',wish:'1'}]}
  stageFixture(a.replies,{...stageTarget,class_id:'3',course_number:'B'})
  await a.click('syncSelected')
  assert.ok(a.nodes.main.innerHTML.includes('第二阶段自动补选'))
  await a.click('nav','2')
  assert.ok(a.nodes.main.innerHTML.includes('data-act="stage2Start"'))
  stageFixture(a.replies,null)
  a.replies['cloud/selected']={ok:true,class_ids:[],wish_ids:[],unresolved_ids:[],items:[]}
  await a.click('syncSelected')
  assert.ok(!a.nodes.main.innerHTML.includes('data-act="stage2Start"'))
  assert.deepEqual(a.state().plans[0].groups,[])
  assert.equal(a.requests.some(x=>x.path==='stage2'&&x.opts.method==='POST'),false)
  assert.deepEqual(a.messages,[])
})
test('second-stage monitoring is separate from the ordinary radar and requires a matching explicit confirmation',async()=>{
  const a=await app({fixtures:stageFixture})
  await a.click('nav','1')
  assert.match(a.nodes.main.innerHTML,/第二阶段自动补选/)
  assert.match(a.nodes.main.innerHTML,/data-act="nav" data-id="2"/)
  await a.click('nav','2')
  assert.match(a.nodes.main.innerHTML,/动画 &lt;测试&gt;/)
  assert.match(a.nodes.main.innerHTML,/009/)
  assert.match(a.nodes.main.innerHTML,/2027-01-04 10:00/)
  assert.match(a.nodes.main.innerHTML,/data-act="stage2Start"/)
  await a.click('stage2Confirm','009')
  await a.click('stage2Start','009')
  assert.match(a.nodes.dialog.innerHTML,/张老师/)
  assert.match(a.nodes.dialog.innerHTML,/00123/)
  assert.match(a.nodes.dialog.innerHTML,/明确落选/)
  await a.click('close')
  await a.click('stage2Confirm','009')
  assert.deepEqual(a.requests.filter(x=>x.path==='stage2'),[])
  await a.click('stage2Start','009')
  a.replies.stage2.stage2={...stageTarget,enabled:true,phase:'waiting',revision:'v2'}
  await a.click('stage2Confirm','009')
  await a.click('stage2Confirm','009')
  await a.click('nav','2')
  assert.match(a.nodes.main.innerHTML,/data-act="stage2Stop"/)
  assert.match(a.nodes.main.innerHTML,/确认落选后每 1 秒检查原班余量/)
  assert.match(a.nodes.main.innerHTML,/开始巡航/)
  a.replies.stage2.stage2={...stageTarget,phase:'stopped',revision:'v3'}
  await a.click('stage2Stop','009')
  const calls=a.requests.filter(x=>x.path==='stage2')
  assert.deepEqual(calls.map(x=>x.opts.method),['POST','POST'])
  assert.deepEqual(calls.map(x=>JSON.parse(x.opts.body)),[
    {enabled:true,class_id:'009',revision:'v1'},{enabled:false,class_id:'009',revision:'v2'}])
  assert.deepEqual(a.messages,[])
})

test('second-stage refresh is read-only, protects against stale confirmations and leaves other controls intact',async()=>{
  const a=await app({fixtures:stageFixture})
  const poll=a.intervals.get(12000)
  await poll()
  assert.equal(a.requests.some(x=>x.path==='stage2'),false)
  await a.click('nav','2')
  await a.click('stage2Start','009')
  const before=a.nodes.main.innerHTML
  a.replies.stage2.stage2={...stageTarget,can_enable:false,phase:'selected',detail:'正式课表已选中',revision:'v2'}
  await poll()
  assert.equal(a.nodes.main.innerHTML,before)
  assert.match(a.nodes['#stage2Card'].innerHTML,/正式课表已选中/)
  assert.doesNotMatch(a.nodes['#stage2Card'].innerHTML,/data-act="stage2Start"/)
  await a.click('stage2Confirm','009')
  await a.click('nav','1')
  assert.match(a.nodes.main.innerHTML,/已选中/)
  await poll()
  await a.click('nav','3')
  await poll()
  assert.deepEqual(a.requests.filter(x=>x.path==='stage2').map(x=>x.opts.method||'GET'),['GET','GET'])
  assert.deepEqual(a.messages,[])
})

test('ordinary, demonstration and non-managed sessions never activate the second-stage controls',async()=>{
  for(const options of [{},{demo:true,fixtures:stageFixture},{fixtures:r=>{r['auth/status'].stage2=stageTarget}},
      {fixtures:r=>stageFixture(r,null)}]){
    const a=await app(options)
    for(const page of ['1','2']){
      await a.click('nav',page)
      assert.doesNotMatch(a.nodes.main.innerHTML,/第二阶段自动补选/)
      await a.intervals.get(12000)?.()
    }
    await a.click('stage2Start','009')
    await a.click('stage2Confirm','009')
    await a.click('stage2Stop','009')
    assert.deepEqual(a.requests.filter(x=>x.path==='stage2'),[])
    assert.deepEqual(a.messages,[])
  }
})

test('a monitored course is excluded from regular live submissions including other sections',async()=>{
  const a=await app({fixtures:r=>stageFixture(r,{...stageTarget,course_number:'B',enabled:true,phase:'watching'})})
  await a.click('liveGeneral')
  assert.doesNotMatch(a.nodes.dialog?.innerHTML||'',/confirmLive/)
  await a.click('liveNow')
  await a.click('confirmLive')
  assert.deepEqual(a.messages[0].groups,[['1','2']])
})

test('a status error cannot remove duplicate protection after the course has been selected',async()=>{
  const a=await app({fixtures:r=>stageFixture(r,{...stageTarget,course_number:'B',can_enable:false,phase:'selected'})})
  await a.click('nav','2')
  a.replies.stage2={ok:false}
  await a.intervals.get(12000)()
  assert.match(a.nodes['#stage2Card'].innerHTML,/无法更新/)
  await a.click('liveGeneral')
  assert.doesNotMatch(a.nodes.dialog?.innerHTML||'',/confirmLive/)
  assert.deepEqual(a.messages,[])
})

test('a target becoming active while an ordinary confirmation is open prevents the stale submission',async()=>{
  const a=await app({fixtures:stageFixture})
  await a.click('nav','1')
  await a.click('liveGeneral')
  assert.match(a.nodes.dialog.innerHTML,/confirmLive/)
  a.replies.stage2.stage2={...stageTarget,course_number:'B',enabled:true,phase:'checking'}
  await a.intervals.get(12000)()
  await a.click('confirmLive')
  assert.deepEqual(a.messages,[])
})

test('a second-stage round change waits for the user to close an open editor before refreshing',async()=>{
  const a=await app({fixtures:stageFixture})
  await a.click('nav','2')
  await a.click('stage2Start','009')
  await a.message({type:'stage2_refresh'})
  assert.ok(!a.events.reloaded)
  await a.click('close')
  await a.intervals.get(12000)()
  assert.ok(a.events.reloaded)
  assert.deepEqual(a.messages,[])
})

test('failed or partial cloud reading is never replaced with catalog deltas',async()=>{
  for(const flags of [{live:false},{live:true,partial:true}]){
    const a=await app()
    await a.click('radar','1')
    await a.click('nav','2')
    Object.assign(a.replies['cloud/capacities'],flags)
    a.replies.catalog.courses['1'].selected=12
    await a.click('probeRadar')
    assert.match(a.nodes.main.innerHTML,/余量数据失效/)
    assert.match(a.nodes.main.innerHTML,/上次 40 \/ 40/)
    assert.doesNotMatch(a.nodes.main.innerHTML,/核对并提交/)
    assert.equal(a.requests.filter(r=>r.path==='catalog').length,1)
    Object.assign(a.replies['cloud/capacities'],{live:true,partial:false})
    await a.click('probeRadar')
    assert.doesNotMatch(a.nodes.main.innerHTML,/余量数据失效/)
    assert.doesNotMatch(a.nodes.main.innerHTML,/余量 0 →/)
    assert.match(a.nodes.main.innerHTML,/30 \/ 40/)
  }
})

test('missing and malformed counts do not imply availability or trigger a first alert',async()=>{
  for(const bad of [null,undefined,'',false,'?','  ',-1,1.2]){
    assert.equal(seatLeft({selected:bad,capacity:40}),null)
    assert.equal(seatLeft({selected:0,capacity:bad}),null)
  }
  assert.equal(seatLeft({selected:'0',capacity:'40'}),40)
  const a=await app({missing:true})
  assert.match(a.nodes.main.innerHTML,/余量未知/)
  await a.events.change({target:{dataset:{bind:'open'},type:'checkbox',checked:true}})
  assert.match(a.nodes.main.innerHTML,/没有符合条件的课程/)
  await a.click('radar','1')
  await a.click('nav','2')
  assert.match(a.nodes.main.innerHTML,/余量未知/)
  assert.doesNotMatch(a.nodes.main.innerHTML,/核对并提交/)
  await a.click('probeRadar')
  assert.doesNotMatch(a.nodes.main.innerHTML,/余量 0 →/)
})
