import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import {prepare,parseTime,solve,conflict,issues,groupIssues,openingTime,chinaTime,sum,defaults,setPeriods,periods,campusPeriods,stats,band} from './web/scheduler.js'
import {calendar,png} from './web/exporter.js'
import {layout,timetable} from './web/timetable.js'

const course=(id,key,weeks,day='一',examTime='')=>prepare({class_id:id,course_number:key,
  course_name:key,teacher:id,credit:'2',time_place:`${weeks}周 星期${day} 第3节-第4节 广州,`,examTime})
const a=course('1','甲','1-8'),b=course('2','乙','9-17'),c=course('3','丙','8-16')
test('week intersection, weekends, odd/even, multiple meetings',()=>{
  assert.equal(conflict(a,b),'')
  assert.equal(conflict(a,c),'撞课')
  assert.equal(conflict(c,b),'撞课')
  const sat=course('4','丁','1-8','六')
  assert.equal(layout([a,sat]).n,7)
  assert.equal(layout([a,b]).events[0].width,2)
  assert.equal(parseTime('1-16周(单) 星期日 第1节-第2节，3-16周 星期三 第4节')[0].weeks.length,8)
  assert.equal(parseTime(a.time_place+b.time_place).length,2)
})
test('exam intervals use half-open boundaries',()=>{
  const exam=t=>`2027-06-10 ${t}(星期四)`
  const x=course('4','甲','1','一',exam('10:00-11:00'))
  assert.equal(conflict(x,course('5','乙','1','五',exam('10:30-12:00'))),'撞考')
  assert.equal(conflict(x,course('5','乙','1','五',exam('11:00-13:00'))),'')
})
test('backups, hard locks, fixed courses, blacklist and credit cap',()=>{
  const pool=[a,b,course('3','甲','9-17'),course('4','甲','1-8','五'),course('5','甲','1','二')]
  const opts={required:['甲'],fixed:[b],stars:['1']}
  const r=solve(pool,opts)
  assert.equal(r.top.length,3)
  assert.deepEqual(r.top[0].groups[0],['1','4','5'])
  assert.equal(solve(pool,{...opts,locks:1<<12,banned:['5']}).top.length,1)
  assert.equal(solve(pool,{...opts,fixed:[{...b,credits:21}],creditLimit:22}).top.length,0)
  assert.ok(solve(pool,{...opts,fixed:[{...b,credits:21}]}).top.length>0)
})
test('same teacher can teach an alternate section, full-width punctuation preserves weeks',()=>{
  const alt={...course('2','甲','1，3～5','五'),teacher:a.teacher}
  assert.deepEqual(alt.slots[0].weeks,[1,3,4,5])
  const result=solve([a,alt],{required:['甲']})
  assert.ok(result.top.every(r=>r.groups[0].length===2))
  assert.equal(result.top.length,2)
})
test('group validation includes fixed courses and every cross-group backup combination',()=>{
  const a1=course('a1','A','1-8','一'),a2=course('a2','A','1-8','三')
  const b1=course('b1','B','1-8','二'),b2=course('b2','B','1-8','三')
  assert.deepEqual(groupIssues([[a1,a2],[b1]]),[])
  assert.match(groupIssues([[a1,a2],[b1,b2]]).join(' '),/a2.*撞课/)
  assert.match(groupIssues([[a1,a2]],[b2]).join(' '),/已选.*撞课/)
  assert.match(groupIssues([[a1,b1]]).join(' '),/主备班/)
  assert.match(groupIssues([[a1],[a2]]).join(' '),/同课/)
  assert.match(groupIssues([[a1,{...a2,unknown:true}]]).join(' '),/时间待核/)
  assert.deepEqual(groupIssues([[a1,{...a1,id:'a3'}]]),[])
  assert.match(groupIssues([[a1,{...a2,credits:4}],[b1]],[],5).join(' '),/最多 6 学分/)
  assert.deepEqual(groupIssues([[a1,{...a2,credits:4}],[b1]],[],6),[])
  assert.deepEqual(issues([{...a1,credits:24}]),[])
})
test('exam collisions between two backups are not missed',()=>{
  const x=course('a1','A','1','一'),y=course('b1','B','1','二')
  const x2=course('a2','A','1','三','2027-06-15 10:00-11:00')
  const y2=course('b2','B','1','四','2027-06-15 10:30-12:00')
  assert.match(groupIssues([[x,x2],[y,y2]]).join(' '),/撞考/)
})
test('earliest primary batch uses China time and does not guess missing times',()=>{
  const by={x:{batch_code:'late'},y:{batch_code:'early'},z:{}}
  const batch=[{code:'early',begin_time:'2026-12-28 10:00:00'},{code:'late',begin_time:'2026-12-29 10:00:00'}]
  assert.equal(openingTime([['x'],['y']],by,batch),batch[0].begin_time)
  assert.equal(openingTime([['x','y']],by,batch),batch[1].begin_time)
  assert.equal(openingTime([['x'],['z']],by,batch),'')
  assert.equal(chinaTime(batch[0].begin_time),Date.parse('2026-12-28T02:00:00Z'))
  assert.equal(chinaTime('2026-12-28T10:00:00+08:00'),Date.parse('2026-12-28T02:00:00Z'))
})
test('calendar uses China local class times, escapes and folds UTF-8',()=>{
  const ics=calendar([{...a,name:'课,程;\\'+'测试'.repeat(25)},course('2','乙','9-17','日')],'2027-03-01')
  assert.equal(ics.match(/BEGIN:VEVENT/g).length,17)
  assert.ok(ics.includes('DTSTART:20270301T020000Z'))
  assert.ok(ics.includes('DTSTART:20270502T020000Z'))
  assert.ok(ics.includes('课\\,程\\;\\\\'))
  assert.ok(ics.split('\r\n').every(l=>Buffer.byteLength(l)<=75))
  assert.throws(()=>calendar([a],'2027-03-02'))
})
test('actual catalog and reference schedule',(t)=>{
  if(!fs.existsSync('courses_catalog.json')) return t.skip('courses_catalog.json not present on fresh clone')
  const all=Object.values(JSON.parse(fs.readFileSync('courses_catalog.json','utf8')).courses).map(prepare)
  assert.ok(all.length)
  assert.deepEqual(all.filter(c=>c.unknown).map(c=>c.id),[])
  const required=[...new Set(all.filter(c=>c.type==='方案内').map(c=>c.key))].slice(0,1)
  if(!required.length)return t.skip('no program courses')
  const result=solve(all,{required})
  assert.ok(result.top.length)
  for(const t of result.top){
    assert.deepEqual(issues(t.list),[])
    assert.ok(Number.isFinite(sum(t.list)))
  }
  console.log({classes:all.length,combinations:result.complete,ms:result.ms})
})
test('custom bell times propagate to calendar and reject overlap',()=>{
  const custom=[...defaults]
  custom[2]='10:05-10:45'
  setPeriods(custom)
  assert.ok(calendar([a],'2027-03-01').includes('DTSTART:20270301T020500Z'))
  custom[2]='09:05-10:45'
  assert.throws(()=>setPeriods(custom))
  setPeriods(defaults)
})
test('Zhuhai period 13 has its own bit at day and week boundaries',()=>{
  setPeriods(campusPeriods.panyu)
  const make=(id,t)=>prepare({class_id:id,course_name:id,teacher:'',time_place:t})
  const late=make('晚课','1周 星期日 第13节 北楼')
  assert.equal(late.unknown,false)
  assert.equal(conflict(late,make('早课','2周 星期一 第1节 南楼')),'')
  assert.equal(conflict(late,make('同晚','1周 星期日 第12-13节 东楼')),'撞课')
  assert.equal(parseTime('1周 星期日 第14节 东楼').length,0)
  assert.equal(stats([late]).late,1)
  assert.match(timetable([late],null,''),/核对校区/)
  assert.throws(()=>calendar([late],'2027-03-01'),/校区/)
  assert.throws(()=>png([late],'课表'),/校区/)
  setPeriods(campusPeriods.zhuhai)
  try {
    assert.equal(band(5),1)
    assert.equal(band(10),1)
    assert.equal(band(11),2)
    assert.equal(stats([make('下午','2周 星期一 第10节')]).late,0)
    const html=timetable([late],null,'')
    assert.match(html,/data-periods="13"/)
    assert.match(html,/20:50-21:35/)
    assert.match(html,/data-act="detail"/)
    const ics=calendar([late],'2027-03-01')
    assert.match(ics,/DTSTART:20270307T125000Z/)
    assert.match(ics,/DTEND:20270307T133500Z/)
  } finally {setPeriods(campusPeriods.panyu)}
  assert.equal(periods.length,12)
  assert.equal(band(10),2)
  assert.equal(stats([make('傍晚','2周 星期一 第10节')]).late,1)
  setPeriods(defaults)
})
test('manual editor uses the chosen campus and custom times without changing planner state',()=>{
  const edited={...a,name:'<名称>',clash:true,slots:[{...a.slots[0],room:'番禺教学大楼 A&B',from:'10:23',to:'11:37'}]}
  const html=timetable([edited],null,'',7,{manual:true,times:campusPeriods.zhuhai})
  assert.equal(html.match(/data-edit="add"/g).length,7*13)
  assert.match(html,/data-edit="add" data-id="6-13"/)
  assert.match(html,/data-edit="edit" data-id="1"/)
  assert.doesNotMatch(html,/data-act=|<名称>/)
  assert.match(html,/番禺教学大楼 A&amp;B/)
  assert.match(html,/10:23-11:37/)
  assert.match(html,/1-8周/)
  assert.match(html,/时间冲突/)
  const ics=calendar([edited],'2027-03-01',campusPeriods.zhuhai)
  assert.match(ics,/DTSTART:20270301T022300Z/)
  assert.match(ics,/DTEND:20270301T033700Z/)
  const panyu=timetable([a],null,'',7,{manual:true,times:campusPeriods.panyu})
  assert.equal(panyu.match(/data-edit="add"/g).length,7*12)
  assert.match(panyu,/10:30-12:10/)
  assert.equal(periods.length,13)
})

test('Zhuhai campus official 13 periods and period 13 conflict detection',()=>{
  assert.equal(defaults.length,13)
  assert.equal(defaults[0],'08:00-08:45')
  assert.equal(defaults[4],'12:40-13:25')
  assert.equal(defaults[9],'17:15-18:00')
  assert.equal(defaults[12],'20:50-21:35')
  assert.throws(()=>setPeriods(defaults.slice(0,11)))
  const period13=prepare({class_id:'p13',course_number:'戊',course_name:'戊',
    teacher:'教师',credit:'2',time_place:'1-16周 星期一 第13节 珠海,'})
  const period12=prepare({class_id:'p12',course_number:'己',course_name:'己',
    teacher:'教师',credit:'2',time_place:'1-16周 星期一 第12节 珠海,'})
  assert.deepEqual(period13.slots.map(s=>[s.start,s.end]),[[13,13]])
  assert.equal(period13.unknown,false)
  assert.equal(conflict(period13,period12),'')
  assert.equal(conflict(period13,{...period12,slots:[{...period12.slots[0],start:12,end:13}],
    mask:period13.mask}),'撞课')
  const ics=calendar([period13],'2027-03-01')
  assert.ok(ics.includes('DTSTART:20270301T125000Z'))
  assert.ok(ics.includes('DTEND:20270301T133500Z'))
})
