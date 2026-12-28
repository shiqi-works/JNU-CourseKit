const button=document.querySelector('#stop')
async function update(type){
  const reply=await chrome.runtime.sendMessage({type})
  document.querySelector('#state').textContent=reply.active?'学校直连已开启':'直连已关闭。可从工作台重新连接。'
  button.disabled=!reply.active
}
button.onclick=()=>update('stop')
update('state')
