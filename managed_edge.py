"""One persistent, app-owned Edge profile. Keep the school session inside Edge."""
import asyncio
import contextlib
import json
import math
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

import campus_direct
import jnu_auth
import login_network
from edge_link import EdgeLink, ALLOWED
from runtime_paths import browser_environment, data_dir

HOME = 'https://jwxk.jnu.edu.cn/'
SCRIPT = Path(__file__).with_name('school_request.js').read_text(encoding='utf8')
ROUND = Path(__file__).with_name('round_navigation.js').read_text(encoding='utf8')
CHECK = login_network._INSPECT
LOGIN_PROMPT = r"""() => {
    if (top !== self || !['https://jwxk.jnu.edu.cn','https://auth4.jnu.edu.cn',
                         'https://icas.jnu.edu.cn'].includes(location.origin)) return false
    const visible = el => el.getClientRects().length && getComputedStyle(el).visibility==='visible'
    const shown = selector => Array.from(document.querySelectorAll(selector)).some(visible)
    if (shown('input[type=password],input[autocomplete=one-time-code]')) return true
    if (location.hostname==='jwxk.jnu.edu.cn') {
        return location.pathname==='/' && shown('#index_login_btn,.login_box_landing_btn') &&
               !shown('#courseBtn,input[name=electiveBatchSelect]')
    }
    return shown('input[autocomplete=username],input[name=username],#qrcode,.qrcode,#qrCode,#captcha')
}"""


def school(page):
    return bool(page and not page.is_closed() and
                login_network.is_school_page({'type':'page','url':page.url}))


def course(page):
    return school(page) and urlsplit(page.url).hostname == 'jwxk.jnu.edu.cn'


def folder():
    # Reuse the dedicated profile of prior portable editions. No import from Edge.
    root=data_dir(__file__) / '.browser_profile_edge'
    if any(jnu_auth._linked(p) for p in (root.parent,root,root/'Default')):
        raise ValueError('独立 Edge 目录有重定向，请核对助手数据目录。')
    return root


def has_profile():
    try:
        return (folder()/'Default').is_dir()
    except (OSError, ValueError):
        return False


def round_hint(batch):
    if not isinstance(batch, dict):
        return None
    code, name = batch.get('code'), batch.get('name')
    if (isinstance(code, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', code)
            and isinstance(name, str) and 0 < len(name.strip()) <= 160):
        return dict(code=code, name=name.strip())


def verified_round(student, path):
    """Use the current round, never the first item in a list of available rounds."""
    items = [b for b in student.get('electiveBatchList') or [] if round_hint(b)
             and str(b.get('canSelect')) == '1']
    current = student.get('electiveBatch') or {}
    code = current.get('code') if isinstance(current, dict) else None
    if code:
        matches = [b for b in items if b['code'] == code]
    else:
        kind = {'grablessons.do':'02', 'curriculavariable.do':'01'}.get(path.split('/')[-1])
        matches = [b for b in items if kind and b.get('typeCode') == kind]
    return round_hint(matches[0]) if len(matches) == 1 else None


class ManagedEdge(EdgeLink):
    """Reuse the approved operations, identity validation and scanner transport.
    Each document gets a new binding. A request never follows a changed tab."""
    managed=True

    def __init__(self, manager):
        super().__init__(manager)
        self.engine=self.context=self.page=None
        self.lock=asyncio.Lock()
        self.phase='idle'
        self.gateway=''
        self.attempts=0
        self.has_started=False
        self.page_kind='none'
        self.round_path=data_dir(__file__) / 'last_round.json'
        self.legacy_hint=None
        self.stage2_active=None
        self.stage2_round=False
        self.round_step='none'
        self.preferred=None
        self.background=True
        self.switch_task=None
        self.launch_config=None
        self.returning=False
        self.stay_visible=False

    def _prepare_round(self):
        self.preferred=None
        self.round_checks=0
        self.stage2_round=bool(self.stage2_active and self.stage2_active())
        if self.stage2_round:
            # The old code belongs to preselection. Only discover a new round
            # from the live school picker, and save it after verification.
            self.round_step='pending'
            return
        try:
            if self.round_path.exists():
                self.preferred=round_hint(json.loads(self.round_path.read_text(encoding='utf8')))
            elif self.legacy_hint:
                self.preferred=self.legacy_hint()
        except (ValueError, OSError):
            pass
        self.round_step='pending' if self.preferred else 'manual'

    async def refresh_stage2_round(self):
        """Refresh a stale, already verified background document once. Caller holds the workbench lock."""
        async with self.lock:
            page=self.page
            if (not self.background or self.switch_task or not self.connected_tab or not self.manager.auth
                    or not self.context or not course(page) or not self.stage2_active or not self.stage2_active()
                    or len([p for p in self.context.pages if school(p)])!=1):
                return False
            self._prepare_round()
            if not self.stage2_round:
                return False
            self._cancel()
            self.ws=object()
            self._forget()
            self.gateway=self.manager.last_error=''
            self.phase=self.manager.restore='checking'
            self.page_kind='loading'
            self.attempts=0
            self.inspector=asyncio.create_task(self._navigate(page))
            return True

    def _remember_round(self):
        actual=verified_round(self.manager.student_data, urlsplit(self.page.url).path)
        if self.round_step == 'entering':
            self.round_step='restored' if actual and actual==self.preferred else 'entered'
        elif self.round_step not in ('restored','entered'):
            self.round_step='entered'
        if not actual:
            return
        self.preferred=actual
        temp=None
        try:
            data=json.dumps(actual,ensure_ascii=False)
            if self.round_path.exists() and self.round_path.read_text(encoding='utf8')==data:
                return
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=self.round_path.parent,
                                             delete=False) as f:
                temp=Path(f.name)
                f.write(data)
            temp.replace(self.round_path)
        except (OSError, ValueError):
            if temp:
                with contextlib.suppress(OSError):
                    temp.unlink(missing_ok=True)

    async def _resume_round(self, page, binding):
        if (self.round_step not in ('pending','selected','confirmed') or not (self.preferred or self.stage2_round)
                or not course(page) or urlsplit(page.url).path != '/'):
            return
        if self.stage2_round and not (self.stage2_active and self.stage2_active()):
            self.round_step='manual'
            return
        if self.context and len([p for p in self.context.pages if school(p)]) != 1:
            self.round_step='manual'
            return
        self.round_checks+=1
        if self.round_checks > 15:
            self.round_step='manual'
            return
        try:
            args=dict(self.preferred or {},step=self.round_step)
            if self.stage2_round:
                args['stage2']=True
            result=await asyncio.wait_for(page.evaluate(ROUND,args),4)
        except Exception:
            # A navigation may destroy the document during a click. Do not replay it.
            result='manual'
        if self.page is page and binding is self.ws and self.stage2_round and isinstance(result,dict):
            self.preferred=round_hint(result)
            result=result.get('step') if self.preferred else 'manual'
        if self.page is page and (binding is self.ws or result=='entering'):
            self.round_step=result if result in ('pending','selected','confirmed','entering') else 'manual'

    def _cancel(self):
        task,self.inspector=self.inspector,None
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
        self.retry_at=0

    def _forget(self):
        self.manager.auth=self.manager.student_data=None
        self.manager.last_verified_at=''
        self.manager.checked=0

    def _closed(self, page):
        if self.page is not page:
            return
        self._cancel()
        self._forget()
        self.page=self.ws=None
        self.connected_tab=self.manager.opened=False
        self.manager.restore='none'
        self.manager.last_error=''
        self.phase='closed'
        self.page_kind='closed'
        self.gateway=''

    def _attach(self,page):
        self._prepare_round()
        self.page=page
        self.connected_tab=self.manager.opened=True
        self.ws=object()
        self._forget()
        self.manager.last_error=''
        self.manager.restore=self.phase='checking'
        self.gateway=''
        self.page_kind='loading'
        page.once('close',lambda *_:self._closed(page))
        page.on('framenavigated',lambda frame:self._navigated(page,frame))

    def _navigated(self,page,frame):
        if self.page is not page or frame!=page.main_frame:
            return
        self.ws=object()
        self._forget()
        self.manager.last_error=''
        self.gateway=''
        self.retry_at=0
        self.phase=self.manager.restore='checking'
        self.page_kind='loading'
        self._monitor()

    def _monitor(self):
        if self.inspector is None or self.inspector.done():
            self.inspector=asyncio.create_task(self._watch(self.page))

    def _context_closed(self,ctx):
        if self.context is ctx:
            self.context=None
            if self.page:
                self._closed(self.page)

    async def _create(self,path,exe,pac):
        from playwright.async_api import async_playwright
        if self.engine is None:
            with browser_environment():
                self.engine=await async_playwright().start()
        ctx=await self.engine.chromium.launch_persistent_context(
            user_data_dir=str(path),executable_path=exe,headless=self.background,
            no_viewport=not self.background,chromium_sandbox=True,timeout=25000,
            args=['--proxy-pac-url='+pac,'--disable-background-mode','--no-default-browser-check',
                  '--disable-session-crashed-bubble','--restore-last-session',
                  *(['--window-size=1440,960'] if self.background else ['--start-maximized'])])
        self.context=ctx
        ctx.once('close',lambda *_:self._context_closed(ctx))
        # Restore the browser's own session, but bind only a fresh official entrance.
        old=list(ctx.pages)
        page=await ctx.new_page()
        for item in old:
            if not item.is_closed():
                with contextlib.suppress(Exception):
                    await item.close()
        return page

    async def _close_context(self, page=None):
        # Detach first. Close events from this process cannot invalidate its replacement.
        page,self.page=page or self.page,None
        ctx,self.context=self.context,None
        if ctx:
            if page and not page.is_closed():
                with contextlib.suppress(Exception):
                    await page.goto('about:blank',wait_until='commit',timeout=2000)
            await asyncio.wait_for(ctx.close(),10)

    def _switch(self, background, *, manual_round=False):
        """Never copy session data. Release the profile before changing Edge modes."""
        if self.switch_task or not self.launch_config:
            return
        self._cancel()
        self._forget()
        self.ws=None
        self.connected_tab=self.manager.opened=False
        self.manager.last_error=''
        self.phase=self.manager.restore='checking'
        self.page_kind='loading'
        self.switch_task=asyncio.create_task(self._replace(background, manual_round))

    async def _replace(self, background, manual_round):
        async with self.lock:
            if self.switch_task is not asyncio.current_task():
                return
            try:
                await self._close_context()
                self.background=background
                # If a login did not survive the return to background, keep the
                # next authenticated window alive instead of looping on sign-in.
                self.stay_visible=not background and self.returning
                self.returning=background
                page=await self._create(*self.launch_config)
                self._attach(page)
                if manual_round:
                    self.round_step='manual'
                self.attempts=0
                self.inspector=asyncio.create_task(self._navigate(page))
            except Exception:
                self.phase='idle'
                self.manager.restore='unavailable'
                self.manager.last_error='切换独立 Edge 失败，请重新检测登录。'
            finally:
                self.switch_task=None

    async def open(self,exe,*,manual=False,reopen=False,show=False):
        async with self.lock:
            mgr=self.manager
            self.loop=asyncio.get_running_loop()
            if self.switch_task:
                return True
            if show and self.context and self.background:
                self._switch(False,manual_round=True)
                return True
            if mgr.auth and self.connected_tab:
                if manual and not self.background and self.page and not self.page.is_closed():
                    with contextlib.suppress(Exception):
                        await self.page.bring_to_front()
                return True
            try:
                path=folder()
                if not exe:
                    raise ValueError('未找到 Microsoft Edge，请确认已安装。')
                if self.context is None:
                    self.has_started=True
                    pac=await asyncio.to_thread(campus_direct.ensure_started)
                    path.mkdir(parents=True,exist_ok=True)
                    self.launch_config=(path,exe,pac)
                    self.background=not show
                    self.returning=self.stay_visible=False
                    page=await self._create(path,exe,pac)
                    self._attach(page)
                    if show:
                        self.round_step='manual'
                elif self.page is None or self.page.is_closed():
                    self._attach(await self.context.new_page())
                else:
                    if manual and not self.background:
                        await self.page.bring_to_front()
                    if not reopen or (school(self.page) and not self.gateway and self.page_kind!='network'):
                        self._cancel()
                        self.phase=mgr.restore='checking'
                        self._monitor()
                        return True
                page=self.page
                self.attempts=0
                self._cancel()
                self.inspector=asyncio.create_task(self._navigate(page))
                return True
            except Exception as e:
                self._forget()
                mgr.opened=self.connected_tab=False
                mgr.restore='unavailable'
                self.phase='idle'
                mgr.last_error=('无法启动学校直连，请检查以太网或 Wi-Fi。' if not campus_direct.status()['direct_ready']
                                else '独立 Edge 启动失败。请退出旧版助手的专用窗口后重新检测。')
                if type(e) is ValueError and str(e).startswith(('独立 Edge 目录','未找到 Microsoft')):
                    mgr.last_error=str(e)
                return False

    async def _navigate(self,page):
        try:
            await page.goto(HOME,wait_until='commit',timeout=20000)
        except Exception:
            if self.page is page and not page.is_closed():
                self._failure('network')
            return
        await self._watch(page)

    def _failure(self,reason):
        self.phase='idle'
        self.page_kind=reason
        self.manager.accept_check(None,None,reason)

    async def _watch(self,page):
        failures=0
        prompt=None
        while self.page is page and page and not page.is_closed() and not self.switch_task:
            binding=self.ws
            try:
                if not school(page):
                    raise ValueError()
                result=await asyncio.wait_for(page.evaluate(CHECK,''),4)
                if binding is not self.ws:
                    continue
                kind=result[0]
                if self.background and kind in ('course','ready','idle') and (
                        kind=='ready' or kind=='idle' or urlsplit(page.url).path=='/'):
                    # Do not surface a transient single sign-on redirect, a gateway
                    # error or the round picker. Only observe a stable login surface.
                    if await asyncio.wait_for(page.evaluate(LOGIN_PROMPT,None),4):
                        if binding is not self.ws:
                            continue
                        if prompt is binding:
                            self._switch(False)
                            return
                        prompt=binding
                        await asyncio.sleep(1.5)
                        continue
                    prompt=None
                failures=0
                if kind=='502':
                    if len([t for t in self.context.pages if school(t)])!=1:
                        self._failure('ambiguous')
                        return
                    self.gateway='502'
                    self.phase='waiting'
                    self.page_kind='gateway'
                    wait=min(60,5*2**min(4,self.attempts))
                    self.retry_at=time.monotonic()+wait
                    while time.monotonic()<self.retry_at and self.ws is binding:
                        await asyncio.sleep(.25)
                    if self.ws is binding and len([t for t in self.context.pages if school(t)])==1:
                        outcome=await page.evaluate(CHECK,result[1])
                        if outcome[0]=='sent':
                            self.attempts+=1
                            self.phase='checking'
                            await asyncio.sleep(1)
                    continue
                self.gateway=''
                self.retry_at=0
                if kind in ('503','504'):
                    self.gateway=kind
                    self._failure(kind)
                    return
                if kind=='course' and self.stage2_round and course(page) and urlsplit(page.url).path=='/':
                    # The old session can still contain studentInfo on the landing page.
                    # Wait for the selected document before accepting a new school binding.
                    await self._resume_round(page,binding)
                    if self.round_step=='manual':
                        self.phase='ready'
                        self.manager.restore='login'
                        self.manager.last_error='请在学校窗口手动选择第二阶段退补改轮次。'
                elif kind=='course':
                    self.page_kind='course'
                    if self.manager.auth:
                        self.phase='idle'
                        return
                    valid=await self.verify()
                    if binding is self.ws and valid is not None:
                        return
                    if binding is self.ws and valid is None:
                        await self._resume_round(page, binding)
                elif kind=='ready' or (kind=='idle' and not course(page)):
                    self.page_kind='login'
                    self.phase='ready'
                    self.manager.restore='login'
                    self.manager.last_error=''
                elif kind=='idle':
                    self._failure('unconfirmed')
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                failures+=1
                if failures>=4:
                    if self.page is page:
                        self._failure('network')
                    return
            await asyncio.sleep(1.5)

    async def request(self,ws,account,op,payload,timeout):
        page=self.page
        if (ws is None or ws is not self.ws or not self.connected_tab
                or (op not in ALLOWED and op not in ('canchoose','unsuccessful.do'))
                or page is None or page.is_closed()):
            raise ValueError('独立 Edge 已断开，请重新核验。')
        if not course(page):
            return {'error':'pending'}
        auth=self.manager.auth
        if (account and (not auth or account!=auth.student_code)) or (not account and op!='student'):
            raise ValueError('学校账号已变更，请重新核验。')
        if op in ('canchoose','unsuccessful.do'):
            batches=jnu_auth.get_selectable_batches(self.manager.student_data)
            matches=[b for b in batches if b.get('code')==payload.get('electiveBatchCode')]
            if len(matches)!=1:
                raise ValueError('选课轮次已变更，请刷新目录。')
            if op=='unsuccessful.do' and (str(matches[0].get('typeCode'))!='02'
                    or payload.get('studentCode')!=account or payload.get('isRead') not in ('0','1')):
                raise ValueError('落选查询与当前账号或轮次不符。')
        args=dict(op=op,account=account,body=payload,campus=str(auth.campus) if auth else '')
        try:
            result=await asyncio.wait_for(page.evaluate(SCRIPT,args),timeout)
        except Exception:
            raise ValueError('学校页面未响应，未自动重发。') from None
        if ws is not self.ws or not course(page) or not isinstance(result,dict):
            raise ValueError('学校页面已切换，请核对结果。')
        if op!='student' and result.get('error') in ('changed','login','pending'):
            self.ws=object()
            self._failure('login')
            if self.background and result.get('error')=='login':
                self._switch(False)
        return result

    async def verify(self,manual=False):
        if self.switch_task:
            return None
        binding=self.ws
        prior=self.manager.auth
        ok=await super().verify(manual)
        if binding is self.ws:
            if prior is not None and not ok and self.connected_tab:
                # Even a later sign-in by the same student cannot revive an old binding.
                self.ws=object()
                if self.background and self.manager.restore=='login':
                    self._switch(False)
                    return False
            self.phase='ready' if ok is None else 'idle'
            if ok is None and manual:
                self.manager.last_error='请在独立 Edge 完成登录，选择批次并进入选课页后再验证。'
            if ok:
                self.page_kind='verified'
                self.gateway=''
                if prior is None:
                    self._remember_round()
                    if not self.background and not self.stay_visible:
                        self._switch(True)
                        return None
                    self.returning=False
        return ok

    def revalidate(self):
        ws=self.ws
        if not ws or not self.manager.auth or self.loop is None or not self.loop.is_running():
            return None
        future=asyncio.run_coroutine_threadsafe(self.verify(),self.loop)
        try:
            if future.result(12) and self.ws is ws:
                return self.manager.student_data
        except Exception:
            future.cancel()
        return None

    def stop_retry(self):
        self._cancel()
        self.gateway=''
        self.phase='stopped'
        self.manager.restore='none'

    def status(self):
        return dict(managed_edge=True,everyday_edge=False,extension_id='',retry=self.phase,
                    background_edge=self.background,edge_switching=bool(self.switch_task),
                    attempts=self.attempts,gateway=self.gateway,page_kind=self.page_kind,round_step=self.round_step,
                    seconds=max(0,math.ceil(self.retry_at-time.monotonic())))

    async def close(self,_=None):
        async with self.lock:
            if self.switch_task:
                self.switch_task.cancel()
                self.switch_task=None
            self._cancel()
            page=self.page
            if page:
                self._closed(page)
            with contextlib.suppress(Exception):
                await self._close_context(page)
            self.launch_config=None
            engine,self.engine=self.engine,None
            if engine:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(engine.stop(),6)
