import {escape as e,seq,days,stats,sum,conflict,starred,blocked} from './scheduler.js'
import {miniature} from './timetable.js'

export const icon=name=>`<i data-lucide="${name}"></i>`
export const btn=(act,text,id='',cls='',title='')=>`<button class="${cls}" data-act="${act}" data-id="${e(id)}" ${title?`title="${e(title)}" aria-label="${e(title)}"`:''}>${text}</button>`
export const tool=(act,name,title,id='')=>btn(act,icon(name),id,'tool',title)
export const chip=(text,tone=0)=>`<span class="chip tone${tone}">${text}</span>`
export const check=(key,text,on,disabled=false)=>`<label><input type="checkbox" data-bind="${key}" ${on?'checked':''} ${disabled?'disabled':''}>${text}</label>`
export const select=(key,opts,val)=>`<select aria-label="${e(key)}" data-bind="${key}">${opts.map(([v,t])=>`<option value="${e(v)}" ${String(v)===String(val)?'selected':''}>${e(t)}</option>`).join('')}</select>`
export const split=(act,label,items)=>`<div class="split">${btn(act,label,'','primary')}<details><summary title="更多操作">${icon('chevron-down')}</summary><section>${items}</section></details></div>`

const modes=['排课','指挥室','余量','设置']
const symbols=['calendar-check','radio','radar','settings']

export function shell({s,data,page,list,online,auth}) {
  const total=sum(list)
  const a=auth||{}
  let authLabel='未认证 · 点击登录', authCls='bad', dotCls=''
  if(!online) { authLabel='本地服务重连中'; authCls='bad' }
  else if(a.connected) {
    authLabel=`已验证 · ${a.student_name||a.student_code}`
    authCls='tone0'
  } else if(a.cdp_open) {
    authLabel='等待本人登录'
    authCls='tone1'
    dotCls='warn'
  }
  document.querySelector('header').innerHTML=`<h1>${icon('graduation-cap')}暨大选课助手</h1>${data.demo?chip('离线示例 · 仅彩排',4):''}
    ${select('batch',data.batches.map(b=>[b.code,`${(data.campus||'').replace('校区','')} · ${b.type_code==='01'?'通选课预选':'专业课正选'}`]),s.batch)}
    <div class="grow"></div>
    ${btn('connection',`<i class="status ${dotCls}"></i>${e(authLabel)} ${icon('chevron-down')}`,'',authCls,'本人登录、验证会话与刷新目录')}
    ${btn('nav',s.creditLimit?`学分 ${total}/${s.creditLimit}`:`${total} 学分 · 上限待核`,3,s.creditLimit&&total>s.creditLimit?'bad':'tone1','在设置中核对本人学分上限')}
    <span class="chip tone3" title="当前时间及校准偏差" id="clock"></span>`
  document.querySelector('nav').innerHTML=modes.map((m,i)=>btn('nav',icon(symbols[i])+m,i,i===page?'active':'')).join('')
}

export const categories=['方案内','通选','体育','全校','官方已选']
export const sortOptions=[
  ['default','默认排序'],
  ['name','按课名 A-Z'],
  ['left','按余量最多'],
  ['credit','按学分最高'],
  ['time','按上课时间'],
  ['hot','按已选热度'],
]

function seatCount(value) {
  if(typeof value!=='number'&&!(typeof value==='string'&&/^\d+$/.test(value.trim())))return null
  const n=Number(value)
  return Number.isSafeInteger(n)&&n>=0?n:null
}
export function seatLeft(c) {
  const cap=seatCount(c?.capacity),used=seatCount(c?.selected)
  if(c?.stale||cap===null||used===null)return null
  return c.is_full===true||c.is_full==='1'?0:Math.max(0,cap-used)
}
const seatSort=c=>seatLeft(c)??-1
const selectedSort=c=>seatLeft(c)==null?-1:Number(c.selected)
const timeScore=c=>c.slots.length?Math.min(...c.slots.map(s=>s.day*100+s.start)):9999

function compareCourses(a,b,sortKey,plan,s) {
  const rankOf=c=>{
    if(s.fixed.includes(c.id)) return 0
    const g=plan.groups.find(x=>x.includes(c.id))
    return g?1+g.indexOf(c.id):10
  }
  switch(sortKey) {
    case 'name':
      return a.name.localeCompare(b.name,'zh-CN') || a.teacher.localeCompare(b.teacher,'zh-CN')
    case 'left':
      return seatSort(b)-seatSort(a) || a.name.localeCompare(b.name,'zh-CN')
    case 'credit':
      return b.credits-a.credits || a.name.localeCompare(b.name,'zh-CN')
    case 'time':
      return timeScore(a)-timeScore(b) || a.name.localeCompare(b.name,'zh-CN')
    case 'hot':
      return selectedSort(b)-selectedSort(a) || a.name.localeCompare(b.name,'zh-CN')
    default:
      return rankOf(a)-rankOf(b) || Number(starred(b,s.stars))-Number(starred(a,s.stars)) ||
        a.name.localeCompare(b.name,'zh-CN') || timeScore(a)-timeScore(b)
  }
}

export function isBundleOpen(key,totalBundles,ui) {
  if(ui.bundleToggle.has(key)) return ui.bundleToggle.get(key)
  if(ui.expandAll!==null) return ui.expandAll
  return Boolean(ui.q.trim() || ui.cell || totalBundles<=12)
}

function renderClassRow(c,{s,list,plan},compact=false) {
  const group=plan.groups.find(g=>g.includes(c.id))
  const hit=list.find(x=>x.key!==c.key && conflict(x,c))
  const isFixed=s.fixed.includes(c.id)
  const label=isFixed?'已选':group?'P'+(1+group.indexOf(c.id)):'+首选'
  const starFlag=starred(c,s.stars)?'★ ':''
  const noteFlag=s.notes[c.id]?' · 备注':''
  const left=seatLeft(c)
  const capCls=left==null?'':left===0?'capFull':'capOk'
  const counts=left==null?'余量未知':e(c.selected)+'/'+e(c.capacity)
  const titleHtml=compact
    ? `<strong>${starFlag}${e(c.teacher)}${noteFlag}</strong>
       <small>${e(c.short||'时间待核')} · <span class="${capCls}">${counts}</span></small>`
    : `<strong>${starFlag}${e(c.name)}${noteFlag}</strong>
       <small>${e(c.teacher)} · ${e(c.short||'时间待核')} · <span class="${capCls}">${counts}</span></small>`
  return `<article class="${compact?'subRow':''} ${group?.[0]===c.id||isFixed?'inPlan':''}" data-hover="${c.id}" title="${e(c.time_place+'\n'+(s.notes[c.id]||c.examText))}">
    ${btn('detail',titleHtml,c.id,'course')}
    ${hit?chip(conflict(hit,c),4):''}
    ${btn('first',label,c.id,'tiny '+(group?.[0]===c.id||isFixed?'selected':'tone0'))}
    ${btn('backup','备',c.id,'tiny tone5','加入备选')}</article>`
}

export function library({s,all,ui,list,plan}) {
  const tokens=ui.q.trim().toLowerCase().replaceAll('星期','周').split(/\s+/).filter(Boolean)
  const result=all.filter(c=>{
    if(ui.tab===4?!s.fixed.includes(c.id):ui.tab!==3&&c.type!==categories[ui.tab])return false
    if(ui.tab!==4&&blocked(c,s.banned))return false
    if(ui.star&&!starred(c,s.stars))return false
    if(ui.open&&!(seatLeft(c)>0))return false
    if((ui.safe||ui.cell)&&(c.unknown||list.some(x=>conflict(c,x))))return false
    if(ui.cell&&!c.slots.some(t=>seq(t.end-t.start+1).some(i=>`${t.day}-${t.start+i}`===ui.cell)))return false
    const haystack=[c.name,c.teacher,c.id,c.key,c.short,c.time_place,s.notes[c.id]].join(' ').toLowerCase()
    return tokens.every(q=>haystack.includes(q))
  })

  const map=new Map()
  for(const c of result) {
    if(!map.has(c.key)) map.set(c.key,{key:c.key,name:c.name,credits:c.credits,nature:c.nature,tone:c.tone,items:[]})
    map.get(c.key).items.push(c)
  }
  const bundles=[...map.values()]
  for(const b of bundles) {
    b.items.sort((a,x)=>compareCourses(a,x,ui.sort,plan,s))
    b.maxLeft=Math.max(...b.items.map(seatSort))
    b.maxSelected=Math.max(...b.items.map(selectedSort))
    b.minTime=Math.min(...b.items.map(timeScore))
    b.starred=b.items.some(x=>starred(x,s.stars))
    b.fixedItem=b.items.find(x=>s.fixed.includes(x.id))
    b.planGroup=plan.groups.find(g=>b.items.some(x=>x.id===g[0]))
    b.planRank=b.fixedItem?0:b.planGroup?1:2
  }

  bundles.sort((a,b)=>{
    switch(ui.sort) {
      case 'name': return a.name.localeCompare(b.name,'zh-CN')
      case 'left': return b.maxLeft-a.maxLeft || a.name.localeCompare(b.name,'zh-CN')
      case 'credit': return b.credits-a.credits || a.name.localeCompare(b.name,'zh-CN')
      case 'time': return a.minTime-b.minTime || a.name.localeCompare(b.name,'zh-CN')
      case 'hot': return b.maxSelected-a.maxSelected || a.name.localeCompare(b.name,'zh-CN')
      default:
        return a.planRank-b.planRank || Number(b.starred)-Number(a.starred) ||
          a.name.localeCompare(b.name,'zh-CN')
    }
  })

  let rows=''
  if(!result.length) {
    rows=`<p class="empty">${ui.tab===4?'暂无已选课（可点上方云端同步拉取官方课表）':'没有符合条件的课程'}</p>`
  } else if(!ui.grouped) {
    const flat=[...result].sort((a,b)=>compareCourses(a,b,ui.sort,plan,s))
    rows=flat.map(c=>renderClassRow(c,{s,list,plan},false)).join('')
  } else {
    rows=bundles.map(b=>{
      const open=isBundleOpen(b.key,bundles.length,ui)
      const activeClass=b.fixedItem?'已选':b.planGroup?`P1 · ${b.items.find(x=>x.id===b.planGroup[0])?.teacher||''}`:''
      const badge=b.fixedItem?chip('已选',0):b.planGroup?chip(`已排 ${b.planGroup.length}班`,0):''
      return `<section class="bundle ${open?'open':''}" data-bundle="${e(b.key)}">
        <button class="bundleHead" data-act="toggleBundle" data-id="${e(b.key)}" aria-expanded="${open}">
          <span class="bundleBar tone${b.tone}"></span>
          <div class="grow">
            <strong>${b.starred?'★ ':''}${e(b.name)}</strong>
            <small>${b.credits}学分 · ${b.items.length} 个班${activeClass?' · '+e(activeClass):''}</small>
          </div>
          ${badge}
          <span class="chev">${icon('chevron-down')}</span>
        </button>
        <div class="bundleBody"><div class="bundleInner">
          ${b.items.map(c=>renderClassRow(c,{s,list,plan},true)).join('')}
        </div></div>
      </section>`
    }).join('')
  }
  return {count:result.length,courseCount:bundles.length,rows}
}

export function queue({plan,by,s,ui,list}) {
  return plan.groups.map((g,i)=>{
    const c=by[g[0]],open=ui.expanded.has(c.key)
    const ranks=g.map((id,j)=>{
      const item=by[id], warning=list.some(x=>x.key!==item.key&&conflict(x,item))
      return `<div class="row rank" draggable="true" data-rank="${j}" data-hover="${id}">
        ${btn('preview',`P${j+1} · ${e(item.teacher)} ${warning?'冲突':''}`,id,warning?'bad':'',item.time_place)}
        ${item.batch_type==='01'?select('wish:'+id,[1,2,3].map(n=>[n,n+'志愿']),s.wishes[id]||1):''}
        <div class="grow"></div>${tool('remove','x','移出队列',id)}</div>`
    }).join('')
    return `<section class="group tone${c.tone} ${open?'open':''}" draggable="true" data-group="${i}" data-key="${e(c.key)}">
      ${btn('expand',`${icon('grip-vertical')}<b class="number">${String(i+1).padStart(2,'0')}</b>
        <div class="grow"><strong>${e(c.name)}</strong><small>${g.map((id,j)=>`P${j+1} ${e(by[id].teacher)}`).join(' / ')}</small></div><span class="chev">${icon('chevron-down')}</span>`,c.key,'groupName')}
      <div class="rankWrap"><div class="rankInner">${ranks}</div></div></section>`
  }).join('')||'<p class="empty">暂无首选课程</p>'
}

export function planner(ctx) {
  const {s,plan,ui,list,by,problems}=ctx, summary=stats(list)
  const lib=library(ctx)
  return `<div class="planner pageEnter">
    <aside class="catalog stack">
      <div class="row"><h2>课程库 <small id="count">(${lib.courseCount} 门 · ${lib.count} 班)</small></h2><div class="grow"></div>
      ${tool('openCloudScan','cloud-download','云端抓取最新课程 / 搜全校课')}${tool('reload','refresh-cw','刷新本地目录')}${tool('importCatalog','folder-input','合并课程目录')}</div>
      <div class="tabs">${categories.map((x,i)=>btn('tab',x,i,i===ui.tab?'active':'')).join('')}</div>
      <div class="search">${icon('search')}<input type="search" id="query" placeholder="搜索课程 / 教师 / 课号 / 教室" value="${e(ui.q)}"></div>
      <div class="row filters">${check('safe','隐藏冲突',ui.safe)}${check('open','仅看未满',ui.open)}
      ${btn('starOnly',icon('star'),'','tool '+(ui.star?'active':''),'只看星标')}</div>
      <div class="row sortBar">
        ${select('sort',sortOptions,ui.sort)}
        ${btn('toggleGroup',icon(ui.grouped?'layers':'list')+(ui.grouped?'按课整合':'平铺列表'),'','tiny '+(ui.grouped?'tone0':'tone5'),'切换按课程聚合/平铺显示')}
        ${ui.grouped?tool('toggleExpandAll',ui.expandAll===false?'chevrons-down-up':'chevrons-up-down','全部展开 / 折叠'):''}
      </div>
      ${ui.cell?btn('clearCell',`周${days[+ui.cell.split('-')[0]]} 第${ui.cell.split('-')[1]}节 ×`,'','tone0'):''}
      <div class="scroll grow" id="library">${lib.rows}</div>
    </aside>
    <section class="center stack">
      <div class="row"><h2>周课表</h2>${select('active',s.plans.map((p,i)=>[i,p.name]),s.active)}
        ${tool('plans','ellipsis','管理方案')}<div class="grow"></div>
        <select aria-label="校区作息" data-bind="bellCampus" title="只切换上课时间，不改变教务校区">
          ${!ctx.bellCampus?'<option value="">自定义作息</option>':''}
          <option value="zhuhai" ${ctx.bellCampus==='zhuhai'?'selected':''}>珠海</option>
          <option value="panyu" ${ctx.bellCampus==='panyu'?'selected':''}>番禺</option>
        </select>
        ${btn('manual',icon('pencil')+'手动编辑','','tone0')}
        <div class="legend">${['方案内','通选','其他','实验','体育'].map((x,i)=>`<span><i class="tone${i}"></i>${x}</span>`).join('')}</div></div>
      <div id="hint" aria-live="polite"></div><div id="grid" class="grow"></div>
    </section>
    <aside class="queue stack">${stage2Card(ctx.stage2,true)}
      <div class="row"><h2>选课优先队列 (${plan.groups.length} 项)</h2><div class="grow"></div>${tool('review','list-checks','查看冲突明细')}</div>
      ${s.recovery?btn('recovery','目录变化 · 查看恢复方法','','bad'):'<small>按组提交 · 拖拽调整优先级</small>'}
      <div class="scroll grow">${queue(ctx)}</div></aside>
    <footer><div class="row">${btn('review',`${icon('calendar-check')} 早八 ${summary.early} 天 · 空闲 ${summary.half} 半天`,'','tone0')}
      ${btn('review',problems.length?`${problems.length} 项待核`:'主备班无冲突','',problems.length?'bad':'tone0')}</div>
      ${btn('smart',icon('sparkles')+'智能排课','','primary fab')}
      ${split('command','进入指挥室',btn('runDiag','网络全面自检')+btn('dry','Dry-Run 彩排')+btn('openCloudScan','云端抓取最新课表')+btn('png','导出课表 PNG'))}
    </footer></div>`
}

export function smart({s,all,by},o) {
  const available=[...new Map(all.map(c=>[c.key,c.name]))].filter(([k])=>!o.required.includes(k)&&!s.fixed.some(id=>by[id].key===k))
  return `<div class="smart"><section class="stack scroll">
    <h3>${icon('graduation-cap')}必选课与避雷</h3>
    <div class="flow choices">${o.required.map(k=>{
      const name=all.find(c=>c.key===k).name
      return btn('unrequire',e(name.length>5?name.slice(0,4)+'…':name)+' ×',k,'tone0',name)
    }).join('')}
    ${select('require',[['','＋ 添加必选课'],...available],'')}</div>
    <div class="flow">${check('sport','体育 1 门',o.sport)}${check('general','通选 1 门',o.general)}</div>
    <small>已屏蔽 ${s.banned.length} 位教师 · 星标 ${s.stars.length} 项 · 已锁定 ${s.fixed.length} 门</small><small>${s.creditLimit?`学分上限 ${s.creditLimit}`:'未设置学分上限，请按本人额度核对'}</small>
    <hr><h3>${icon('sliders-horizontal')}软偏好权重</h3>
    ${['少早八','少晚课','整天 / 半天空闲','减少连堂','优先星标'].map((x,i)=>`<label class="slider">${x}<input type="range" data-weight="${i}" value="${o.weights[i]}"><b>${o.weights[i]}%</b></label>`).join('')}
    <hr><h3>${icon('lock-keyhole')}禁排时段锁</h3>
    <div class="locks"><i></i>${seq(5).map(d=>`<span>周${days[d]}</span>`).join('')}
    ${['上午','下午','晚上'].map((x,i)=>`<span>${x}</span>`+seq(5).map(d=>btn('lock',o.locks&1<<(3*d+i)?'×':'',3*d+i,o.locks&1<<(3*d+i)?'bad':'tone5',`周${days[d]}${x}`)).join('')).join('')}</div>
    ${check('backups','自动生成 P2 / P3 无冲突备选链',o.backups)}
    </section><div class="stack scroll" id="results"></div></div>`
}
export function results(r) {
  return `<h3 class="banner tone3">${icon('chart-column')}已检查 ${r.attempts.toLocaleString()} 个分支 · ${r.ms} ms · ${r.limited?'搜索达到上限':'可行组合 '+r.complete} · 精选 ${r.top.length} 套</h3>`+
    (r.top.map((t,i)=>`<section class="result ${i===0?'best':''}">
      <div class="flow"><h2>方案 #${i+1} · 综合 <em>${t.score}</em> 分</h2>
      ${chip(t.early+' 早八')}${chip(t.free[0]?t.free[0]+'全空':t.half+' 半天空闲',1)}${chip(sum(t.list)+' 学分',2)}
      ${chip(t.groups.reduce((n,g)=>n+g.length-1,0)+' 个备选',3)}</div>
      <div class="row">${miniature(t.list)}<div class="stack grow">
      <small>${e(t.list.map(c=>c.teacher).join(' / '))}</small>
      <div class="flow">${btn('previewSmart','预览',i,'tone0')}${btn('applySmart','套用方案',i,'primary')}</div></div></div>
      </section>`).join('')||'<p class="empty">没有满足条件的方案。请检查必选课、个人学分上限和禁排时段。</p>')
}

export function diagList(diag) {
  if(!diag?.checks?.length) return ''
  return `<div class="diagGrid">${diag.checks.map(c=>{
    const tone=c.status==='ok'?0:c.status==='warn'?1:4
    const mark=c.status==='ok'?'✓':c.status==='warn'?'!':'✕'
    return `<div class="diagItem tone${tone}">
      <div class="row"><strong>${mark} ${e(c.name)}</strong><div class="grow"></div>${c.latency_ms!=null?`<small>${c.latency_ms} ms</small>`:''}</div>
      <div>${e(c.summary)}</div>
      <small>${e(c.detail)}</small>
    </div>`
  }).join('')}</div>`
}

export function stage2Panel(target,brief=false) {
  if(!target)return ''
  const {phase,enabled,detail,checked_at,course_name,teacher,course_number,class_id,opens_at,ends_at}=target
  const status={off:'未启用',waiting:'等待开放',checking:'核对筛选结果',watching:'等待余量',
    selected:'已选中',pending:'待核验',blocked:'等待核对',expired:'已截止',stopped:'已停用'}
  const label=target.stale?'状态待刷新':status[phase]||'状态待核对'
  const tone=['blocked','pending'].includes(phase)?4:phase==='selected'?0:enabled?2:5
  if(brief)return `<div class="flow">
    <strong>第二阶段自动补选</strong>${chip(e(label),tone)}
    ${btn('nav',target.can_enable?'查看补选':'查看任务',2,'tiny outline')}</div>
    <small>${e(course_name)} · ${e(class_id)}</small>`
  const action=enabled?btn('stage2Stop','停用自动补选',class_id,'outline'):
    target.can_enable?btn('stage2Start','启用自动补选',class_id,'primary'):''
  return `<div class="row"><div class="grow">
    <div class="flow"><h3>第二阶段自动补选</h3>${chip(e(label),tone)}
      <strong>${e(course_name)}</strong><span>${e(teacher)}</span>
      <small>课程号 ${e(course_number)} · 班号 ${e(class_id)}</small></div>
    <div class="flow"><span role="status">${e(detail)}</span>
      ${checked_at?`<small>上次核对 ${e(checked_at)}</small>`:''}</div>
    <small>${e(opens_at)} 至 ${e(ends_at)}（北京时间） · 仅此班 · 请保持工作台打开和网络连接</small>
    <small>确认落选后每 1 秒检查原班余量。发现空位后复核课表和资格，已选同课就停止。</small>
  </div>${action}</div>`
}

function stage2Card(target,brief=false) {
  return `<section id="stage2Card" class="${brief?'':'panel'}" ${target?'':'hidden'}>${stage2Panel(target,brief)}</section>`
}

function resultPanel({s,by,data,pending,stage2}) {
  const label=id=>e(`${by[id]?.name||'教学班'} · ${id}`)
  if(data.demo)return `<section class="panel stack verify"><h2>离线示例</h2>
    <p>彩排只读取示例余量，不提交申请。请按所属校区开放时间登录，并更新目录以切换到正式课程。</p>
    <div class="flow">${btn('connection','本人登录','','tone0')}${btn('openCloudScan','更新教务目录','','primary')}</div></section>`
  return `<section class="panel stack verify">
    ${stage2Card(stage2,true)}
    <div class="row"><h2>待核验 · ${pending.items.length}</h2><div class="grow"></div>
    ${btn('reconcile',pending.busy?'复查中…':'只读复查','','primary')}</div>
    ${pending.error?`<small class="bad">${e(pending.error)}</small>`:''}
    ${pending.items.map(item=>`<div class="unresolved"><strong>${e(item.name||by[item.cid]?.name||'教学班')} · ${e(item.cid)}</strong>
      <small>${e(item.reason||'确认结果尚不明确')}</small>
      ${item.can_release?btn('releasePending','官网核对未选后解除',item.cid,'tiny bad'):''}</div>`).join('')}
    ${s.unresolved.length?`<div class="unresolved"><strong>需要人工核对</strong><small>${s.unresolved.map(e).join('、')} 无法精确匹配批次、教学班或实验班。请在官网核对，更新目录后重新同步已选。核对完成前暂停提交。</small></div>`:''}
    ${s.missingFixed.length?`<small class="bad">已选班号 ${s.missingFixed.map(e).join('、')} 未收录，请更新目录再同步。</small>`:''}
    <details><summary>已选 ${s.fixed.length} 班 · 已登记志愿 ${s.registered.length} 班</summary>
      <div class="flow">${s.fixed.map(id=>chip('已选 '+label(id))).join('')||'<small>暂无已同步的正式课程</small>'}</div>
      <div class="flow">${s.registered.map(id=>chip('志愿 '+label(id),1)).join('')}</div>
      <small>志愿登记后须等待学校筛选，最终结果请登录官网确认。</small>
    </details>
    <div class="flow">${btn('syncSelected',icon('cloud-download')+'同步已选与志愿','','tone0')}${btn('miss','未中课程转余量提醒','','outline')}</div>
  </section>`
}

export function command(ctx) {
  const {s,by,plan,run,opening,auth:a,diag,data,problems}=ctx
  const rows=run.groups??plan.groups
  const status=run.active?(run.live?chip(run.checking?'正在复核资格':run.armed?'定时待命 · 保持窗口打开':'已确认提交任务',4):chip('离线彩排中',1)):
    data.demo?chip('示例课程 · 禁止实操',4):ctx.pending?.items?.length?chip('请先核验',4):
    run.live&&run.groups?chip('任务已结束，请核对结果',2):chip('等待本人确认',2)
  const controls=run.active?btn('stop',icon('square')+'停止任务','','primary'):
    `${btn('dry',icon('flask-conical')+'离线彩排','','tone0')}
      ${data.demo?btn('openCloudScan','登录并更新目录','','primary'):
        btn('liveArm',icon('clock')+'确认后定时提交','','tone2')+
        split('liveNow',icon('list-checks')+'核对并提交',
          btn('liveGeneral','仅提交通选预选')+
          btn('arm','定时彩排')+
          btn('generalRun','仅通选彩排'))}`
  return `<div class="page stack pageEnter"><section class="panel stack countdown">
    <div class="row">
      <h3>${data.demo?'虚构课程和余量，仅供练习':(opening?'队列最早开放 '+e(opening):'请先选择课程')+' · '+(a.clock_synced?'教务校准时间':'本机时间')}</h3>
      ${status}
      <div class="grow"></div>
      ${btn('runDiag',icon('activity')+'连接检查','','tone2')}
      ${btn('connection',icon('key-round')+'本人登录','','tone0')}
    </div>
    <div class="row"><strong id="countdown"></strong><div class="grow"></div>${controls}</div>
    <div class="flow">
      ${btn('review',problems.length?`${problems.length} 项待核`:'主备班无冲突','',problems.length?'bad':'tone0')}
      ${chip(s.creditLimit?`学分上限 ${s.creditLimit}`:'学分上限待核',1)}
      ${check('defer','优先处理专业课',s.defer)}
      <small>开选前可确认定时。需要复核资格的班须同一时间开放，到点复核通过才会提交。</small>
    </div>
    ${diag?.checks?`<details class="diagBox" ${diag.open?'open':''}><summary>最近一次检查 ${e(diag.checked_at)} · ${diag.all_ok?'通过':'有待核对项'}</summary>${diagList(diag)}</details>`:''}
  </section>
    <div class="cols grow"><section class="panel scroll"><h2>选课进度 ${chip(run.live?'正式申请':'离线彩排',run.live?1:2)}</h2>
    <table><thead><tr><th>#</th><th>课程 / 老师</th><th>教学班</th><th>类型</th><th>当前状态</th><th>耗时</th></tr></thead>
    <tbody>${rows.map((g,i)=>{
      const step=run.steps[g[0]],c=by[step?.cid||g[0]]
      if(!c)return ''
      const registered=c.batch_type==='01'&&s.registered.includes(c.id)
      const rank=(registered&&s.registeredRanks?.[c.id])||s.wishes[c.id]||1
      const stTone=!step?(registered?1:2):step.phase==='已核实选中'?0:['已拒绝','待核验','模拟未中'].includes(step.phase)?4:1
      return `<tr><td>${i+1}</td><td>${e(c.name)}<small>${e(c.teacher)}${c.batch_type==='01'?` · 志愿 ${e(rank)}`:''}</small></td>
      <td>${e(c.id)}</td><td>${e(c.teaching_class_type||c.type)}</td><td title="${e(step?.detail||'')}">${chip(step?`P${e(step.rank||1)} ${e(step.phase)}`:registered?'志愿已登记':'待处理',stTone)}</td><td>${step?.ms!=null?e(step.ms)+'ms':'-'}</td></tr>`
    }).join('')}</tbody></table>${rows.length?'':'<p class="empty">先在排课页添加课程和备选班。</p>'}</section>
    <div class="stack"><section class="panel stack grow"><h2>执行记录</h2><div class="log grow scroll">${run.log.map(l=>`<div>${e(l)}</div>`).join('')||'彩排只使用本地目录，不会提交申请。'}</div></section>
    ${resultPanel(ctx)}</div></div></div>`
}

export function radar({s,by,watch,auth,data,stage2}) {
  const connected=auth.connected&&!data.demo
  const liveLabel=connected?'教务余量提醒':'本地目录提醒'
  return `<div class="page stack pageEnter"><section class="panel flow"><h3><i class="status ${connected?'':'warn'}"></i>${liveLabel} · ${watch.on?'巡航中':'已暂停'}</h3>
    <span>探测 ${watch.count} 次</span><div class="grow"></div>
    ${select('interval',[30,60,120,300].map(v=>[v,v+' 秒']),s.interval)}
    ${check('notify','桌面通知',s.notify)}${check('sound','提示音',s.sound)}
    <small>${stage2?'普通巡航仅提醒，提交需本人确认':'仅提醒，提交需本人确认'}</small>
    ${btn('probeRadar',icon('refresh-cw')+'立即探测','','tone0')}
    ${btn('watch',icon(watch.on?'pause':'play')+(watch.on?'暂停巡航':'开始巡航'),'','primary')}
    ${btn('addWatch',icon('plus')+'添加蹲守课','','tone5')}</section>
    ${stage2Card(stage2)}
    <div class="cols grow"><section class="panel stack"><h2>蹲守目标列表 (${s.radar.length} 门)</h2>
    <small>最近更新 ${e(watch.updated)} · ${connected?'只读查询教务余量':'当前为本地目录快照'}</small>
    ${watch.error?`<div class="unresolved bad" role="alert">${e(watch.error)}</div>`:''}
    <div class="scroll grow">${s.radar.map(id=>{
      const c=by[id],left=seatLeft(c)
      const counts=seatCount(c.selected)!=null&&seatCount(c.capacity)!=null?`${e(c.selected)} / ${e(c.capacity)}`:''
      const other=s.fixed.find(x=>by[x]?.key===c.key)
      return `<div class="target row">${btn('detail',icon(c.type==='体育'?'medal':'book-open'),id,'stamp tone'+c.tone,'课程详情')}
      <div class="grow"><strong>${e(c.name)} · ${e(c.teacher)}</strong><small>${e(c.short)} · cid=${c.id}</small></div>
      <label>${c.stale&&counts?'上次 '+counts:left==null?'':counts}${left!=null&&Number(c.capacity)>0?`<progress value="${+c.selected}" max="${+c.capacity}"></progress>`:''}</label>
      ${other?chip(other===id?'已选本班':'已选其他班',1):left==null?chip('余量未知',1):chip(left?'余量 '+left:'已满',left?0:4)}
      ${!other&&left>0&&connected&&!watch.error&&!s.unresolved.length?btn('snatchOne','核对并提交',id,'tiny primary'):''}
      ${tool('radar','x','移出雷达',id)}</div>`
    }).join('')||'<p class="empty">尚未添加蹲守课程</p>'}</div></section>
    <section class="panel timeline scroll"><h2>余量波动与命中记录</h2>
    ${s.history.map((l,i)=>`<div><small>${e(l.time)}</small><p class="tone${i%4}">${e(l.text)}</p></div>`).join('')||'<p>暂无余量变化记录</p>'}</section>
    </div></div>`
}

export function settings({s,data,offset,all,auth}) {
  const a=auth||{}
  const labels=['本人登录与课程目录','学分和课表时间','选课顺序与复查','外观与数据导出']
  const icons=['panel-top','zap','shield-check','palette']
  const head=i=>`<h2><span class="stamp tone${i}">${icon(icons[i])}</span>${labels[i]}</h2>`
  const segments=(key,text)=>`<div class="tabs">${text.map((v,i)=>btn('set',v,key+':'+i,s[key]===i?'selected':'')).join('')}</div>`
  const managed=a.managed_edge===true
  const authSummary=a.connected?e(`已验证 · ${a.student_name||a.student_code}`):
    managed?'请在独立 Edge 中登录':'请在学校标签页登录'
  return `<div class="page settings pageEnter">
    <div class="tiles scroll">
    <section class="panel stack">${head(0)}
      <label>认证状态 ${chip(authSummary,a.connected?0:a.cdp_open?1:4)}</label>
      <small>本地目录 ${all.length} 个教学班 · ${e(data.updated)} · ${e(data.campus)}</small>
      <p>${managed?'独立 Edge 默认在后台运行。需要重新登录时，学校窗口会自动打开。要手动选择轮次，请打开学校窗口。核验完成后会自动回到后台。':'按校区开放时间登录，手动完成身份验证。进入选课页后验证会话，再更新本学期课程。'}</p>
      <div class="flow">
        ${btn('launchCdp',icon('globe')+(managed?'打开学校窗口':'打开登录浏览器'),'','primary')}
        ${btn('refreshCdp',icon('key-round')+'验证本人会话','','tone0')}
        ${btn('openCloudScan',icon('cloud-download')+'更新教务目录','','tone1')}
        ${btn('tour','看排课图解','','tone5')}
      </div>
    </section>
    <section class="panel stack">${head(1)}
      <label>个人学分上限<input type="number" data-bind="creditLimit" step="any" min="0" placeholder="待核对" value="${e(s.creditLimit??'')}"></label>
      <small>请填写本学期可选的总学分。留空时只校验时间和备选冲突，需自行核对额度。</small>
      <div class="row">
        <label class="grow">第一周周一<input type="date" data-bind="monday" value="${e(s.monday)}"></label>
        ${btn('periods',s.periods?'自定义节次 · 编辑':'核对节次时间','','tone2')}
      </div>
    </section>
    <section class="panel stack">${head(2)}
      ${check('defer','先处理专业课，再处理通选预选',s.defer)}
      <small>不会自动退课。余量变化只提醒，提交前需要本人确认。遇到待核验记录请在指挥室只读复查。</small>
      <h3>已屏蔽教师</h3><div class="flow">${s.banned.map(t=>btn('unban',e(t)+' ×',t,'tone4')).join('')||'暂无'}</div>
      <div class="flow">${btn('syncSelected','云端同步官方已选','','tone0')}${btn('review','查看时间冲突','','tone1')}</div>
    </section>
    <section class="panel stack">${head(3)}
      <div class="row">主题种子<div class="grow"></div>${['鼠尾草绿','雾霾蓝靛','暖陶土','暮色薰衣草'].map((v,i)=>btn('set',s.seed===i?'✓':'','seed:'+i,'swatch seed'+i,v)).join('')}</div>
      <div class="row">主题模式 ${segments('theme',['浅色','深色','跟随系统'])}</div>
      <div class="row">界面密度 ${segments('density',['桌面紧凑','标准舒适'])}</div>
      <div class="flow">${btn('json','导出 JSON','','tone0')}${btn('importPlan','导入方案','','tone2')}${btn('png','高清 PNG','','tone1')}${btn('ics','手机日历 .ics','','tone3')}</div>
    </section></div></div>`
}
