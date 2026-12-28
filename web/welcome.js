import {escape as e} from './scheduler.js'
import {icon,btn} from './views.js'

const steps=['本人登录','验证账号','读取课程']
const edgePages={
  idle:['用当前 Edge 登录','在你平时用的 Edge 里打开选课官网。如果学校登录仍有效，就能直接进入。已打开选课页也可以单独检测。'],
  waiting:['正在检测学校登录状态','请在 Edge 里等待学校页面加载。看到登录框时，请在学校页面完成登录。'],
  login:['请在学校页面登录','在 Edge 里完成统一身份认证，等页面跳转到本科选课系统。'],
  course:['已打开本科选课页','还未确认是否登录成功。等页面加载完毕后，再回来查看结果。'],
  unknown:['暂时无法识别登录状态','请切回 Edge，确认打开的是学校选课页，再回来重新检测。'],
  network:['学校页面未能加载','请检查网络连接，稍后再打开学校登录页。'],
  expired:['本次检测已结束','请重新打开选课页，检查学校登录状态。'],
  signed_in:['已识别学校登录','仅根据选课页面识别到登录状态。助手尚未核验账号，暂时无法读取课程。']
}
export function retryProgress(f){
  if(f.retry!=='waiting'&&!(f.retry==='checking'&&f.attempts>0))return ''
  const next=f.retry==='waiting'&&f.seconds>0?f.seconds+' 秒后自动重试':'正在重新打开选课入口…'
  return '已重试 '+f.attempts+' 次 · '+next
}
export function welcome(a,f){
  const managed=a.managed_edge===true
  const switching=managed&&a.edge_switching
  const background=managed&&a.background_edge
  const daily=!managed&&a.everyday_edge
  const done=f.done&&(!managed||a.connected)
  const gateway=!a.connected&&['502','503','504'].includes(f.gateway)?f.gateway:''
  const progress=!a.connected&&retryProgress(f)
  const stopped=!a.connected&&f.retry==='stopped'
  const closed=!a.connected&&!switching&&f.retry==='closed'
  const checking=!a.connected&&(switching||['available','checking'].includes(a.restore))
  const unavailable=!a.connected&&a.restore==='unavailable'
  const errorPage=gateway||progress||stopped
  const pageOnly=daily&&!a.connected&&!a.cdp_open&&!done&&!errorPage&&!checking
  const verify=pageOnly?a.page_state==='signed_in':
    !checking&&!unavailable&&!errorPage&&!closed&&(a.cdp_open||a.restore==='login')
  const current=done?3:a.connected?2:verify?1:0
  const who=[a.student_name,a.campus_name].filter(Boolean).map(e).join(' · ')
  const titles=['先登录学校选课系统','登录后，回到这里验证','读取你的本学期课程','可以开始排课了']
  const body=[
    '点下方按钮，在助手打开的学校窗口登录。进入本科选课页后，保留该窗口，按 Alt + Tab 回到这里。',
    '进入本科选课页后，保留学校窗口，按 Alt + Tab 切回这里，再点下方按钮。',
    '请先核对上方的姓名和校区。接下来会读取可选课程、官方已选和已登记志愿。',
    '回到排课页，左侧搜索课程，选好老师后点「+首选」。同一门课的其他班可以点「备」。'
  ]
  let act=['welcomeLaunch','welcomeVerify','welcomeScan','welcomeEnter'][current]
  let label=['打开学校登录窗口','我已登录，验证账号',f.scanned?'重新同步已选与志愿':'读取课程和已选记录','开始排课'][current]
  let tip=['只在学校窗口输入账号和密码。','找不到登录窗口时，可以按 Alt + Tab 切换。','这一步只读取记录，不会发起选课或退课。','看到「待核验」时，先到指挥室复查。'][current]
  const date=Date.now()
  const showDates=date>=Date.parse('2026-12-21T00:00:00+08:00')&&date<Date.parse('2027-01-01T10:00:00+08:00')
  const beforeOpening=showDates&&date<Date.parse('2026-12-28T10:00:00+08:00')
  let retry=''
  if(errorPage){
    retry=btn('welcomeVerify','我已进入选课页，验证账号','','reopen')
    tip='请勿重复使用报错页面里的临时链接。'
  }else if(current===1&&f.retry==='checking'){
    retry=btn('welcomeStopRetry','停止重试','','reopen')
    tip='遇到 502 会自动重试。按 Alt + Tab 切换到学校窗口。'
  }else if(current===1){
    retry=btn('welcomeRestore','误关了学校页？重新检测并打开','','reopen')
    tip='只能识别助手打开的学校窗口。'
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
    body[0]='点下方按钮继续检测。若已进入选课页，可以直接验证账号。'
    label='继续检测学校窗口'
  }else if(gateway){
    titles[0]='学校认证页返回 '+gateway
    body[0]='登录页面没有加载成功。请先关闭报错的学校窗口，保留工作台。'+(beforeOpening?'等本人校区开放后，再从选课入口重试。':'稍后从选课入口重新打开。若仍报错，可换用手机热点对照。')
    label='关闭错误窗口后，从选课入口重试'
  }else if(closed){
    titles[0]='学校选课页已关闭'
    body[0]='点下方按钮，助手会重新打开选课入口并检查登录状态。如果学校仍认可上次登录，就不用再输入密码。'
    act='welcomeRestore'
    label='重新打开学校页并检测'
    tip='下次切回助手时，用 Alt + Tab 或最小化学校窗口。'
  }else if(checking){
    titles[0]='正在检查登录状态'
    body[0]=managed?'正在后台检查上次登录。助手会尝试进入上次的选课轮次，核验账号并刷新课程。':'工作台正在核对专用浏览器里的登录状态。验证成功后，会自动打开你的课表或进入读取课程这一步。'
    act=f.retry==='checking'?'welcomeStopRetry':'welcomeRestore'
    label=act==='welcomeStopRetry'?'停止检测':'正在连接工作台…'
    tip=managed?'需要重新登录时，学校窗口会自动打开。':'如果学校窗口已经打开，请先保留它。'
  }else if(unavailable){
    titles[0]='暂时无法确认登录状态'
    body[0]=managed?'点「重新检测」检查独立 Edge 中的学校选课页。如果页面已关闭，助手会重新打开。':'点「重新检测」会检查助手打开的学校页。如果页面已关闭，会自动重新打开。'
    act='welcomeRestore'
    label='重新检测'
    tip='如果学校页还在加载，请等几秒再检测。'
  }else if(a.restore==='login'){
    titles[1]='学校需要你登录'
    body[1]='请在学校窗口完成登录。看到本科选课页后，不要关掉它，按 Alt + Tab 回到这里验证。'
  }
  if(a.direct_enabled&&!errorPage&&!checking&&!unavailable&&!closed){
    if(current===0)tip='学校登录和账号验证会自动直连，无需关闭 VPN。'
    if(current===1&&a.direct_ready)tip='已启用学校直连。请在助手打开的窗口登录。'
    if(current===2&&a.direct_used)tip='已通过直连核验账号。读取课程不会提交选课。'
  }
  if(managed){
    const openWindow=btn('welcomeShow','打开学校窗口','','reopen')
    if(switching){
      titles[0]='正在切换学校窗口'
      body[0]='助手正在切换独立 Edge 的运行方式。请稍候，切换完成后会继续检查登录状态。'
      label='正在切换…'
      retry=''
      tip='请保留工作台。'
    }else if(background&&errorPage){
      if(progress){
        body[0]='助手会在后台重新打开选课入口。无需手动刷新。'
        tip='需要重新登录时，学校窗口会自动打开。'
      }else if(gateway&&!stopped){
        body[0]='学校页面暂时无法加载。请稍后重试或检查校园网连接。'
        label='重新检测'
      }else body[0]='点下方按钮继续在后台检查登录状态。'
      retry=openWindow
    }else if(unavailable){
      body[0]='请先重新检测。如果仍无法确认登录状态，可手动打开学校窗口检查。'
      retry=openWindow
    }else if(closed){
      body[0]='助手可以在后台恢复上次登录。需要你登录时会自动打开学校窗口。'
      label='重新检测'
      tip='也可以手动打开学校窗口。'
      retry=openWindow
    }else if(!errorPage&&!checking&&current===0){
      titles[0]='登录学校选课系统'
      body[0]='独立 Edge 会在后台检查上次登录。需要你登录时才会打开学校窗口。进入选课列表后会自动核验账号并刷新课程。'
      label='检查登录状态'
      tip=a.direct_enabled?'助手会尝试通过校园网直连学校网站。':'只在学校窗口输入账号和密码。'
    }else if(current===1){
      titles[1]='请在学校窗口登录'
      body[1]='请在独立 Edge 窗口完成登录。进入选课列表后，助手会自动核验账号并回到后台。'
      if(a.page_kind==='course'){
        titles[1]='正在进入选课列表'
        body[1]='助手正在尝试恢复上次的轮次并点击「开始选课」。进入列表后会自动核验账号并刷新课程。'
        if(a.round_step==='manual'){
          titles[1]='请在学校窗口选择轮次'
          body[1]='首次使用或无法确定上次轮次时，请选择已开放的轮次并点「确认」。如果仍停在首页，请点「开始选课」。进入列表后会自动刷新课程。'
        }
      }
      if(background){
        if(a.page_kind!=='course'){
          titles[1]='正在检查登录状态'
          body[1]='独立 Edge 正在后台连接学校。需要重新登录时，学校窗口会自动打开。'
        }
        act='welcomeShow'
        label='打开学校窗口'
        if(a.page_kind==='course'&&a.round_step==='manual'){
          titles[1]='请手动选择选课轮次'
          body[1]='未能自动进入上次轮次。打开学校窗口，选择开放的轮次并点「确认」和「开始选课」。'
          label='手动选择轮次'
        }
        retry=btn('welcomeRestore','重新检测','','reopen')
        tip=a.direct_ready?'正在通过校园网直连学校网站。':'请保留工作台。'
      }else if(a.direct_enabled&&a.direct_ready)tip='已启用校园网直连。请保留选课页。'
    }else if(current===2&&f.busy){
      titles[2]='正在更新课程'
      body[2]='助手正在读取可选课程、官方已选和预选志愿。请保留工作台。'
    }else if(current===2&&f.cached){
      retry=btn('welcomeCached','使用已保存的课程目录','','reopen')+retry
      tip='已保存的目录和已选记录可能不是最新的，请在选课前核对。'
    }
    if(current===2&&background&&f.error)retry+=openWindow
  }else if(pageOnly){
    const state=Object.hasOwn(edgePages,a.page_state)?a.page_state:'idle'
    const recheck=!['idle','network','expired'].includes(state)
    titles[current]=edgePages[state][0]
    body[current]=edgePages[state][1]
    act=recheck?'welcomePageCheck':'welcomeLaunch'
    label=recheck?'重新检测登录状态':'打开学校登录页'
    tip=state==='signed_in'?'可以直接在学校网页选课。连接扩展后，助手才能核验账号。':'请让选课标签页在前台停留几秒，再切回这里。'
    retry=(recheck?btn('welcomeLaunch','重新打开学校登录页','','reopen'):btn('welcomePageCheck','检测已打开的选课页','','reopen'))+
      btn('edgeSetup','连接扩展以读取课程','','reopen')
  }else if(daily){
    if(current===0&&!errorPage&&!checking){
      titles[0]=unavailable?'请重新连接学校标签页':'用当前 Edge 登录'
      body[0]='点击下方按钮，在你平时的 Edge 里打开选课官网。已有的学校登录仍有效时，可以直接进入。'
      label='打开学校登录窗口'
      act='welcomeLaunch'
      tip='请保留学校标签页，等待助手核验账号。'
      retry=btn('edgeSetup','连接扩展以读取课程','','reopen')
    }
    if(current===1){
      titles[1]='等待学校确认登录'
      body[1]='请在刚打开的学校标签页完成登录，进入本科选课页后保留该标签页。助手会自动核验账号。'
      tip='可以直接点回工作台标签页查看结果。'
      retry=btn('welcomeRestore','重新打开学校标签页','','reopen')
    }
  }
  const hint=f.error||(pageOnly?a.page_error:errorPage||checking?'':a.error)||''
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
        ${done?`<div class="totals">目录 ${f.count} 个班　已选 ${f.fixed} 个班　志愿 ${f.wishes} 条</div>`:''}
        ${hint?`<div class="helpError" role="alert">${e(hint)}</div>`:f.notice?`<div class="totals" role="status">${e(f.notice)}</div>`:''}
        ${progress?`<div id="loginRetry" class="totals" role="timer" aria-live="off">${e(progress)}</div>`:''}
        <button class="primary startAction" data-act="${act}" ${f.busy||f.disconnected||switching||a.restore==='available'?'disabled':''}>${f.busy?'<i class="spin"></i>'+e(f.busy):progress||checking?label:label+' <span>→</span>'}</button>
        <small>${tip}</small>${!f.busy?retry:''}
      </div>
      <div class="tourEntry">${btn('manual','手动课表 · 免登录','','tone0')}${btn('tour','看排课图解 →')}</div>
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
