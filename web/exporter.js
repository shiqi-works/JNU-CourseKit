import {days,periods,seq} from './scheduler.js'
import {layout} from './timetable.js'

const stamp=d=>d.toISOString().replace(/[-:]/g,'').split('.')[0]+'Z'
const field=s=>String(s).replace(/([\\,;])/g,'\\$1').replace(/\r?\n/g,'\\n')
function fold(s) {
  const enc=new TextEncoder()
  let count=0, line=''
  for(const ch of s) {
    const n=enc.encode(ch).length
    if(count+n>75){line+='\r\n ';count=1}
    line+=ch
    count+=n
  }
  return line
}
function checkPeriods(courses,times) {
  if(courses.some(c=>c.slots.some(s=>!times[s.start-1]||!times[s.end-1])))
    throw Error('课表包含当前校区没有的节次，请先核对校区与节次时间')
}
export function calendar(courses,monday,times=periods) {
  const first=new Date(monday+'T00:00:00Z')
  if(first.getUTCDay()!==1) throw Error('请先在设置里选择第一周的周一')
  if(courses.some(c=>c.unknown)) throw Error('有课程时间待核，请先核对')
  checkPeriods(courses,times)
  const lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//JNU Workbench//Schedule//ZH','CALSCALE:GREGORIAN']
  const now=stamp(new Date())
  for(const c of courses) c.slots.forEach((s,i)=>{
    for(const w of s.weeks) {
      const at=time=>{
        const [h,m]=time.split(':').map(Number)
        return stamp(new Date(+first+((7*(w-1)+s.day)*1440+(h-8)*60+m)*60000))
      }
      lines.push('BEGIN:VEVENT',`UID:${c.id}-${monday}-${w}-${i}@jnu-workbench.local`,
        'DTSTAMP:'+now,'DTSTART:'+at(s.from||times[s.start-1].split('-')[0]),
        'DTEND:'+at(s.to||times[s.end-1].split('-')[1]),'SUMMARY:'+field(c.name),
        'LOCATION:'+field(s.room),'DESCRIPTION:'+field(`${c.teacher} · 第${w}周`),'END:VEVENT')
    }
  })
  return [...lines,'END:VCALENDAR',''].map(fold).join('\r\n')
}
export function download(name,blob) {
  const a=document.createElement('a')
  a.download=name
  a.href=URL.createObjectURL(blob)
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
export function png(courses,title,times=periods) {
  checkPeriods(courses,times)
  const {events,n}=layout(courses), canvas=document.createElement('canvas')
  const w=210,h=76
  canvas.width=(144+n*w)*2
  canvas.height=2*(150+times.length*h)
  const g=canvas.getContext('2d')
  g.scale(2,2)
  g.fillStyle='#f5f3ee'
  g.fillRect(0,0,canvas.width,canvas.height)
  function text(msg,x,y,size=15,limit=w-22){
    g.fillStyle='#213d33'
    g.font=`${size>15?600:400} ${size}px "Microsoft Yahei",sans-serif`
    g.fillText(msg,x,y,limit)
  }
  text('暨大选课助手   /   '+title,26,48,25,900)
  for(const i of seq(n)) text('周'+days[i],125+i*w+w/2-18,95,18)
  times.forEach((t,p)=>{
    text(p+1,54,145+p*h,17)
    text(t,19,168+p*h,14)
    g.fillStyle='#fff'
    for(const i of seq(n)) g.fillRect(120+i*w,112+p*h,w-2,h-2)
  })
  for(const {c,start,end,day,room,range,lane,width,from,to} of events) {
    const x=122+day*w+lane*w/width,y=114+(start-1)*h,limit=w/width-24
    g.fillStyle=['#d4e8df','#f4e7cf','#e2e5ec','#e7e2f0','#f2ddd4'][c.tone]||'#e2e5ec'
    g.beginPath()
    g.roundRect(x,y,w/width-6,(end-start+1)*h-6,10)
    g.fill()
    text(c.name,x+10,y+21,17,limit)
    text([from&&to?from+'-'+to:c.teacher,range].filter(Boolean).join(' · '),x+10,y+42,14,limit)
    text(room,x+10,y+61,14,limit)
  }
  canvas.toBlob(b=>download(title+'.png',b))
}
