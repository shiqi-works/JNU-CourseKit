'use strict'
importScripts('route.js')
const HOME='https://jwxk.jnu.edu.cn/'
let active=null,starting=false
const send=(link,message)=>{
  if(active===link&&link.socket.readyState===WebSocket.OPEN) link.socket.send(JSON.stringify(message))
}
async function stop(link=active){
  if(link && link!==active)return
  active=null
  if(link){
    clearInterval(link.timer)
    clearTimeout(link.retry)
    link.socket.close()
  }
  await CourseRoute.disable()
}
async function openPage(link){
  const saved=(await chrome.storage.session.get('schoolTab')).schoolTab
  let page=Number.isInteger(saved)?await chrome.tabs.get(saved).catch(()=>null):null
  if(active!==link)throw Error('工作台已断开。')
  if(!page||!page.url?.startsWith(HOME)||page.incognito){
    page=await chrome.tabs.create({url:HOME,active:true})
    await chrome.storage.session.set({schoolTab:page.id})
  }else await chrome.tabs.update(page.id,{active:true})
  link.tab=page.id
  send(link,{type:'opened'})
}
function connect(url,nonce){
  return new Promise((resolve,reject)=>{
    let waiting=true
    const socket=new WebSocket('ws://'+url.host+'/edge')
    const link={socket,tab:null,attempts:0,last:Date.now()}
    active=link
    const done=(err)=>{
      if(!waiting)return
      waiting=false
      clearTimeout(deadline)
      if(err){stop(link).catch(()=>{});reject(err)}
      else resolve({ok:true})
    }
    const deadline=setTimeout(()=>done(Error('工作台连接超时。')),20000)
    socket.onopen=()=>send(link,{type:'hello',nonce})
    socket.onclose=()=>{
      if(active===link)stop(link).catch(()=>{})
      done(Error('本机工作台连接中断，请重新打开助手。'))
    }
    socket.onmessage=async e=>{
      if(link!==active)return
      link.last=Date.now()
      try{
        const m=JSON.parse(e.data)
        if(m.type==='route'&&waiting&&!link.timer){
          await CourseRoute.enable(m.port)
          if(active!==link)return
          link.timer=setInterval(()=>{
            if(Date.now()-link.last>36000)stop(link).catch(()=>{})
            else send(link,{type:'ping'})
          },15000)
          await openPage(link)
          await chrome.storage.local.set({allowRestore:true})
          done()
        }else if(m.type==='request'&&Number.isInteger(link.tab)&&typeof m.id==='string'){
          const reply=await chrome.tabs.sendMessage(link.tab,{op:m.op,body:m.body,account:m.account},{frameId:0}).catch(()=>null)
          send(link,{type:'reply',id:m.id,result:reply||{error:'pending'}})
        }else if(m.type==='stop')await stop(link)
      }catch(err){
        if(waiting)done(Error(err.message||'未能打开学校页面。'))
        else if(active===link)await stop(link)
      }
    }
  })
}
chrome.runtime.onMessageExternal.addListener((m,sender,reply)=>{
  if(sender.frameId!==0||sender.tab?.incognito||!sender.url)return false
  const origin=new URL(sender.url)
  if(origin.protocol!=='http:'||origin.hostname!=='127.0.0.1'||Number(origin.port)<8765||
      Number(origin.port)>8864||origin.pathname!=='/'||origin.search||origin.username||origin.password)return false
  if(m?.type==='coursekit-status'){
    chrome.storage.local.get('allowRestore').then(prefs=>reply({
      version:chrome.runtime.getManifest().version,connected:!!active,allowRestore:prefs.allowRestore===true
    }))
    return true
  }
  if(m?.type!=='coursekit-connect'||!/^[a-f0-9]{64}$/.test(m.nonce)||starting)return false
  starting=true
  Promise.resolve().then(async()=>{
    if(active)await stop()
    return connect(origin,m.nonce)
  }).then(reply,e=>reply({error:e.message})).finally(()=>{starting=false})
  return true
})
chrome.runtime.onMessage.addListener((m,sender,reply)=>{
  if(sender.id!==chrome.runtime.id||sender.url!==chrome.runtime.getURL('popup.html'))return false
  ;(async()=>{
    if(m.type==='stop'){
      await chrome.storage.local.set({allowRestore:false})
      await stop()
    }
    reply({active:await CourseRoute.active()})
  })().catch(()=>reply({active:true}))
  return true
})
chrome.tabs.onRemoved.addListener(tab=>{
  if(active&&tab===active.tab)stop().catch(()=>{})
})
// Retry only main-frame gateway failures of the single tab opened by the assistant.
// Do not read authentication forms, headers, or redirect parameters.
chrome.webRequest.onCompleted.addListener(info=>{
  const link=active
  if(!link||info.tabId!==link.tab)return
  clearTimeout(link.retry)
  if(info.statusCode!==502){link.attempts=0;return}
  const seconds=Math.min(60,5*2**Math.min(link.attempts++,4))
  send(link,{type:'gateway',seconds})
  link.retry=setTimeout(async()=>{
    if(active!==link)return
    const tab=await chrome.tabs.get(link.tab).catch(()=>null)
    if(tab?.url&&/^https:\/\/(?:jwxk|icas|auth4)\.jnu\.edu\.cn\//.test(tab.url)&&active===link)
      chrome.tabs.update(link.tab,{url:HOME}).catch(()=>{})
  },seconds*1000)
},{urls:['https://jwxk.jnu.edu.cn/*','https://icas.jnu.edu.cn/*','https://auth4.jnu.edu.cn/*'],types:['main_frame']})
// An Edge restart must not leave an old loopback port in control.
if(!active) CourseRoute.disable().catch(()=>{})
