import test from 'node:test'
import assert from 'node:assert/strict'
import {welcome} from '../web/welcome.js'
import {settings} from '../web/views.js'

const view=(a={},f={})=>welcome({
  managed_edge:true,everyday_edge:false,connected:false,cdp_open:false,
  direct_enabled:true,restore:'none',...a
},{retry:'idle',...f})
const primary=html=>html.match(/class="primary startAction" data-act="([^"]+)"/)?.[1]
const noBridge=html=>assert.doesNotMatch(html,/扩展|edgeSetup|welcomePageCheck|CDP|日常 Edge|当前 Edge|已识别学校登录/)

test('managed Edge offers a separate persistent login and keeps manual planning available',()=>{
  for(const a of [{},{everyday_edge:true,page_state:'signed_in',page_error:'扩展失联'}]){
    const html=view(a)
    assert.equal(primary(html),'welcomeLaunch')
    assert.match(html,/独立 Edge 会在后台/)
    assert.match(html,/检查登录状态/)
    assert.match(html,/上次登录/)
    assert.match(html,/校园网直连/)
    assert.match(html,/data-act="manual"/)
    noBridge(html)
  }
  assert.doesNotMatch(view({direct_enabled:false}),/校园网直连/)
})

test('managed restore, new login and a closed window keep verification explicit',()=>{
  const available=view({restore:'available'})
  assert.equal(primary(available),'welcomeRestore')
  assert.match(available,/data-act="welcomeRestore" disabled/)
  const checking=view({restore:'checking'},{retry:'checking'})
  assert.equal(primary(checking),'welcomeStopRetry')
  assert.match(checking,/正在检查登录状态/)
  for(const restore of ['none','login']){
    const html=view({cdp_open:true,restore})
    assert.equal(primary(html),'welcomeVerify')
    assert.match(html,/独立 Edge/)
    assert.match(html,/data-act="welcomeRestore"/)
    noBridge(html)
    assert.doesNotMatch(html,/welcomeScan|已验证/)
  }
  const unavailable=view({restore:'unavailable',error:'稍后重试<提示>'})
  assert.match(unavailable,/稍后重试&lt;提示&gt;/)
  assert.equal(primary(unavailable),'welcomeRestore')
  assert.match(unavailable,/重新检测/)
  const closed=view({cdp_open:true},{retry:'closed'})
  assert.equal(primary(closed),'welcomeRestore')
  assert.match(closed,/学校选课页已关闭/)
  assert.doesNotMatch(closed,/welcomeVerify/)
})

test('managed round navigation distinguishes automatic entry from a manual choice',()=>{
  const school={cdp_open:true,page_kind:'course',restore:'login'}
  for(const round_step of ['selected','confirmed','entering']){
    const html=view({...school,round_step})
    assert.match(html,/正在进入选课列表/)
    assert.match(html,/开始选课/)
    assert.match(html,/刷新课程/)
    assert.doesNotMatch(html,/请在学校窗口选择轮次/)
  }
  const manual=view({...school,round_step:'manual'})
  assert.match(manual,/请在学校窗口选择轮次/)
  assert.doesNotMatch(manual,/正在进入选课列表/)
  assert.match(view({connected:true},{cached:true}),/data-act="welcomeCached"/)
  assert.doesNotMatch(view({connected:false},{cached:true}),/data-act="welcomeCached"/)
})

test('background mode only asks to display the school window when user action is needed',()=>{
  const bg={cdp_open:true,background_edge:true,page_kind:'course',restore:'login'}
  const manual=view({...bg,round_step:'manual'},{retry:'ready'})
  assert.equal(primary(manual),'welcomeShow')
  assert.match(manual,/手动选择轮次/)
  assert.doesNotMatch(manual,/Alt \+ Tab|已关闭|保留选课页/)
  const checking=view({...bg,edge_switching:true,cdp_open:false,restore:'checking'},{retry:'closed'})
  assert.match(checking,/正在切换学校窗口/)
  assert.match(checking,/class="primary startAction"[^>]*disabled/)
  assert.doesNotMatch(checking,/已关闭|welcomeShow|welcomeVerify/)
  for(const a of [{...bg,restore:'unavailable'},{...bg,restore:'none',connected:true}]){
    const page=view(a,{error:'模拟读取失败'})
    assert.match(page,/data-act="welcomeShow"/)
  }
  const gateway=view(bg,{gateway:'503'})
  assert.match(gateway,/打开学校窗口/)
  assert.doesNotMatch(gateway,/关闭错误窗口|关闭报错/)
  const loading=view({...bg,connected:true},{busy:'读取中'})
  assert.doesNotMatch(loading,/保留独立 Edge|打开学校窗口/)
})

test('managed login keeps gateway errors, timed retry and stopping distinct',()=>{
  for(const gateway of ['502','503','504']){
    const html=view({cdp_open:true},{gateway})
    assert.ok(html.includes('学校认证页返回 '+gateway))
    assert.equal(primary(html),'welcomeLaunch')
    assert.match(html,/data-act="welcomeVerify"/)
    noBridge(html)
  }
  const retry=view({cdp_open:true},{gateway:'502',retry:'waiting',attempts:2,seconds:6})
  assert.equal(primary(retry),'welcomeStopRetry')
  assert.match(retry,/已重试 2 次 · 6 秒后自动重试/)
  assert.equal(primary(view({},{retry:'stopped'})),'welcomeLaunch')
})

test('only a verified managed account can see the catalog or enter planning',()=>{
  const stale=view({student_name:'旧账号'},{done:true,count:27})
  assert.doesNotMatch(stale,/已验证|旧账号|目录 27|welcomeScan|welcomeEnter/)
  const auth={connected:true,student_name:'测试用户',campus_name:'石牌校区'}
  const verified=view(auth)
  assert.equal(primary(verified),'welcomeScan')
  assert.match(verified,/已验证 · 测试用户 · 石牌校区/)
  assert.equal(primary(view(auth,{done:true,count:12,fixed:3,wishes:0})),'welcomeEnter')
  assert.match(view({},{busy:'连接中'}),/class="primary startAction"[^>]*disabled/)
})

test('settings describe the same login window without changing action names',()=>{
  const render=auth=>settings({s:{banned:[]},data:{},all:[],auth})
  const html=render({managed_edge:true})
  assert.match(html,/独立 Edge 默认在后台/)
  assert.match(html,/打开学校窗口/)
  for(const act of ['launchCdp','refreshCdp','openCloudScan'])assert.ok(html.includes('data-act="'+act+'"'))
  noBridge(html)
  assert.match(render({}),/打开登录浏览器/)
})
