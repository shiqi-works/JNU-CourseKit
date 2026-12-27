/* Offline first-use regression. The service only serves local assets and the
 * WebSocket handshake. Browser-side fixtures own every /api/ response. */
const {chromium}=require('playwright')
const {spawn}=require('node:child_process')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const os=require('node:os')
const {once}=require('node:events')
const root=path.resolve(__dirname,'..')
const out=fs.mkdtempSync(path.join(process.env.JNU_QA_DIR||os.tmpdir(),'ui-'))
const python=String.raw`
import sys,pathlib
sys.path[:0]=['.','_deps']
root=pathlib.Path(sys.argv[1])
forbidden=[]
def block(event,args):
    if event in ('socket.connect','socket.bind','socket.sendto','socket.getaddrinfo','socket.gethostbyname'):
        address=args[0] if event in ('socket.getaddrinfo','socket.gethostbyname') else args[1]
        host=address[0] if isinstance(address,tuple) else address
        if host not in ('127.0.0.1','::1'):
            forbidden.append(event)
            raise PermissionError('offline')
    if event in ('subprocess.Popen','os.startfile','os.system'):
        forbidden.append(event)
        raise PermissionError('No child processes in the test service')
sys.addaudithook(block)
import asyncio,requests,aiohttp
import workbench_server as wb
def deny_http(*args,**kwargs):
    forbidden.append('outbound HTTP')
    raise AssertionError('offline')
requests.sessions.Session.request=deny_http
aiohttp.ClientSession._request=deny_http
wb.browsers=lambda:[]
@wb.web.middleware
async def only_assets(request,handler):
    if request.path.startswith('/api/') or request.method!='GET':
        forbidden.append(request.path)
        raise wb.web.HTTPForbidden()
    return await handler(request)
async def start():
    s=wb.bind(0)
    app=wb.create_app(root/'state.json',root/'fake.json')
    app.middlewares.insert(0,only_assets)
    runner=wb.web.AppRunner(app)
    await runner.setup()
    await wb.web.SockSite(runner,s).start()
    print(s.getsockname()[1],flush=True)
    await asyncio.to_thread(sys.stdin.readline)
    await runner.cleanup()
    assert not forbidden, forbidden
asyncio.run(start(),loop_factory=asyncio.SelectorEventLoop)
`
const server=spawn('python',['-I','-B','-u','-c',python,out],
  {cwd:root,windowsHide:true,stdio:['pipe','pipe','inherit']})
const finished=once(server,'exit')
server.stdin.on('error',()=>{})

function mockCourse(cid,number,title,teacher,day){
  return {class_id:cid,course_number:number,course_name:title,teacher,
    time_place:'1-16周 星期'+day+' 第3节-第4节 测试教室',credit:'2',
    exam_time:'无考试',selected:16,capacity:40,is_full:false,can_select:'1',is_conflict:false,
    campus:'1',campus_name:'测试校区',batch_name:'模拟批次',batch_type:'02',batch_code:'mock',
    teaching_class_type:'FANKC',has_test:false,nature:'模拟课程',department:'测试学院'}
}

async function test(){
  const [chunk]=await Promise.race([
    once(server.stdout,'data'),finished.then(([code])=>{throw Error('Local fixture exited '+code)})
  ])
  const port=Number(chunk.toString().trim())
  assert(Number.isInteger(port)&&port>0&&port<65536)
  const origin='http://127.0.0.1:'+port
  const browser=await chromium.launch({channel:'msedge',headless:true,args:[
    '--disable-background-networking','--disable-sync','--no-first-run',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'
  ]})
  console.log('QA',out)
  try {
    const ctx=await browser.newContext({viewport:{width:1440,height:900},serviceWorkers:'block'})
    const errors=[],actions=[],sent=[]
    let launched=false,connected=false,scanned=false,synced=false,state=null
    let loginStatus={retry:'idle'},windowChecks=0,stops=0
    let restore,restores=0,mode='',closedOnVerify=false
    const manualRestores=[]
    const courses={
      '001':mockCourse('001','A1','模拟课程甲','测试教师甲','一'),
      '002':mockCourse('002','B2','模拟课程乙','测试教师乙','二'),
      '003':mockCourse('003','B2','模拟课程乙','测试教师丙','三'),
    }
    const session=()=>({connected,restore,cdp_open:launched,source:connected?'cdp':'none',
      student_code:connected?'FICTITIOUS':'',student_name:connected?'测试同学':'',
      campus_name:connected?'测试校区':'',campus:connected?'1':'',clock_synced:false,
      server_offset_ms:0,last_verified_at:connected?'10:00:00':'',error:''})
    const catalog=()=>({
      demo:false,locked:!connected,needs_scan:!scanned,complete:scanned,
      courses:scanned?courses:{},reference:[],browsers:[],
      scope_id:scanned?'mock-scope':'locked',catalog_id:scanned?'mock-catalog':'',
      campus:scanned?'测试校区':'',updated:scanned?'10:01:00':'',
      batches:scanned?[{code:'mock',type_code:'02',name:'模拟批次',campus:'1',
        begin_time:'2021-01-01 00:00:00',end_time:'2050-01-01 00:00:00'}]:[]
    })
    await ctx.route('**/*',async route=>{
      const req=route.request(),url=new URL(req.url()),p=url.pathname,method=req.method()
      const reply=json=>route.fulfill({status:200,contentType:'application/json; charset=utf-8',body:JSON.stringify(json)})
      const deny=reason=>{errors.push(reason+' '+method+' '+p);return route.abort()}
      if(url.origin!==origin)return deny('Blocked off-host request')
      if(!p.startsWith('/api/'))return method==='GET'?route.continue():deny('Unexpected write')
      if(!connected&&['/api/catalog','/api/state'].includes(p))return deny('Unverified course access')
      switch(method+' '+p){
        case 'GET /api/auth/status':
          if(url.searchParams.get('window')==='1'){
            windowChecks++
            return reply(loginStatus)
          }
          return reply(session())
        case 'GET /api/catalog':return reply(catalog())
        case 'GET /api/clock':return reply({now:Date.now(),clock_synced:false,server_offset_ms:0})
        case 'GET /api/pending':return reply({items:[],verified:[],wishes:[]})
        case 'GET /api/state':return reply(scanned?state:null)
        case 'PUT /api/state':
          if(!scanned)return deny('Unexpected pre-scan state save')
          state=req.postDataJSON()
          return reply({saved:true})
        case 'POST /api/auth/launch-browser':
          launched=true
          actions.push('launch')
          loginStatus={gateway:'502',retry:'waiting',attempts:0,seconds:5}
          return reply({ok:true,auth:session(),message:'测试窗口已模拟打开，请返回验证本人会话'})
        case 'POST /api/auth/restore':
          restores++
          manualRestores.push(req.postDataJSON().manual)
          if(!mode)return deny('Unexpected startup restoration')
          if(mode==='direct'){
            restore='none'
            connected=true
            return reply(session())
          }
          restore='checking'
          loginStatus={restore,retry:'checking',gateway:'',attempts:0,seconds:0}
          return reply(session())
        case 'POST /api/auth/stop-retry':
          stops++
          loginStatus={...loginStatus,retry:'stopped',seconds:0}
          return reply(loginStatus)
        case 'POST /api/auth/refresh':
          if(!launched)return deny('Verification before launch')
          if(closedOnVerify){
            closedOnVerify=false
            return reply({...session(),connected:false,cdp_open:false,restore:'unavailable'})
          }
          connected=true
          actions.push('verify')
          return reply(session())
        case 'POST /api/cloud/scan':
          if(!connected)return deny('Scan before verification')
          scanned=true
          actions.push('scan')
          return reply({ok:true,scanned_count:3,total_catalog:3,updated:'10:01:00',keyword:''})
        case 'GET /api/cloud/selected':
        case 'POST /api/cloud/selected':
          if(!scanned)return deny('Read before scan')
          synced=true
          actions.push('sync')
          return reply({ok:true,class_ids:['001'],wish_ids:[],unresolved_ids:[],
            items:[{class_id:'001',course_name:'模拟课程甲',teacher:'测试教师甲',batch_code:'mock',batch_type:'02'}]})
        default:return deny('Unmocked API')
      }
    })
    await ctx.addInitScript(expected=>{
      const Native=window.WebSocket
      window.WebSocket=class extends Native {
        constructor(url,...args){
          if(String(url)!==expected)throw Error('Non-local WebSocket blocked')
          super(url,...args)
        }
        send(){throw Error('Onboarding must not send any task')}
      }
    },'ws://127.0.0.1:'+port+'/ws')
    const page=await ctx.newPage()
    page.setDefaultTimeout(8500)
    page.on('pageerror',e=>errors.push(e.message))
    page.on('websocket',ws=>ws.on('framesent',e=>sent.push(e.payload)))
    page.on('response',r=>{if(!r.ok())errors.push([r.status(),r.url()])})
    const button=act=>page.locator('[data-act="'+act+'"]:visible').first()
    const click=async (act,id=null)=>id===null?button(act).click():
      page.locator('[data-act="'+act+'"][data-id="'+id+'"]:visible').first().click()
    async function snap(name){
      await page.waitForTimeout(380)
      await page.screenshot({path:path.join(out,name+'.png')})
      console.log(name,await page.evaluate(()=>[...document.querySelectorAll('header,nav,main,.page,.center,.panel,.queue,.planner,dialog[open]')]
        .filter(x=>x.scrollWidth>x.clientWidth+3).map(x=>x.tagName+' '+x.className)))
    }
    async function noCourses(){
      assert.equal(await page.locator('.lesson').count(),0)
      assert.equal(await page.locator('#library article, .bundle, .planner .group').count(),0)
      assert.doesNotMatch(await page.locator('body').innerText(),/工程热力学|12\s*学分|模拟课程[甲乙]|测试教师甲/)
    }
    await page.goto(origin+'/')
    await button('welcomeLaunch').waitFor()
    assert.ok(await button('welcomeLaunch').evaluate(el=>el.classList.contains('primary')))
    assert.match(await page.locator('main').innerText(),/只在学校窗口输入账号和密码/)
    await snap('Welcome')
    await noCourses()
    assert.deepEqual(actions,[])
    await click('tour')
    await button('tourNext').waitFor()
    const tourContents=()=>page.evaluate(()=>{
      const el=document.querySelector('[data-act=tourNext]')
      return (el?.closest('dialog,[role=dialog],.tour')||document.querySelector('main')).innerHTML
    })
    await snap('Tour')
    const first=await tourContents()
    await click('tourNext')
    await snap('TourNext')
    assert.notEqual(await tourContents(),first,'Tour next must show another page')
    for(let i=3;i<=8;i++){
      await click('tourNext')
      await page.locator('dialog img').evaluate(img=>img.decode())
      assert.ok((await page.locator('dialog').innerText()).includes('第 '+i+' 步'))
    }
    await click('tourPrev')
    await click('close')
    await button('welcomeLaunch').waitFor()
    await noCourses()
    assert.deepEqual(actions,[])
    await click('welcomeLaunch')
    await button('welcomeVerify').waitFor()
    await snap('LoginOpened')
    assert.match(await page.locator('main').innerText(),/Alt \+ Tab/)
    assert.deepEqual(actions,['launch'])
    await noCourses()
    await page.getByText('学校认证页返回 502',{exact:true}).waitFor()
    assert.doesNotMatch(await page.locator('main').innerText(),/测试窗口已模拟打开/)
    const progress=page.locator('#loginRetry')
    assert.match(await progress.innerText(),/已重试 0 次.*5 秒后自动重试/)
    await snap('Gateway')
    assert.deepEqual(actions,['launch'])
    await noCourses()
    await button('welcomeStopRetry').focus()
    loginStatus.seconds=4
    await progress.filter({hasText:'4 秒后自动重试'}).waitFor()
    assert.equal(await button('welcomeStopRetry').evaluate(el=>el===document.activeElement),true)
    await click('welcomeStopRetry')
    await page.getByText('已停止自动重试',{exact:true}).waitFor()
    const stoppedChecks=windowChecks
    await page.waitForTimeout(1200)
    assert.equal(windowChecks,stoppedChecks)
    assert.equal(stops,1)
    assert.deepEqual(actions,['launch'])
    await click('welcomeLaunch')
    await progress.waitFor()
    loginStatus={gateway:'',retry:'checking',attempts:1,seconds:0}
    await progress.filter({hasText:'已重试 1 次'}).waitFor()
    loginStatus={gateway:'',retry:'ready',attempts:1,seconds:0}
    await page.getByText(/请在学校窗口完成登录/).first().waitFor()
    await button('welcomeVerify').waitFor()
    assert.equal(await button('welcomeStopRetry').count(),0)
    const readyChecks=windowChecks
    await page.waitForTimeout(1200)
    assert.equal(windowChecks,readyChecks)
    assert.deepEqual(actions,['launch','launch'])
    await click('welcomeVerify')
    await button('welcomeScan').waitFor()
    await snap('Verified')
    assert.match(await page.locator('main').innerText(),/只读取记录/)
    assert.deepEqual(actions,['launch','launch','verify'])
    await noCourses()
    await click('welcomeScan')
    await button('welcomeEnter').waitFor()
    await snap('Scanned')
    assert.ok(synced,'The UI must also read selected courses after scanning')
    assert.deepEqual(actions,['launch','launch','verify','scan','sync'])
    await click('welcomeEnter')
    await page.locator('.lesson').first().waitFor()
    await page.locator('.lesson[data-id="001"]').first().waitFor()
    assert.match(await page.locator('#grid').innerText(),/模拟课程甲/)
    assert.equal(await page.locator('.lesson[data-id="002"]').count(),0)
    await snap('Planner')
    await click('command')
    await page.locator('.verify').waitFor()
    assert.match(await page.locator('.verify').innerText(),/已选\s*1\s*班/)
    await snap('Selected')
    await page.setViewportSize({width:1280,height:720})
    await click('nav',2)
    await snap('Radar')
    await click('nav',3)
    await snap('Settings')
    await click('nav',0)
    await snap('Small')
    connected=false
    await page.evaluate(()=>window.dispatchEvent(new Event("focus")))
    await button('welcomeVerify').waitFor()
    await noCourses()
    await page.reload()
    await button('welcomeVerify').waitFor()
    await noCourses()
    // A valid session and matching catalog should open the saved plan directly.
    restore='available'
    mode='direct'
    await page.reload()
    await page.locator('.lesson[data-id="001"]').first().waitFor()
    assert.equal(restores,1)
    // A network error is not an expired login. Do not expose the saved plan.
    connected=false
    restore='available'
    mode='watch'
    await page.reload()
    await button('welcomeStopRetry').waitFor()
    await page.getByText('正在检查登录状态',{exact:true}).waitFor()
    await noCourses()
    await snap('Restoring')
    assert.equal(restores,2)
    loginStatus={retry:'idle',restore:'unavailable',error:'学校网络暂时未响应。'}
    await page.getByText('暂时无法确认登录状态',{exact:true}).waitFor()
    await noCourses()
    await snap('RestoreUnavailable')
    assert.equal(await button('welcomeRestore').innerText().then(t=>t.includes('重新检测')),true)
    assert.equal(await button('welcomeVerify').count(),0)
    assert.equal(await button('welcomeLaunch').count(),0)
    await click('welcomeRestore')
    await button('welcomeStopRetry').waitFor()
    assert.equal(restores,3)
    // A verified session without a matching catalog starts at the scan step.
    scanned=false
    connected=true
    restore='none'
    loginStatus={connected:true,retry:'idle',restore:'none'}
    await button('welcomeScan').waitFor()
    await noCourses()
    assert.equal(restores,3)
    connected=false
    restore='available'
    await page.reload()
    await button('welcomeStopRetry').waitFor()
    loginStatus={retry:'ready',restore:'login'}
    await page.getByText('学校需要你登录',{exact:true}).waitFor()
    await button('welcomeVerify').waitFor()
    assert.equal(restores,4)
    await noCourses()
    // Refocusing after closing the school tab must not reopen it by itself.
    loginStatus={retry:'closed',gateway:''}
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await page.getByText('学校选课页已关闭',{exact:true}).waitFor()
    assert.equal(restores,4)
    assert.equal(await button('welcomeVerify').count(),0)
    await noCourses()
    await snap('SchoolClosed')
    await click('welcomeRestore')
    await button('welcomeStopRetry').waitFor()
    loginStatus={retry:'ready',restore:'login'}
    await button('welcomeVerify').waitFor()
    assert.equal(restores,5)
    // A tab can also close before the local status check comes back.
    closedOnVerify=true
    await click('welcomeVerify')
    await button('welcomeStopRetry').waitFor()
    assert.equal(restores,6)
    assert.deepEqual(manualRestores,[false,false,true,false,true,true])
    await noCourses()
    connected=true
    restore='none'
    loginStatus={connected:true,retry:'idle',restore:'none'}
    await button('welcomeScan').waitFor()
    await noCourses()
    await page.goto('about:blank')
    await page.close()
    assert.deepEqual(actions,['launch','launch','verify','scan','sync'])
    assert.deepEqual(errors,[])
    assert.deepEqual(sent,[])
    console.log('PASS onboarding, 502 countdown, stop, scan, sync, saved plan restoration, network recheck, expired login',actions)
  } finally {await browser.close()}
}
test().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{
  server.stdin.end('\n')
  const [code]=await finished
  if(code!==0)process.exitCode=1
})
