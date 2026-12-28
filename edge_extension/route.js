// JNU-CourseKit. Loaded by importScripts in the Edge extension service worker.
(() => {
  'use strict'

  const owned = state => state?.levelOfControl === 'controlled_by_this_extension'
  const validPort = port => Number.isInteger(port) && port >= 1024 && port <= 65535

  // Only an integer from the local helper is interpolated. Never load remote PAC code.
  function script(port) {
    return `// JNU-CourseKit ${port}
function FindProxyForURL(url, host) {
  host = host.toLowerCase().replace(/[.]$/, "");
  if (host.length <= 253 && /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?[.])*jnu[.]edu[.]cn$/.test(host)) {
    if (/^https:/i.test(url)) return "PROXY 127.0.0.1:${port}";
    if (/^http:/i.test(url)) return "SOCKS5 127.0.0.1:${port}";
  }
  return "DIRECT";
}`
  }

  function installedPort(state) {
    if (!owned(state) || state.value?.mode !== 'pac_script') return null
    const data = state.value.pacScript?.data
    if (typeof data !== 'string') return null
    const port = Number(/^\/\/ JNU-CourseKit ([0-9]{4,5})\n/.exec(data)?.[1])
    return validPort(port) && data === script(port) ? port : null
  }

  // Use callback-style ChromeSetting methods for compatibility with older Edge builds.
  function setting(method, options) {
    return new Promise((resolve, reject) => {
      const fail = () => reject(new Error('无法访问 Edge 代理设置，请检查扩展权限。'))
      try {
        const result = chrome.proxy.settings[method](options, value => {
          if (chrome.runtime.lastError) fail()
          else resolve(value)
        })
        if (result?.then) result.then(resolve, fail)
      } catch {
        fail()
      }
    })
  }

  const read = () => setting('get', {incognito: false})
  const clear = () => setting('clear', {scope: 'regular'})

  async function enable(port) {
    if (!validPort(port)) throw new Error('助手直连端口无效，请重新打开工作台。')
    const current = await read()
    const prior = installedPort(current)
    if (prior === port) return
    if (prior === null && (current?.levelOfControl !== 'controllable_by_this_extension' ||
        !['system', 'direct'].includes(current.value?.mode))) {
      throw new Error('Edge 已有其他代理设置或管理策略，未开启学校直连。')
    }

    await setting('set', {
      scope: 'regular',
      value: {mode: 'pac_script', pacScript: {data: script(port)}}
    })
    try {
      if (installedPort(await read()) !== port) throw new Error('Edge 未应用学校直连。')
    } catch (error) {
      // clear() removes only this extension's value, even if another controller won a race.
      await clear()
      throw error
    }
  }

  async function disable() {
    if (owned(await read())) await clear()
  }

  // A disconnect can arrive while the enable operation is awaiting the browser.
  let tail = Promise.resolve()
  function serial(action) {
    const result = tail.then(action)
    tail = result.catch(() => {})
    return result
  }

  globalThis.CourseRoute = Object.freeze({
    enable: port => serial(() => enable(port)),
    disable: () => serial(disable),
    active: () => serial(async () => installedPort(await read()) !== null)
  })
})()
