import {escape as e} from './scheduler.js'
import {icon,btn} from './views.js'

const steps=['本人登录','验证账号','读取课程']
export function retryProgress(f){
  if(f.retry!=='waiting'&&!(f.retry==='checking'&&f.attempts>0))return ''
  const next=f.retry==='waiting'&&f.seconds>0?f.seconds+' 秒后自动重试':'正在重新打开选课入口…'
  return '已重试 '+f.attempts+' 次 · '+next
}
export function welcome(a,f){
  const gateway=!a.connected&&['502','503','504'].includes(f.gateway)?f.gateway:''
  const progress=!a.connected&&retryProgress(f)
  const stopped=!a.connected&&f.retry==='stopped'
  const checking=!a.connected&&['available','checking'].includes(a.restore)
  const unavailable=!a.connected&&a.restore==='unavailable'
  const errorPage=gateway||progress||stopped
  const current=f.done?3:a.connected?2:!checking&&!unavailable&&!errorPage&&(a.cdp_open||a.restore==='login')?1:0
  const who=[a.student_name,a.campus_name].filter(Boolean).map(e).join(' · ')
  const titles=['先登录学校选课系统','登录后，回到这里验证','读取你的本学期课程','可以开始排课了']
  const body=[
    '点下方按钮，在新打开的学校窗口里自己登录。进入选课页面后，保持窗口打开，切回这里。',
    '在新窗口完成登录，进入选课页面后再点下方按钮。还在学校首页的话，先进入本科选课系统。',
    '请先核对上方的姓名和校区。接下来会读取可选课程、官方已选和已登记志愿。',
    '回到排课页，左侧搜索课程，选好老师后点「+首选」。同一门课的其他班可以点「备」。'
  ]
  let act=['welcomeLaunch','welcomeVerify','welcomeScan','welcomeEnter'][current]
  let label=['打开学校登录窗口','我已登录，验证账号',f.scanned?'重新同步已选与志愿':'读取课程和已选记录','开始排课'][current]
  let tip=['只在学校窗口输入账号和密码。','找不到登录窗口时，可以按 Alt + Tab 切换。','这一步只读取记录，不会发起选课或退课。','看到「待核验」时，先到指挥室复查。'][current]
  const date=Date.now()
  const showDates=date>=Date.parse('2026-12-21T00:00:00+08:00')&&date<Date.parse('2027-01-01T10:00:00+08:00')
  const beforeOpening=showDates&&date<Date.parse('2026-12-28T10:00:00+08:00')
  const early=current===0&&!errorPage&&!checking&&!unavailable&&beforeOpening
  if(early){
    titles[0]='预选还没开放'
    body[0]='现在可以先看排课图解。等本人校区开放后，再从这里打开学校登录窗口。'
  }
  let retry=''
  if(errorPage){
    retry=btn('welcomeVerify','我已进入选课页，验证账号','','reopen')
    tip='请勿重复使用报错页面里的临时链接。'
  }else if(current===1&&f.retry==='checking'){
    retry=btn('welcomeStopRetry','停止重试','','reopen')
    tip='遇到 502 会自动重试。按 Alt + Tab 切换到学校窗口。'
  }else if(current===1){
    retry=btn('welcomeLaunch','关闭学校窗口后重新打开','','reopen')
  }else if(current===2){
    retry=btn('welcomeVerify','重新验证账号','','reopen')
  }
  if(progress){
    titles[0]='学校认证页返回 502'
    body[0]='请保留学校登录窗口。工作台会在同一窗口重新打开选课入口，无需手动刷新。'
    act='welcomeStopRetry'
    label='停止重试'
    tip='登录框出现后会自动停止，请在学校窗口自行登录。'
  }else if(stopped){
    titles[0]='已停止自动重试'
    body[0]='要再次尝试，请先关闭原来的学校窗口，再点下方按钮。若已进入选课页，可以直接验证账号。'
    label='重新打开学校登录窗口'
  }else if(gateway){
    titles[0]='学校认证页返回 '+gateway
    body[0]='登录页面没有加载成功。请先关闭报错的学校窗口，保留工作台。'+(beforeOpening?'等本人校区开放后，再从选课入口重试。':'稍后从选课入口重新打开。若仍报错，可换用手机热点对照。')
    label='关闭错误窗口后，从选课入口重试'
  }else if(checking){
    titles[0]='正在检查登录状态'
    body[0]='工作台正在核对专用浏览器里的登录状态。验证成功后，会自动打开你的课表或进入读取课程这一步。'
    act=f.retry==='checking'?'welcomeStopRetry':'welcomeRestore'
    label=act==='welcomeStopRetry'?'停止检测':'正在连接工作台…'
    tip='如果学校窗口已经打开，请先保留它。'
  }else if(unavailable){
    titles[0]='暂时无法确认登录状态'
    body[0]='如果学校页面还在加载，请稍等片刻再检测。暂时不用重新输入账号和密码。'
    act='welcomeRestore'
    label='重新检测'
    tip='也可以在学校窗口查看当前页面。'
    retry=btn('welcomeLaunch',a.cdp_open?'关闭学校窗口后重新打开':'打开学校登录窗口','','reopen')
  }else if(a.restore==='login'){
    titles[1]='学校需要你登录'
    body[1]='请在学校窗口完成登录。进入选课页后，回到这里验证账号。'
  }
  const hint=f.error||(errorPage||checking?'':a.error)||''
  return `<div class="introWrap"><div class="introMain">
  <div class="introLeft">
    <div class="blankWeek" aria-hidden="true">
      <div class="blankHead"><span>${icon('calendar-check')} 周课表</span><small>${current===3?'已读取':current===2?'等待读取':'尚未读取'}</small></div>
      <div class="weekDays">${[...'一二三四五'].map(x=>'<span>周'+x+'</span>').join('')}</div>
      <div class="weekBody">${Array(15).fill('<i></i>').join('')}</div>
      <div class="weekCaption">${icon(current===3?'calendar-check':'book-open')}${current===3?'课程目录已就绪':'课表暂时为空'}</div>
    </div>
    <div class="introLead"><h2>${current===3?'下一步，选老师和时间':'从自己的课表开始'}</h2>
      <p>${current===3?'先核对已选课程，再把想上的课加入方案。':current===2?'已验证本人账号，下一步读取教务目录。':'验证本人账号后，才能读取课程。'}</p></div>
    ${showDates?`<div class="dates"><b>本科预选开放时间</b>
      <div><span>石牌、深圳、珠海</span><strong>12 月 28 日 10:00</strong></div>
      <div><span>番禺</span><strong>12 月 29 日 10:00</strong></div>
      <small>请在本人校区开放后登录。<a href="https://jwc.jnu.edu.cn/2026/1221/c6765a869420/page.htm" target="_blank" rel="noreferrer">查看教务处通知 ↗</a></small></div>`:
      '<div class="dates">请按学校通知，在本人校区开放后登录。</div>'}
    </div>
    <section class="introRight">
      <ol aria-label="准备进度">${steps.map((s,i)=>`<li class="${i<current?'past':i===current?'now':''}" ${i===current?'aria-current="step"':''}><b>${i<current?'✓':i+1}</b>${s}</li>`).join('')}</ol>
      <div class="introContent" aria-live="polite">
        ${current>=2?'<div class="who"><i class="status"></i>已验证 · '+(who||'本人账号')+'</div>':''}
        <h2>${titles[current]}</h2><p>${body[current]}</p>
        ${f.done?`<div class="totals">目录 ${f.count} 个班　已选 ${f.fixed} 个班　志愿 ${f.wishes} 条</div>`:''}
        ${hint?`<div class="helpError" role="alert">${e(hint)}</div>`:f.notice?`<div class="totals" role="status">${e(f.notice)}</div>`:''}
        ${progress?`<div id="loginRetry" class="totals" role="timer" aria-live="off">${e(progress)}</div>`:''}
        ${early&&!f.busy?btn('tour','先看排课图解 <span>→</span>','','primary startAction'):''}
        <button class="${early&&!f.busy?'reopen':'primary startAction'}" data-act="${act}" ${f.busy||f.disconnected||a.restore==='available'?'disabled':''}>${f.busy?'<i class="spin"></i>'+e(f.busy):progress||checking?label:label+' <span>→</span>'}</button>
        <small>${tip}</small>${!f.busy?retry:''}
      </div>
      <div class="tourEntry">${early?'<span>图解使用虚构数据，不会读取账号或提交选课。</span>':'<span>第一次用？</span>'+btn('tour','看排课图解 →')}</div>
    </section>
  </div></div>`
}

const frames=[
  ['query','搜一门课','在「排课」页左边输入课程名。这里演示搜索「新能源技术」。搜不到时可以换到「全校」，取消「隐藏冲突」和「仅看未满」。',[103,151,276,37]],
  ['first','选择首选班','点王老师那行的「+首选」。它会出现在中间的课表和右边的队列里。加入方案不会提交到学校。',[298,352,49,27]],
  ['extra','同一门课加备选','换个例子，搜索「工程热力学」。林老师是首选 P1，何老师是备选 P2。再点许老师旁边的「备」，就有了 P3。',[352,463,28,27]],
  ['order','解决撞课','林老师的课和新能源技术都在周一第 3、4 节。展开右侧课程，点林老师那行的 ×，从本地方案移除该班。',[1385,197,30,30]],
  ['fixed','检查主备顺序','何老师现在排在第一位。可以拖动右侧的课程调整优先级。检查所有备选和已选课能否同时排下。',[1135,130,292,143]],
  ['home','进入指挥室','接下来用另一份方案演示满员切换。点排课页的「进入指挥室」。',[1242,841,133,46]],
  ['dry','先离线彩排','点「离线彩排」试跑。彩排只用目录里的人数，不发真实申请。请勿把「核对并提交」当作练习按钮。',[1108,156,128,48]],
  ['result','怎么看彩排结果','P2 模拟确认表示首选满员，备选在演练中成功。真实选课后还要到官网核对。预选志愿登记后仍需等待学校筛选。',[582,412,217,67]]
]
export function tourBody(i){
  const [key,title,copy,[x,y,w,h]]=frames[i]
  const next=i===frames.length-1?'close':'tourNext'
  return `<div class="tourBody"><div class="tourPic"><img alt="排课演示 · ${title}" src="/guide/${key}.png">
    <button aria-label="继续" data-act="${next==='close'?'close':'advanceTour'}" style="left:${Math.max(x-6,2)/14.4}%;top:${(y-5)/9}%;width:${(w+12)/14.4}%;height:${(h+10)/9}%"></button></div>
    <div class="tourSide"><small>第 ${i+1} 步 / 共 ${frames.length} 步</small><h3>${title}</h3>
    <p>${copy}</p><div class="flow">${i>0?btn('tourPrev','上一步','','tone5'):''}${btn(next,next==='close'?'完成练习':'下一步 →','','primary')}</div></div></div>`
}
