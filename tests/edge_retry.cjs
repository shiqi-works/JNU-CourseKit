/* Offline Edge integration. Only synthetic documents, no school account or live traffic. */
'use strict'
const assert=require('node:assert/strict')
const {execFile}=require('node:child_process')
const {once}=require('node:events')
const fs=require('node:fs')
const net=require('node:net')
const path=require('node:path')
const {promisify}=require('node:util')
const {chromium}=require('playwright')
const root=path.resolve(__dirname,'..')
const run=promisify(execFile)
const worker=String.raw`
import sys
sys.path[:0]=['.','_deps']
blocked=[]
def local_only(event,args):
    if event in ('socket.connect','socket.sendto','socket.getaddrinfo','socket.gethostbyname'):
        addr=args[0] if event.startswith('socket.get') else args[1]
        host=addr[0] if isinstance(addr,tuple) else addr
        if host not in ('127.0.0.1','::1'):
            blocked.append(event)
            raise PermissionError('This fixture is offline')
sys.addaudithook(local_only)
import asyncio, login_network
port=int(sys.argv[1])
watcher=login_network.LoginRetry(port, delays=(0.5,0.8))
asyncio.run(watcher.run())
print(watcher.state, watcher.attempts, watcher.gateway or "-")
assert not blocked, blocked
`
const home='https://jwxk.jnu.edu.cn/'
const auth='https://auth4.jnu.edu.cn/cas_auth/public/casLogin?verifyID=fake'
const login='https://icas.jnu.edu.cn/cas/login'
const form='<title>统一身份认证</title><h1>账号登录</h1><form><input type="text"><input type="password"><button>登录</button></form>'
const error=title=>'<title>'+title+'</title><h1>'+title+'</h1><hr><center>Proxy206.jnu.edu.cn</center>'
// Use separate intercepted navigations. Browser HTTP redirect chains may bypass route().
const redirect=url=>'<script>location.replace('+JSON.stringify(url)+')</script>'

async function debugPort(browser){
  const cdp=await browser.newBrowserCDPSession()
  try{
    const {arguments:args}=await cdp.send('Browser.getBrowserCommandLine')
    const flag=args.find(a=>a.startsWith('--user-data-dir='))
    assert.ok(flag,'No Playwright temporary profile')
    const directory=flag.slice('--user-data-dir='.length)
    const port=Number(fs.readFileSync(path.join(directory,'DevToolsActivePort'),'utf8').split(/\r?\n/)[0])
    assert.ok(Number.isInteger(port)&&port>0&&port<65536)
    return port
  }finally{await cdp.detach()}
}

async function scenario(browser,port,mode){
  const success=mode==='retry'
  const ctx=await browser.newContext({serviceWorkers:'block'})
  try{
    const visits=[],unexpected=[]
    let attempts=0
    await ctx.route('**/*',route=>{
      const req=route.request(),url=req.url()
      const html=(body,status=200)=>route.fulfill({status,contentType:'text/html; charset=utf-8',
        headers:{'Cache-Control':'no-store'},body:'<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,">'+body+' '.repeat(700)})
      if(req.method()==='GET'&&req.resourceType()==='document'){
        visits.push(url)
        if(url===home)return html(redirect(++attempts===1?auth+'1':login))
        if(url===login)return html(form)
        if(url===auth+'0'||url===auth+'1'){
          if(mode==='503')return html(error('503 Service Unavailable'),503)
          if(mode==='challenge')return html(error('502 Bad Gateway')+'<form><input name="captcha"></form>',502)
          return html(error('502 Bad Gateway'),502)
        }
      }
      unexpected.push([req.method(),url])
      return route.abort()
    })
    const page=await ctx.newPage()
    await page.goto(auth+'0',{waitUntil:'domcontentloaded'})
    assert.equal(await page.title(),mode==='503'?'503 Service Unavailable':'502 Bad Gateway')
    // Real Edge may list a second page even with only one school tab.
    const extra=await ctx.newPage()
    if(mode==='other-school')await extra.goto(login)
    const {stdout}=await run('python',['-I','-B','-c',worker,String(port)],{
      cwd:root,windowsHide:true,timeout:20000,env:{...process.env,NO_PROXY:'127.0.0.1,::1,localhost'}
    })
    const expected={retry:'ready 2 -','503':'idle 0 503',challenge:'idle 0 -','other-school':'ambiguous 0 -'}
    assert.equal(stdout.trim(),expected[mode])
    await page.waitForTimeout(1000)
    assert.deepEqual(unexpected,[])
    assert.deepEqual(visits,success?[auth+'0',home,auth+'1',home,login]:
      mode==='other-school'?[auth+'0',login]:[auth+'0'])
    assert.equal(ctx.pages().length,2)
    assert.equal(extra.url(),mode==='other-school'?login:'about:blank')
    assert.equal(page.url(),success?login:auth+'0')
    if(success)assert.ok(await page.locator('input[type=password]').isVisible())
    console.log(success?'PASS two 502 responses, two fresh entry requests, then stop on the login form':
      'PASS no automatic retry for '+mode)
  }finally{await ctx.close()}
}

async function main(){
  // A local sink prevents any missed browser request from reaching the Internet.
  const sink=net.createServer(socket=>socket.destroy())
  sink.listen(0,'127.0.0.1')
  await once(sink,'listening')
  let browser
  try{
    browser=await chromium.launch({channel:'msedge',headless:true,
      proxy:{server:'http://127.0.0.1:'+sink.address().port},
      args:['--enable-automation','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0',
            '--disable-background-networking','--disable-sync','--no-first-run','--disable-quic']})
    const port=await debugPort(browser)
    for(const mode of ['retry','503','challenge','other-school'])await scenario(browser,port,mode)
  }finally{
    sink.close()
    if(browser)await browser.close()
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
