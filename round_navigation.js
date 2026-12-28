// One bounded step on the official round picker. No course or submission controls.
args => {
  'use strict'
  const {step, stage2} = args
  let {code, name} = args
  if (top !== self || location.origin !== 'https://jwxk.jnu.edu.cn' || location.pathname !== '/' ||
      location.username || location.password || !document.body || (!stage2 && (!name || !code)) ||
      !['pending', 'selected', 'confirmed'].includes(step)) return step
  const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
  const enabled = el => !el.matches(':disabled,[aria-disabled=true],.disabled') && !el.closest('[inert]')
  const norm = s => String(s || '').replace(/\s+/g, '')
  const label = el => norm(el.innerText || el.value)
  if ([...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code]')].some(visible))
    return step
  const radios = [...document.querySelectorAll('input[type=radio][name=electiveBatchSelect]')]
    .filter(el => visible(el.closest('tr')))
  // The stage-two plan is limited to Zhuhai. Type 02 alone also appears
  // during preselection, so check the round name and live window together.
  const later = batch => {
    const text = norm(batch?.name)
    if (!/第[二2]阶段/.test(text) || /预选|实验|重修|研究生|辅修|体育|第[一三13]阶段|除珠海|不含珠海/.test(text) ||
        (/石牌|深圳|番禺|华文|校区/.test(text) && !/珠海|全校|各校区|所有校区/.test(text)) ||
        !/^[\w-]{1,100}$/.test(batch.code || '') || typeof batch.code !== 'string' ||
        [batch.campus, batch.campusCode].some(v => v!=null && v!=='' && String(v)!=='1') ||
        (batch.campusName && !String(batch.campusName).includes('珠海')) ||
        (batch.typeCode && String(batch.typeCode)!=='02') ||
        (batch.canSelect!=null && String(batch.canSelect)!=='1') ||
        (batch.displayXGXK!=null && String(batch.displayXGXK)!=='1') ||
        (String(batch.needConfirm)==='1' && String(batch.isConfirmed)!=='1')) return false
    const time = value => {
      const t=String(value || '').trim().replace(/\//g,'-').replace(' ','T')
      return /^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?$/.test(t) ? Date.parse(t+'+08:00') : NaN
    }
    const now=Date.now()
    return time(batch.beginTime)<=now && now<time(batch.endTime)
  }
  let selectedRadio
  if (stage2 && radios.length && step!=='confirmed') {
    const candidates=[]
    for (const el of radios) {
      const row=el.closest('tr')
      if (!enabled(el) || /不在选课轮次范围内|已截止|未开放|未开始|已结束/.test(row.innerText)) continue
      const cells=[...row.cells].map(c=>c.innerText.trim())
      const dates=cells.filter(c=>/^\d{4}[-/]\d\d[-/]\d\d[ T]\d\d:\d\d/.test(c))
      let data={}
      if (el.dataset.value) {
        try { data=JSON.parse(el.dataset.value) } catch { continue }
        if (!data || typeof data!=='object') continue
      }
      const batch={name:cells.find(c=>/第[二2]阶段/.test(norm(c))), code:el.value,
        beginTime:dates[0], endTime:dates[1], ...data}
      if (later(batch) && cells.some(c=>norm(c)===norm(batch.name))) candidates.push({el,batch})
    }
    if (candidates.length!==1) return 'manual'
    const {el,batch}=candidates[0]
    if (code && (code!==batch.code || norm(name)!==norm(batch.name))) return 'manual'
    selectedRadio=el
    code=batch.code
    name=batch.name
  }
  if (radios.length) {
    if (step === 'confirmed') return step
    const matches = radios.filter(el => (!stage2 || el===selectedRadio) && enabled(el) && !el.closest('tr').innerText.includes('不在选课轮次范围内') &&
      [...el.closest('tr').cells].some(cell => norm(cell.innerText) === norm(name)))
    if (matches.length !== 1) return 'manual'
    const radio = matches[0]
    if (/^[a-f0-9]{32}$/i.test(radio.value) && radio.value !== code) return 'manual'
    const confirms = [...document.querySelectorAll('button,a,input[type=button]')]
      .filter(el => visible(el) && enabled(el) && label(el) === '确认')
    if (confirms.length !== 1) return step
    const dialog = radio.closest('[role=dialog],dialog,.modal,.layui-layer')
    if (dialog && !dialog.contains(confirms[0])) return 'manual'
    if (step === 'pending') {
      if (!radio.checked) radio.click()
      return stage2 ? {step:'selected',code,name} : 'selected'
    }
    if (!radio.checked) return 'manual' // user changed their selection
    confirms[0].click()
    return 'confirmed'
  }
  const start = document.querySelector('#courseBtn')
  if (!visible(start) || !enabled(start) || label(start) !== '开始选课') return step
  if (step === 'selected') return 'manual'
  if (stage2 && step==='pending') {
    // With only one round the school may skip the radio dialog altogether.
    try {
      const info=JSON.parse(sessionStorage.getItem('studentInfo') || 'null')
      const current=JSON.parse(sessionStorage.getItem('currentBatch') || 'null') || info?.electiveBatch
      const eligible=info?.electiveBatchList?.filter(later)
      if (!later(current) || (eligible && (eligible.length!==1 || eligible[0].code!==current.code ||
          norm(eligible[0].name)!==norm(current.name)))) return 'manual'
      code=current.code
      name=current.name
    } catch { return 'manual' }
  }
  if (norm(start.title || start.getAttribute('data-original-title')) !== norm(name)) return step
  if (document.querySelectorAll('#courseBtn').length !== 1) return 'manual'
  start.click()
  return stage2 && step==='pending' ? {step:'entering',code,name} : 'entering'
}
