// Local-only fixtures. There is no network transport in this sandbox.
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'
const source=readFileSync(new URL('../school_request.js',import.meta.url),'utf8')
const target='https://jwxk.jnu.edu.cn'
function model({origin=target,login=false,fail=false}={}){
  const calls=[],tab={}
  const run=vm.runInNewContext('('+source+')',{
    location:{origin},top:tab,self:tab,document:{querySelector:()=>login},
    URLSearchParams,AbortSignal,
    sessionStorage:{getItem:k=>k==='studentInfo'?JSON.stringify({code:'S1',campus:'1',electiveBatch:{code:'R'}}):null},
    async fetch(url,options){
      calls.push({url,options})
      if(fail)throw Error('simulated lost reply')
      return {ok:true,headers:{get:()=>null},json:async()=>({code:'1',msg:'queued',data:{code:'S1',campus:'1',phone:'not-returned'}})}
    }
  })
  return {calls,run}
}
const form=(overrides={})=>({op:'volunteer.do',account:'S1',campus:'1',
  body:{addParam:JSON.stringify({data:{operationType:'1',studentCode:'S1',campus:'1',teachingClassId:'0012',isMajor:'1',...overrides}})}})
test('Only verified account, same campus, add operation, no redirects',async()=>{
  const {calls,run}=model()
  for (const bad of [form({operationType:'2'}),form({studentCode:'S2'}),form({campus:'2'}),{...form(),account:''},{...form(),op:'delete'},{...form(),campus:'2'}])assert.ok((await run(bad)).error)
  assert.equal(calls.length,0)
  const reply=await run(form())
  assert.equal(calls.length,1)
  assert.equal(calls[0].options.redirect,'error')
  assert.equal(calls[0].options.mode,'same-origin')
  assert.deepEqual(Object.keys(reply.data).sort(),['code','msg'])
})
test('A lost response does not trigger a duplicate application',async()=>{
  const {calls,run}=model({fail:true})
  assert.equal((await run(form())).error,'network')
  assert.equal(calls.length,1)
})
test('No requests from the login form or any other site',async()=>{
  for (const args of [{login:true},{origin:'https://example.invalid'}]){
    const {calls,run}=model(args)
    assert.equal((await run(form())).error,'pending')
    assert.equal(calls.length,0)
  }
})
test('Student verification returns only allowed school fields',async()=>{
  const {calls,run}=model()
  const result=await run({op:'student',body:{},account:''})
  assert.equal(calls.length,1)
  assert.deepEqual(Object.keys(result.data).sort(),['campus','code','electiveBatchList'])
})
test('Unsuccessful history is read-only, bound to the current batch and never acknowledged',async()=>{
  const {calls,run}=model()
  const msg={op:'unsuccessful.do',account:'S1',campus:'1'}
  const body={studentCode:'S1',electiveBatchCode:'R',isRead:'0'}
  for(const x of [{studentCode:'S2'},{electiveBatchCode:'OLD'},{isRead:'2'},{isRead:true}])
    assert.ok((await run({...msg,body:{...body,...x}})).error)
  assert.ok((await run({...msg,op:'submit/unsuccessful.do',body})).error)
  assert.equal(calls.length,0)
  for (const isRead of ['0','1']) {
    await run({...msg,body:{...body,isRead,wids:'ignored'}})
    const call=calls.at(-1)
    assert.equal(call?.options.method,'GET')
    assert.equal(call?.options.body,undefined)
    const url=new URL(call.url)
    assert.equal(url.pathname,'/xsxkapp/sys/xsxkapp/elective/unsuccessful.do')
    assert.deepEqual(Object.fromEntries(url.searchParams),{...body,isRead})
  }
  assert.equal(calls.length,2)
})
