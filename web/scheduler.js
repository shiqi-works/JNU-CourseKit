export const days = '一二三四五六日'
// 教务处《暨南大学各校区上课时间表》 https://jwc.jnu.edu.cn/2021/0831/c6760a645743/page.htm
export const campusPeriods = {
  panyu:['08:30-09:15','09:25-10:10','10:30-11:15','11:25-12:10',
    '13:05-13:50','14:00-14:45','14:55-15:40','15:50-16:35','16:45-17:30',
    '18:30-19:15','19:25-20:10','20:20-21:05'],
  zhuhai:['08:00-08:45','08:55-09:40','10:00-10:45','10:55-11:40',
    '12:40-13:25','13:35-14:20','14:30-15:15','15:25-16:10','16:20-17:05','17:15-18:00',
    '19:00-19:45','19:55-20:40','20:50-21:35']
}
const maxPeriods = campusPeriods.zhuhai.length
export const defaults = campusPeriods.zhuhai
export const periods = []
const bandMasks = [0,0,0]
export function band(p) {
  const start=periods[p-1]?.slice(0,5)
  return start<'12:00'?0:start<'18:00'?1:2
}
export function setPeriods(values) {
  if (!Array.isArray(values) || ![12,13].includes(values.length) || values.some((v,i)=>{
    if (!/^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$/.test(v)) return true
    const [a,b]=v.split('-')
    return b<=a || (i>0 && values[i-1].split('-')[1]>a)
  })) throw Error('节次起止时间应递增，且不能重叠')
  periods.splice(0,periods.length,...values)
  bandMasks.fill(0)
  for(let p=1;p<=maxPeriods;p++) bandMasks[band(p)]|=1<<(p-1)
}
setPeriods(defaults)
export const sum = list => list.reduce((n,c) => n + c.credits, 0)
export const unique = a => [...new Set(a)]
export const seq = n => Array.from({length:n},(_,i)=>i)
export const escape = v => String(v ?? '').replace(/[&<>"']/g, x =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]))

export function parseTime(text='') {
  const slots = []
  const pattern = /((?:\d+(?:-\d+)?[,、，])*\d+(?:-\d+)?)周(?:[（(]?([单双])周?[)）]?)?\s*(?:星期|周)([一二三四五六日天])\s*第?(\d+)节?(?:-第?(\d+))?节\s*([^,;，；\n]*)/g
  for (const [,range,parity,day,first,last,room] of text.replace(/[~至–—～]/g,'-').matchAll(pattern)) {
    const weeks = []
    for (const part of range.split(/[,、，]/)) {
      const [a,b=a] = part.split('-').map(Number)
      if (a<1 || b>53 || a>b) continue
      for (let w=a;w<=b;w++) if (!parity || w%2===Number(parity==='单')) weeks.push(w)
    }
    const start=+first, end=+(last||first)
    if (weeks.length && start>0 && end>=start && end<=maxPeriods)
      slots.push({weeks:unique(weeks), range:range+'周'+(parity||''), day:day==='天'?6:days.indexOf(day), start,end,room:room.trim()})
  }
  return slots
}

export function prepare(raw) {
  const slots=parseTime(raw.time_place || '')
  let mask=0n, locks=0, weekly=Array(7).fill(0)
  // Use a fixed stride across campuses. Period 13 must not alias the next morning.
  for (const s of slots) {
    const bits=((1<<(s.end-s.start+1))-1)<<(s.start-1)
    weekly[s.day]|=bits
    for (let p=s.start;p<=s.end;p++) locks|=1<<(s.day*3+band(p))
    for (const w of s.weeks) mask |= BigInt(bits)<<BigInt(((w-1)*7+s.day)*maxPeriods)
  }
  const examText=raw.exam_time || raw.examTime || ''
  const exams=[...examText.matchAll(/(\d{4}-\d\d-\d\d)\s+(\d+):(\d\d)\s*[-~至–—～]\s*(\d+):(\d\d)/g)]
    .map(([,date,a,b,c,d])=>({date,from:a*60+(+b),to:c*60+(+d)}))
  const name=raw.course_name, sport=/^体育[ⅠⅡⅢⅣIV一二三四1234（(]/.test(name)
  const type=sport?'体育':raw.batch_type==='01'||raw.teaching_class_type==='XGXK'?'通选':
    raw.teaching_class_type==='QXKC'?'全校':'方案内'
  const short=slots.map(s=>`周${days[s.day]}${s.start}-${s.end}`).join('、')
  const unknown=!slots.length || slots.length!==(raw.time_place?.match(/(?:星期|周)[一二三四五六日天]/g)||[]).length ||
    (!!examText && !exams.length && !/无考试|不考试/.test(examText))
  return {...raw,id:String(raw.class_id),key:raw.course_number||name,name,credits:+raw.credit||0,
    type,slots,short,unknown,mask,weekly,locks,exams,examText,
    tone:sport?4:type==='通选'?1:/实验|网络/.test(name)?3:/毛泽东|职业/.test(name)?2:0}
}
export function conflict(a,b) {
  if (a.key===b.key) return '同课'
  if (a.mask & b.mask) return '撞课'
  if (a.exams.some(x=>b.exams.some(y=>x.date===y.date && x.from<y.to && y.from<x.to))) return '撞考'
  return ''
}
export function issues(list,creditLimit=null) {
  const problems=[]
  if(creditLimit>0 && sum(list)>creditLimit) problems.push(`超过 ${creditLimit} 学分`)
  list.forEach((a,i)=>{
    if(a.unknown) problems.push(a.name+' 时间待核')
    for(const b of list.slice(i+1)) {
      const reason=conflict(a,b)
      if(reason) problems.push(`${a.name} × ${b.name} · ${reason}`)
    }
  })
  return problems
}
// Each group is mutually exclusive. A fallback must work with every other
// group's choices, including fallbacks that have not been attempted yet.
export function groupIssues(groups,fixed=[],creditLimit=null) {
  const problems = issues(fixed,creditLimit)
  const previous = fixed.map(c=>({c,label:`已选 ${c.name} (${c.id})`}))
  let maximum = sum(fixed)
  for(const group of groups) {
    if(!group.length || group.some(c=>!c)) {
      problems.push('课程目录缺少教学班，请刷新后核对')
      continue
    }
    maximum += Math.max(...group.map(c=>c.credits))
    const current = group.map((c,i)=>({c,label:`${c.name} P${i+1} (${c.id})`}))
    if(new Set(group.map(c=>c.id)).size!==group.length || group.some(c=>c.key!==group[0].key))
      problems.push(`${group[0].name} 的主备班不属于同一课程或重复`)
    for(const {c,label} of current) {
      if(c.unknown) problems.push(label+' 时间待核')
      for(const other of previous) {
        const reason = conflict(c,other.c)
        if(reason) problems.push(`${label} × ${other.label} · ${reason}`)
      }
    }
    previous.push(...current)
  }
  if(creditLimit>0 && maximum>creditLimit && sum(fixed)<=creditLimit)
    problems.push(`含备选最多 ${maximum} 学分，超过 ${creditLimit} 学分`)
  return problems
}

export function openingTime(groups,by,batches) {
  const times=groups.map(([id])=>{
    const c=by[id]
    return batches.find(b=>b.code===c?.batch_code)?.begin_time || c?.batch_begin_time || ''
  })
  if(!times.length || times.some(t=>!Number.isFinite(chinaTime(t)))) return ''
  return times.sort((a,b)=>chinaTime(a)-chinaTime(b))[0]
}
export const chinaTime=t=>Date.parse(String(t).replace(' ','T').replace(/(?<!Z)(?<![+-]\d\d:\d\d)$/,'+08:00'))

export function stats(list) {
  const week=seq(7).map(i=>list.reduce((v,c)=>v|c.weekly[i],0))
  const work=week.slice(0,5)
  const free=work.map((x,i)=>x?'':'周'+days[i]).filter(Boolean)
  return {early:week.filter(x=>x&1).length, late:week.filter(x=>x&bandMasks[2]).length, free,
    half:work.reduce((n,x)=>n+!(x&bandMasks[0])+!(x&bandMasks[1]),0),
    long:week.filter(x=>x&(x>>1)&(x>>2)&(x>>3)).length}
}
export const starred=(c,stars)=>stars.includes(c.key)||stars.includes(c.teacher)
export const blocked=(c,list)=>c.teacher.split(/[,，、/]/).some(t=>list.includes(t.trim())) || list.includes(c.teacher)

export function solve(courses, options) {
  const {required=[], fixed=[], sport=false, general=false, locks=0, stars=[], banned=[],
    weights=[90,65,80,50,75], backups=true, limit=3, budget=180000, creditLimit=null}=options
  const t=performance.now(), top=[], chosen=[...fixed]
  let attempts=0, complete=0
  const pool=courses.filter(c=>!c.unknown && !(c.locks&locks) && !blocked(c,banned) &&
    !fixed.some(f=>conflict(f,c))).sort((a,b)=>Number(starred(b,stars))-Number(starred(a,stars)))
  const slots=unique(required).filter(k=>!fixed.some(c=>c.key===k)).map(k=>pool.filter(c=>c.key===k))
  if (sport) slots.push(pool.filter(c=>c.type==='体育'&&!required.includes(c.key)))
  if (general) slots.push(pool.filter(c=>c.type==='通选'&&!required.includes(c.key)))
  slots.sort((a,b)=>a.length-b.length)
  function visit(depth,mask,credits) {
    if(depth===slots.length) {
      complete++
      const s=stats(chosen)
      const costs=[s.early,s.late,(10-s.half-s.free.length)/2,s.long,
        stars.length?chosen.filter(c=>!starred(c,stars)).length:0]
      const score=100-costs.reduce((v,n,i)=>v+n*weights[i]/20,0)
      if(top.length===limit && score<=top.at(-1).score) return
      top.push({score,list:[...chosen],...s})
      top.sort((a,b)=>b.score-a.score)
      top.splice(limit)
      return
    }
    for(const c of slots[depth]) {
      if(attempts>=budget) return
      attempts++
      if((mask&c.mask) || (creditLimit>0 && credits+c.credits>creditLimit) || chosen.some(x=>conflict(c,x))) continue
      chosen.push(c)
      visit(depth+1,mask|c.mask,credits+c.credits)
      chosen.pop()
    }
  }
  if(slots.length && !issues(fixed,creditLimit).length && !fixed.some(c=>c.locks&locks)) visit(0,0n,sum(fixed))
  for(const result of top) {
    result.score=Math.max(0,Math.round(result.score))
    const occupied=[...result.list]
    result.groups=result.list.slice(fixed.length).map(c=>{
      const group=[c.id]
      if(backups) for(const alt of pool) {
        if(alt.key!==c.key || group.includes(alt.id) ||
          alt.credits!==c.credits ||
          occupied.some(o=>o.key!==c.key && conflict(o,alt))) continue
        occupied.push(alt)
        group.push(alt.id)
        if(group.length===3) break
      }
      return group
    })
  }
  return {top,attempts,complete,limited:attempts>=budget,ms:Math.round(performance.now()-t)}
}
