import {days,seq,escape as e,conflict,band,periods} from './scheduler.js'

export function layout(courses) {
  const events=courses.flatMap(c=>c.slots.map(s=>({...s,c})))
    .sort((a,b)=>a.start-b.start || b.end-a.end)
  for(let d=0;d<7;d++){
    let group=[], end=0
    for(const event of events.filter(x=>x.day===d)) {
      if(event.start>end) group=[]
      end=Math.max(end,event.end)
      event.lane=0
      while(group.some(x=>x.end>=event.start && x.lane===event.lane)) event.lane++
      group.push(event)
      const width=Math.max(...group.map(x=>x.lane))+1
      for(const item of group) item.width=width
    }
  }
  return {events,n:events.some(x=>x.day>=5)?7:5}
}

export function ghostMarkup(ghost, clashes, isReplace) {
  if(!ghost || !ghost.slots.length) return ''
  const isBad=clashes.length>0
  const badge=isBad?'冲突预览':isReplace?'替换预览':'新增预览'
  return ghost.slots.map(({day,start,end,range,room})=>
    `<div class="lesson ghost ghost-enter tone${ghost.tone} ${isBad?'bad':''}"
      data-ghost-id="${e(ghost.id)}"
      style="grid-column:${day+2};grid-row:${start+1}/${end+2}">
      <span class="ghostTag">${badge}</span>
      <strong>${e(ghost.name)}</strong>
      <small>${e(ghost.teacher)} · ${e(room.replace('番禺教学大楼',''))}</small>
      <small>${range}</small>
    </div>`).join('')
}

export function timetable(courses, ghost, filter, forceDays=0) {
  const base=layout(courses)
  const ghostNeeds7=ghost?.slots?.some(s=>s.day>=5)
  const n=Math.max(forceDays||0, base.n, ghostNeeds7?7:5)
  const labels=seq(n).map(d=>`<b>周${days[d]}</b>`).join('')
  const grid=periods.map((time,p)=>`<div class="period" style="grid-area:${p+2}/1">${p+1}<small>${time}</small></div>`+
    seq(n).map(d=>`<button style="grid-area:${p+2}/${d+2}" class="cell ${filter===`${d}-${p+1}`?'picked':''}" data-act="cell" data-id="${d}-${p+1}" aria-label="周${days[d]} 第${p+1}节"></button>`).join('')).join('')
  const blocks=base.events.map(({c,day,start,end,range,room,lane,width})=>{
    const bad=courses.some(x=>x!==c&&conflict(x,c))
    return `<button class="lesson tone${c.tone} ${bad?'bad':''}"
      data-act="detail" data-id="${e(c.id)}" data-key="${e(c.key)}" title="${e([c.name,c.teacher,c.time_place,c.examText].join('\n'))}"
      style="grid-column:${day+2};grid-row:${start+1}/${end+2};width:calc(${100/width}% - 5px);margin-left:calc(${lane*100/width}% + 2px)">
      <strong>${e(c.name)}</strong>
      <small>${e(c.teacher)} · ${e(room.replace('番禺教学大楼',''))}</small><small>${range}</small></button>`
  }).join('')
  const clashes=ghost?courses.filter(c=>c.key!==ghost.key&&conflict(c,ghost)):[]
  const isReplace=ghost?courses.some(c=>c.key===ghost.key&&c.id!==ghost.id):false
  const overlay=`<div class="previewLayer" style="--days:${n}" aria-hidden="true">${ghost?ghostMarkup(ghost,clashes,isReplace):''}</div>`
  return `<div class="schedule" data-days="${n}" style="--days:${n}"><b>节次</b>${labels}${grid}${blocks}${overlay}</div>`
}

export function miniature(list) {
  return `<div class="mini"><i></i>${seq(5).map(d=>`<span>周${days[d]}</span>`).join('')}`+
    ['上午','下午','晚上'].map((part,i)=>`<span>${part}</span>`+seq(5).map(d=>{
      const items=list.filter(c=>c.slots.some(s=>s.day===d&&band(s.start)<=i&&band(s.end)>=i))
      return `<b title="${e(items.map(c=>c.name).join('、'))}" class="tone${items[0]?.tone??5}">${e(items[0]?.name.slice(0,4))}${items.length>1?'+':''}</b>`
    }).join('')).join('')+'</div>'
}
