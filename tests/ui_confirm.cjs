/* Local browser regression. No personal profile, school session or remote service. */
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const {once}=require('node:events')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const os=require('node:os')
const project=path.resolve(__dirname,'..')
const out=fs.mkdtempSync(path.join(process.env.JNU_QA_DIR||os.tmpdir(),'confirm-'))
const py=String.raw`
import sys, pathlib, json, time
sys.path[:0]=['.','_deps']
root=pathlib.Path(sys.argv[1])
blocked=[]
def audit(event,args):
    if event in ('socket.connect','socket.bind','socket.sendto','socket.getaddrinfo','socket.gethostbyname'):
        address=args[0] if event in ('socket.getaddrinfo','socket.gethostbyname') else args[1]
        host=address[0] if isinstance(address,tuple) else address
        if host not in ('127.0.0.1','::1'):
            blocked.append(event)
            raise PermissionError('Only local test services are allowed')
    if event in ('subprocess.Popen','os.startfile','os.system'):
        raise PermissionError('No extra processes in the test service')
sys.addaudithook(audit)
import asyncio, requests, aiohttp, fusion, verification
from types import SimpleNamespace
from tests.test_fusion import fixture, result
import workbench_server as wb
def forbidden(*args,**kwargs):
    blocked.append('HTTP')
    raise AssertionError('External transport is disabled')
requests.sessions.Session.request=forbidden
aiohttp.ClientSession._request=forbidden
wb.browsers=lambda: []
student,cat=fixture()
for b,c in zip(student['electiveBatchList'],cat['batches']):
    b['beginTime']=c['begin_time']='2021-01-01 00:00:00'
    b['endTime']=c['end_time']='2050-01-01 00:00:00'
for cid,c in cat['courses'].items():
    c.update(teacher='Teacher '+cid,selected=5,capacity=25,exam_time='',nature='test')
cat['reference']=['001','002','003','004']
catalog=root/'catalog.json'
catalog.write_text(json.dumps(cat),'utf-8')
mgr=wb.AuthManager()
mgr.auth=SimpleNamespace(student_code=student['code'],campus='1',offset=0,student_name='Fictitious')
mgr.student_data=student
mgr.checked=time.monotonic()
mgr.revalidate=lambda:student
log=root/'attempts.json'
sent=[]
async def fake_send(session,auth,course,wish):
    assert auth is mgr.auth
    cid=course['class_id']
    sent.append(cid)
    log.write_text(json.dumps(sent),'utf-8')
    return 'full' if cid=='001' else 'accepted'
def fake_read(auth,batch,kind):
    assert auth is mgr.auth
    assert (batch,kind) in (('R','02'),('V','01'))
    rows=['002','003'] if batch=='R' else ['004']
    return [result(cid,batch) for cid in rows if cid in sent]
fusion.send_one=fake_send
fusion.read_results=wb.read_results=verification.read_results=fake_read
async def main():
    sock=wb.bind(0)
    app=wb.create_app(root/'state.json',catalog,manager=mgr)
    runner=wb.web.AppRunner(app)
    await runner.setup()
    await wb.web.SockSite(runner,sock).start()
    print(sock.getsockname()[1],flush=True)
    await asyncio.to_thread(sys.stdin.readline)
    await runner.cleanup()
    assert not blocked, blocked
asyncio.run(main())
`
const server=spawn('python',['-I','-B','-u','-c',py,out],{
  cwd:project,windowsHide:true,stdio:['pipe','pipe','inherit']
})
const finished=once(server,'exit')
server.stdin.on('error',()=>{})

async function check(){
  const [chunk]=await Promise.race([
    once(server.stdout,'data'),
    finished.then(([code])=>{throw Error('Fixture startup failed: '+code)})
  ])
  const port=Number(chunk.toString().trim())
  assert(Number.isInteger(port)&&port>0&&port<65536)
  const origin='http://127.0.0.1:'+port, addr='ws://127.0.0.1:'+port+'/ws'
  const browser=await chromium.launch({channel:'msedge',headless:true,args:[
    '--disable-background-networking','--disable-sync','--no-first-run',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'
  ]})
  try{
    const ctx=await browser.newContext({viewport:{width:1440,height:900},serviceWorkers:'block'})
    const errors=[],sent=[],received=[],saved=[]
    const allowed=new Set(['/api/catalog','/api/state','/api/clock','/api/auth/status','/api/pending'])
    await ctx.route('**/*',route=>{
      const req=route.request(),url=new URL(req.url())
      if(url.origin!==origin || (url.pathname.startsWith('/api/')&&!allowed.has(url.pathname))
          ||(req.method()!=='GET'&&!(url.pathname==='/api/state'&&req.method()==='PUT'))){
        errors.push('Blocked browser request '+url.pathname)
        return route.abort()
      }
      return route.continue()
    })
    await ctx.addInitScript(expected=>{
      const Native=window.WebSocket
      window.WebSocket=class extends Native {
        constructor(url,...args){
          if(String(url)!==expected)throw Error('Blocked non-local WebSocket')
          super(url,...args)
        }
      }
    },addr)
    const page=await ctx.newPage()
    page.setDefaultTimeout(7500)
    page.on('pageerror',e=>errors.push(e.message))
    page.on('response',r=>{
      if(!r.ok())errors.push(r.status()+' '+r.url())
      if(r.ok()&&r.request().method()==='PUT')saved.push(r.request().postDataJSON())
    })
    page.on('websocket',ws=>{
      if(ws.url()!==addr)errors.push('Unexpected socket')
      ws.on('framesent',e=>sent.push(JSON.parse(e.payload)))
      ws.on('framereceived',e=>received.push(JSON.parse(e.payload)))
    })
    const click=act=>page.locator('[data-act="'+act+'"]:visible').first().click()
    const attempts=path.join(out,'attempts.json')
    await page.goto(origin+'/')
    await page.locator('header').getByText(/已验证/).waitFor()
    await click('command')
    await click('liveNow')
    const dialog=page.locator('dialog[open]')
    await dialog.getByText('确认提交选课',{exact:true}).waitFor()
    for(const cid of ['001','002','003','004'])assert.ok((await dialog.innerText()).includes(cid))
    await page.screenshot({path:path.join(out,'BeforeConfirm.png')})
    await dialog.getByRole('button',{name:'取消',exact:true}).click()
    await dialog.waitFor({state:'hidden'})
    assert.deepEqual(sent,[])
    assert.equal(fs.existsSync(attempts),false)
    await click('liveNow')
    await dialog.getByText('确认立即提交',{exact:true}).waitFor()
    assert.deepEqual(sent,[])
    const savedState=page.waitForResponse(r=>r.url()===origin+'/api/state'&&r.request().method()==='PUT'&&r.ok())
    await click('confirmLive')
    await savedState
    await page.getByText(/实操结束/).first().waitFor()
    await page.locator('.verify summary').filter({hasText:/已选 2 班 · 已登记志愿 1 班/}).waitFor()
    assert.equal(sent.length,1)
    assert.equal(sent[0].type,'snatch')
    assert.equal(sent[0].confirm_live,true)
    assert.equal(sent[0].options.mode,'live_now')
    assert.deepEqual(sent[0].groups,[['001','002'],['003'],['004']])
    assert.deepEqual(JSON.parse(fs.readFileSync(attempts,'utf8')),['001','002','003','004'])
    const verdict=received.find(m=>m.type==='verified')
    assert.deepEqual([...verdict.class_ids].sort(),['002','003'])
    assert.deepEqual(verdict.wish_ids,['004'])
    assert.deepEqual(verdict.pending_ids,[])
    assert.deepEqual([...saved.at(-1).fixed].sort(),['002','003'])
    assert.deepEqual(saved.at(-1).registered,['004'])
    const rows=(await page.locator('table tbody tr').allTextContents()).map(s=>s.replace(/\s+/g,' '))
    assert.match(rows[0],/002.*P2 已核实选中/)
    assert.match(rows[1],/003.*P1 已核实选中/)
    assert.match(rows[2],/004.*志愿已登记/)
    await page.locator('.verify summary').click()
    await page.screenshot({path:path.join(out,'Confirmed.png')})
    await page.goto('about:blank')
    await ctx.close()
    assert.deepEqual(errors,[])
    console.log('PASS local-only cancel / confirm / fallback / verified courses / wishes',out)
  }finally{await browser.close()}
}
check().catch(err=>{console.error(err);process.exitCode=1}).finally(async()=>{
  server.stdin.end('\n')
  const [code]=await finished
  if(code!==0)process.exitCode=1
})
