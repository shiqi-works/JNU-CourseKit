'use strict'
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const source = fs.readFileSync(path.join(__dirname, '../edge_extension/route.js'), 'utf8')

function fixture(mode = 'system', control = 'controllable_by_this_extension') {
  const initial = {levelOfControl: control, value: {mode}}
  const runtime = {}
  const f = {value: initial, calls: [], writes: []}
  const settings = {}
  for (const method of ['get','set','clear']) {
    settings[method] = (options, cb) => {
      f.calls.push(method)
      if (method === 'get') assert.equal(options.incognito, false)
      else {
        assert.equal(options.scope, 'regular')
        f.writes.push(method)
      }
      queueMicrotask(() => {
        if (f.fail === method) runtime.lastError = {message:'internal details'}
        else if (method === 'set') {
          f.value = {levelOfControl: 'controlled_by_this_extension', value: options.value}
          if (f.onSet) f.onSet()
        } else if (method === 'clear' && f.value.levelOfControl === 'controlled_by_this_extension') {
          f.value = initial
        }
        cb(method === 'get' ? f.value : undefined)
        delete runtime.lastError
      })
    }
  }
  const context = vm.createContext({chrome:{runtime, proxy:{settings}}})
  vm.runInContext(source, context)
  f.route = context.CourseRoute
  return f
}

test('PAC uses only the local helper for university domains', async () => {
  const f = fixture()
  assert.equal(await f.route.active(), false)
  await f.route.enable(52413)
  assert.equal(await f.route.active(), true)
  assert.equal(f.value.value.mode, 'pac_script')
  assert.equal(f.value.value.pacScript.url, undefined)
  const find = vm.runInNewContext(f.value.value.pacScript.data+'\nFindProxyForURL')
  for (const host of ['jnu.edu.cn', 'Auth4.JNU.EDU.CN.', 'a-b.x.jnu.edu.cn', 'jwxk.jnu.edu.cn']) {
    assert.equal(find('https://'+host, host), 'PROXY 127.0.0.1:52413')
    assert.equal(find('HTTP://'+host, host), 'SOCKS5 127.0.0.1:52413')
    assert.equal(find('ftp://'+host, host), 'DIRECT')
  }
  for (const host of ['jnu.edu.cn.example', 'fakejnu.edu.cn', '.jnu.edu.cn', 'a..jnu.edu.cn',
      'jnu.edu.cn..', 'jnu.edu.cn@bad', '127.0.0.1', 'localhost', 'example.org', '-bad.jnu.edu.cn',
      'a'.repeat(64)+'.jnu.edu.cn']) {
    assert.equal(find('https://'+host+'/jnu.edu.cn', host), 'DIRECT')
  }
})

test('invalid ports never reach the proxy API', async () => {
  const f = fixture()
  for (const port of [0, 80, 1023, 65536, 4096.5, -4000, NaN, Infinity, null, undefined,
      '50888', '5555"; return "PROXY evil:80', [], {}, {valueOf:()=>4444}]) {
    await assert.rejects(f.route.enable(port), /端口无效/)
  }
  assert.deepEqual(f.calls, [])
})

test('other extension controls, policies, custom PAC or proxy remain untouched', async () => {
  for (const [mode, level] of [['system', 'controlled_by_other_extensions'],
      ['direct','not_controllable'], ['fixed_servers'], ['pac_script'], ['auto_detect'], ['other']]) {
    const f = fixture(mode, level)
    await assert.rejects(f.route.enable(5555), /其他代理设置/)
    assert.equal(await f.route.active(), false)
    await f.route.disable()
    assert.deepEqual(f.writes, [])
  }
})

test('repeat, port change and disconnect are serialized and clear only this extension', async () => {
  const f = fixture('direct')
  await Promise.all([f.route.enable(1024), f.route.enable(1024), f.route.enable(65535)])
  assert.match(f.value.value.pacScript.data, /127\.0\.0\.1:65535/)
  await Promise.all([f.route.disable(), f.route.disable(), f.route.enable(5555), f.route.disable()])
  assert.deepEqual(f.writes, ['set','set','clear','set','clear'])
  assert.equal(f.value.value.mode, 'direct')
  assert.equal(await f.route.active(), false)
})

test('extension reload recognizes its own PAC and rejects tampered data', async () => {
  const first = fixture()
  await first.route.enable(5555)
  const next = fixture()
  next.value = first.value
  assert.equal(await next.route.active(), true)
  next.value.value.pacScript.data += ' // changed'
  assert.equal(await next.route.active(), false)
  await assert.rejects(next.route.enable(5555), /其他代理设置/)
  assert.deepEqual(next.writes, [])
})

test('reports failures without exposing browser error details and releases unverified writes', async () => {
  const f = fixture()
  f.fail = 'get'
  await assert.rejects(f.route.enable(5555), /请检查扩展权限/)
  f.fail = 'set'
  await assert.rejects(f.route.enable(5555), /请检查扩展权限/)
  f.fail = null
  f.onSet = () => { f.value.levelOfControl = 'controlled_by_other_extensions' }
  await assert.rejects(f.route.enable(5555), /未应用学校直连/)
  assert.equal(f.value.levelOfControl, 'controlled_by_other_extensions')
  assert.deepEqual(f.writes, ['set','set','clear'])
})
