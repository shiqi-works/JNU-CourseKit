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
async function app({demo=false,empty=false,conflict=false,stored=null,missing=false,setup}={}) {
  const catalog={demo,scope_id:'scope',catalog_id:'catalog',campus:'示例',browsers:[],
    reference:empty?[]:['1','2','3'],courses:{
      1:course('1','A','一','02'),2:course('2','A',conflict?'三':'二','02'),
      3:course('3','B','三','01'),4:course('4','C','四','02')
    },batches:[{code:'01',type_code:'01',begin_time:'2020-01-01 10:00:00'},
      {code:'02',type_code:'02',begin_time:'2020-01-02 10:00:00'}]}
  if(missing)catalog.courses['1'].selected=null
  setup?.(catalog)
  const nodes={},events={},requests=[],messages=[]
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
  const mock={
    window:{addEventListener(){}},document:{querySelector:get,querySelectorAll:()=>[],body:get('body'),
      addEventListener:(evt,cb)=>{events[evt]=cb}},
    location:{host:'mock.invalid',reload(){events.reloaded=true}},confirm:()=>true,
    matchMedia:()=>({matches:false}),setTimeout:()=>0,setInterval:()=>0,
    WebSocket:class{constructor(){this.readyState=1;socket=this}
      send(text){messages.push(JSON.parse(text))}},
    fetch:async(url,opts={})=>{
      const path=url.slice(5)
      assert.ok(url.startsWith('/api/')&&Object.hasOwn(replies,path),url)
      requests.push({path,opts})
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
  return {nodes,events,requests,messages,replies,click,message,state:()=>record}
}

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
