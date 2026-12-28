import test from 'node:test'
import assert from 'node:assert/strict'
import {welcome} from '../web/welcome.js'

const view=(page_state,a={},f={})=>welcome({
  everyday_edge:true,connected:false,cdp_open:false,restore:'none',direct_enabled:true,page_state,...a
},{retry:'idle',...f})
const primary=html=>html.match(/class="primary startAction" data-act="([^"]+)"/)?.[1]

test('daily Edge opens the school site without requiring setup',()=>{
  for(const state of [undefined,'idle','network','expired']){
    const html=view(state)
    assert.equal(primary(html),'welcomeLaunch')
    assert.match(html,/打开学校登录页/)
    assert.match(html,/data-act="edgeSetup"[^>]*>连接扩展以读取课程/)
    assert.doesNotMatch(html,/安装扩展|无需关闭 VPN|welcomeScan|welcomeVerify/)
  }
})

test('page observation can be checked again or restarted without connecting the extension',()=>{
  for(const state of ['waiting','login','course','unknown','signed_in']){
    const html=view(state)
    assert.equal(primary(html),'welcomePageCheck')
    assert.match(html,/重新检测登录状态/)
    assert.match(html,/data-act="welcomeLaunch"/)
    assert.match(html,/data-act="edgeSetup"[^>]*>连接扩展以读取课程/)
    assert.doesNotMatch(html,/已验证|welcomeScan|welcomeVerify|安装扩展/)
    if(state==='signed_in'){
      assert.match(html,/已识别学校登录/)
      assert.match(html,/未核验账号/)
      assert.match(html,/无法读取课程/)
    }else{
      assert.match(html,/前台停留几秒/)
      assert.doesNotMatch(html,/已识别学校登录/)
    }
  }
})

test('page errors are escaped and stale observation cannot override other flows',()=>{
  const error=view('network',{page_error:'连接失败<script>'})
  assert.match(error,/连接失败&lt;script&gt;/)
  assert.doesNotMatch(error,/<script>/)
  assert.equal(primary(view('signed_in',{cdp_open:true,restore:'login'})),'welcomeVerify')
  assert.equal(primary(view('signed_in',{connected:true})),'welcomeScan')
  assert.equal(primary(view('signed_in',{connected:true},{done:true})),'welcomeEnter')
  assert.equal(primary(view('signed_in',{everyday_edge:false,cdp_open:true})),'welcomeVerify')
  assert.match(view('signed_in',{},{gateway:'503'}),/学校认证页返回 503/)
  assert.match(view('signed_in',{restore:'checking'}),/正在检查登录状态/)
  const busy=view('login',{},{busy:'正在检查…'})
  assert.match(busy,/class="primary startAction"[^>]*disabled/)
  assert.doesNotMatch(busy,/data-act="edgeSetup"/)
})
