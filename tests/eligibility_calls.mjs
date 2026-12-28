// Offline bridge fixtures only. The VM has no connection to a school or browser.
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'

const source=readFileSync(new URL('../school_request.js',import.meta.url),'utf8')
const origin='https://jwxk.jnu.edu.cn'
const request={op:'canchoose',account:'S1',campus:'1',
  body:{teachingClassId:'005',electiveBatchCode:'B'}}
const identity='学生:S1,教学班:005'
const batch='选课轮次为:测试'
const allowed='通识教育选修课:可以选课'
const minor='辅修学士学位课程:学生没有方案,不能选课'
const student={code:'S1',campus:'1'}
const reply=(fields={})=>({code:'1',msg:'private-message',data:{
  studentCode:'S1',campus:'1',electiveBatchCode:'B',isMajor:'1',
  teachingClassType:'XGXK',reasonList:[identity,batch,allowed,minor],
  studentName:'private-name',...fields
}})
function model(raw,{site=origin,login=false,offline=false}={}){
  const calls=[],tab={}
  const run=vm.runInNewContext('('+source+')',{
    location:{origin:site},top:tab,self:tab,document:{querySelector:()=>login},
    URLSearchParams,AbortSignal,
    sessionStorage:{getItem:k=>k==='studentInfo'?JSON.stringify(student):null},
    async fetch(url,options){
      calls.push({url:new URL(url),options})
      if(offline)throw Error('fixture: unavailable')
      return {ok:true,headers:{get:()=>null},json:async()=>raw}
    }
  })
  return {calls,run}
}
function filtered(result){
  assert.doesNotMatch(JSON.stringify(result),/private-name|private-message|reasonList|学生:|教学班:|选课轮次|studentCode|electiveBatchCode|学生没有方案/)
}
async function unresolved(raw){
  const {calls,run}=model(raw)
  const result=await run(request)
  assert.equal(calls.length,1)
  filtered(result)
  assert.ok(result.error || result.data?.canSelect==='', 'Unverified reply must stay unresolved')
}
test('Eligibility uses one same-origin GET for the verified student, class and round',async()=>{
  const {run,calls}=model(reply())
  const result=await run(request)
  assert.equal(calls.length,1)
  const [{url,options}]=calls
  assert.equal(url.origin,origin)
  assert.equal(url.pathname,'/xsxkapp/sys/xsxkapp/util/canchoose.do')
  assert.deepEqual([...url.searchParams.keys()].sort(),['jxbid','timestamp','xh','xklcdm'])
  assert.equal(url.searchParams.get('xh'),'S1')
  assert.equal(url.searchParams.get('jxbid'),'005')
  assert.equal(url.searchParams.get('xklcdm'),'B')
  assert.match(url.searchParams.get('timestamp'),/^\d+$/)
  assert.equal(options.method,'GET')
  assert.equal(options.body,undefined)
  assert.equal(options.redirect,'error')
  assert.equal(options.mode,'same-origin')
  assert.equal(options.cache,'no-store')
  filtered(result)
  assert.deepEqual(JSON.parse(JSON.stringify(result)),{
    data:{code:'1',isMajor:'1',teachingClassType:'XGXK',canSelect:'1'}
  })
})
test('The matched course category can deny selection even when another category allows it',async()=>{
  for(const denial of ['不能选课','不可以选课','本轮不允许选课']){
    const {run}=model(reply({reasonList:[identity,batch,'通识教育选修课:'+denial,'辅修学士学位课程:可以选课']}))
    const result=await run(request)
    filtered(result)
    assert.equal(result.data?.canSelect,'0')
  }
})
test('Official labels and punctuation are normalized without losing a zero-valued major flag',async()=>{
  const {run}=model(reply({teachingClassType:'FANKC',isMajor:'0',reasonList:[
    '学生： S1，教学班：005',batch,'方案内课程： 可以选课。','通选课：不能选课'
  ]}))
  const result=await run(request)
  filtered(result)
  assert.deepEqual(JSON.parse(JSON.stringify(result.data)),
    {code:'1',isMajor:'0',teachingClassType:'FANKC',canSelect:'1'})
})
test('No read is made from login, foreign site or an unbound account or campus',async()=>{
  for(const [options,changes] of [[{login:true},{}],[{site:'https://example.invalid'},{}],
      [{},{account:''}],[{},{account:'S2'}],[{},{campus:'2'}]]){
    const {run,calls}=model(reply(),options)
    assert.ok((await run({...request,...changes})).error)
    assert.equal(calls.length,0)
  }
})
test('Student, campus, batch, class and course category must match the result',async()=>{
  for(const changes of [{studentCode:'S2'},{campus:'9'},{electiveBatchCode:'C'},
      {teachingClassType:'FANKC'},{reasonList:['学生:S1,教学班:0050',batch,allowed]},
      {reasonList:['学生:S10,教学班:005',batch,allowed]}])await unresolved(reply(changes))
})
test('Malformed class and round identifiers never reach fetch',async()=>{
  for(const change of [{teachingClassId:'005&xh=S2'},{teachingClassId:['005']},
      {electiveBatchCode:''},{electiveBatchCode:'B#extra'},{electiveBatchCode:1}]){
    const {run,calls}=model(reply())
    assert.ok((await run({...request,body:{...request.body,...change}})).error)
    assert.equal(calls.length,0)
  }
})
test('Array-wrapped scalars and unknown eligibility flags are not valid evidence',async()=>{
  const valid=reply()
  await unresolved({...valid,code:['1']})
  for(const key of ['studentCode','campus','electiveBatchCode','isMajor','teachingClassType']){
    await unresolved(reply({[key]:[valid.data[key]]}))
  }
  for(const changes of [{isMajor:null},{isMajor:true},{isMajor:2},{isMajor:'unknown'},
      {isMajor:{}},{teachingClassType:'unknown'},{teachingClassType:null},
      {teachingClassType:'constructor'},{teachingClassType:'__proto__'}]){
    await unresolved(reply(changes))
  }
})
test('Missing, malformed, unrelated and ambiguous evidence never grants eligibility',async()=>{
  for(const raw of [null,{},reply({isMajor:'?'}),reply({reasonList:null}),
      reply({reasonList:allowed}),reply({reasonList:[identity,batch,minor]}),
      reply({reasonList:[identity,batch,'通识教育选修课:等待审核']}),
      reply({reasonList:[identity,batch,allowed,'通识教育选修课:不能选课']}),
      {...reply(),code:'0'}])await unresolved(raw)
})
test('An unreadable response remains unknown without retries or writes',async()=>{
  const {run,calls}=model(null,{offline:true})
  assert.ok((await run(request)).error)
  assert.deepEqual(calls.map(c=>c.options.method),['GET'])
})
