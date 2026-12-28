"""JNU-CourseKit · 暨大选课助手。仅监听本机，验证本人身份后读取对应目录。"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import subprocess
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiohttp
from aiohttp import WSMsgType, web

import jnu_auth
import login_network
import scanner
from fusion import Ledger, execute, owner, reconcile
from verification import read_results, ResultError, class_id, matches
from plan_guard import validate_plan, lab_id
from runtime_paths import browser_environment, data_dir
from manual_schedule import register_manual

ROOT = Path(__file__).resolve().parent
DATA = data_dir(__file__)
CATALOG = DATA / "courses_catalog.json"
STATE = DATA / "workbench_state.json"
ASSETS = {
    "index.html", "styles.css", "app.js", "scheduler.js",
    "timetable.js", "exporter.js", "icons.js", "views.js", "welcome.js",
    "manual.js", "manual.css",
}
GUIDE_ASSETS = {
    "home.png", "dry.png", "result.png", "query.png",
    "first.png", "extra.png", "order.png", "fixed.png",
}
CAPACITY_URL = f"{jnu_auth.BASE_URL}/elective/teachingclass/capacity.do"

def browsers() -> List[str]:
    roots = [Path(os.environ.get(k, "")) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    paths = [Path(r"D:\Cent Browser\CentBrowser\Application\chrome.exe")]
    paths += [
        root / suffix
        for suffix in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe")
        for root in roots if root.is_absolute()
    ]
    return [str(p) for p in paths if p.is_file()]


@web.middleware
async def local_only(request: web.Request, handler):
    port = request.transport.get_extra_info("sockname")[1]
    host = f"127.0.0.1:{port}"
    origin = request.headers.get("Origin")
    if request.host != host or (origin and origin != f"http://{host}"):
        raise web.HTTPForbidden()
    if request.method != "GET" and (not origin or request.content_type != "application/json"):
        raise web.HTTPForbidden()
    try:
        response = await handler(request)
    except (ValueError, ResultError) as exc:
        raise web.HTTPBadRequest(text=str(exc)[:150]) from None
    if not response.prepared:
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; connect-src 'self' ws://{host}; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
    return response


async def asset(request: web.Request) -> web.Response:
    name = request.match_info.get("file", "index.html")
    if name not in ASSETS:
        raise web.HTTPNotFound()
    mime = {"js": "text/javascript", "css": "text/css", "html": "text/html"}[name.split(".")[-1]]
    return web.Response(body=(ROOT / "web" / name).read_bytes(), content_type=mime, charset="utf-8")


async def guide_asset(request: web.Request) -> web.Response:
    name = request.match_info["file"]
    if name not in GUIDE_ASSETS:
        raise web.HTTPNotFound()
    path = ROOT / "web" / "guide" / name
    if not path.is_file() or path.is_symlink():
        raise web.HTTPNotFound()
    return web.Response(body=path.read_bytes(), content_type="image/png")


def valid_state(state: Any) -> bool:
    if not isinstance(state, dict) or state.get("version") != 1:
        return False
    plans = state.get("plans")
    if not isinstance(plans, list) or not plans or type(state.get("active")) is not int or not 0 <= state["active"] < len(plans):
        return False
    for plan in plans:
        if not isinstance(plan, dict) or not isinstance(plan.get("name"), str) or not isinstance(plan.get("groups"), list):
            return False
        for group in plan["groups"]:
            if not isinstance(group, list) or not 1 <= len(group) <= 3 or not all(isinstance(i, str) for i in group):
                return False
    return True


async def rehearse(ws: web.WebSocketResponse, groups: List[List[str]], courses: Dict[str, Any], delay: float):
    """Dry-Run 离线彩排引擎（不向教务系统发送任何真实请求）。"""
    started = time.monotonic()
    for group in groups:
        begin = time.monotonic()
        for rank, cid in enumerate(group, 1):
            course = courses[cid]
            event = dict(type="step", group=group[0], cid=cid, rank=rank)
            await ws.send_json(dict(event, phase="模拟入队"))
            await asyncio.sleep(delay)
            try:
                used,cap = int(course.get("selected")),int(course.get("capacity"))
                if min(used,cap)<0:
                    raise ValueError()
            except (TypeError,ValueError):
                await ws.send_json(dict(event,phase="余量未知",detail="目录没有可靠人数，未推断有位"))
                break
            full = course.get("is_full") in (True,'1') or used >= cap
            phase = ("满员，切换备选" if rank < len(group) else "模拟未中") if full else "模拟确认"
            await ws.send_json(dict(event, phase=phase, ms=round((time.monotonic() - begin) * 1000)))
            if not full:
                break
    await ws.send_json(dict(type="done", ms=round((time.monotonic() - started) * 1000)))



def scope_of(cat):
    if cat.get('demo'):
        return 'demo'
    student=cat.get('student',{})
    batches=sorted(tuple(str(b.get(k) or '') for k in ('code','term','begin_time','end_time'))
                   for b in cat.get('batches',[]))
    return owner(json.dumps([student.get('code'),student.get('campus'),batches],sort_keys=True))[:20]


def load_catalog(path):
    if not path.is_file():
        return {}
    try:
        cat=json.loads(path.read_text('utf-8-sig'))
        if not isinstance(cat,dict) or not isinstance(cat.get('courses'),dict) or not isinstance(cat.get('batches'),list):
            raise ValueError()
        return cat
    except (OSError,ValueError):
        raise ValueError('课程目录无法读取，请保留文件并重新同步') from None


def catalog_id(cat):
    return owner(json.dumps(cat,ensure_ascii=False,sort_keys=True))[:24]


def empty_catalog(*, locked):
    return dict(demo=False, locked=locked, needs_scan=True, courses={}, batches=[],
                reference=[], scope_id='locked', catalog_id='', complete=False,
                updated='', campus='', browsers=[])


def belongs_to_session(cat, auth, student):
    """每次读写都核对当前账号与校区，不在磁盘缓存中保留授权状态。"""
    profile = cat.get('student')
    if (not auth or not isinstance(student, dict) or not isinstance(profile, dict)
            or cat.get('demo') or not cat.get('courses')
            or not all(isinstance(b, dict) for b in cat.get('batches', []))):
        return False
    code = str(getattr(auth, 'student_code', '') or '')
    campus = str(getattr(auth, 'campus', '') or '')
    return bool(code and campus and all(
        str(p.get('code') or '') == code and str(p.get('campus') or '') == campus
        for p in (student, profile)))


def read_catalog(path, snapshot=None):
    if snapshot is None:
        cat=load_catalog(path)
        revision=catalog_id(cat)
    else:
        cat,revision=snapshot
    if not cat or cat.get('demo'):
        return empty_catalog(locked=False)
    return dict(courses=cat['courses'],batches=cat['batches'],demo=False,locked=False,needs_scan=False,
        complete=cat.get('complete', False),
        catalog_id=revision,scope_id=scope_of(cat),updated=cat.get('updated_at',''),
        campus=cat.get('student',{}).get('campus_name',''),reference=cat.get('reference',[]),browsers=browsers())


def preserve_plan(file):
    if not file.is_file():
        return
    prior=file.read_bytes()
    for i in range(1,10001):
        suffix='_previous' if i==1 else f'_previous_v{i:02d}'
        dest=file.with_name(file.stem+suffix+'.json')
        if not dest.exists():
            with dest.open('xb') as copy:
                copy.write(prior)
            return
        if dest.read_bytes()==prior:
            return
    raise ValueError('备份过多，请整理旧方案')


def result_is_identified(cat, row, batch, kind):
    cid=class_id(row)
    course=cat['courses'].get(cid)
    return bool(course and not course.get('variants') and course.get('batch_code')==batch
                and course.get('batch_type')==kind
                and course.get('has_test') in (True,False,'1','0')
                and (course['has_test'] in (False,'0') or lab_id(course))
                and matches(row,batch,cid,lab_id(course)))


class AuthManager:
    """Restore only the workbench browser. The school must verify every new session."""
    def __init__(self):
        self.auth=None
        self.student_data=None
        self.cdp_port=None
        self.opened=False
        self.last_error=''
        self.last_verified_at=''
        self.checked=0
        self.launch_message=''
        self.restore='none'

    def launch(self):
        self.last_error=''
        self.auth=self.student_data=None
        self.last_verified_at=''
        self.cdp_port=jnu_auth.open_login_window()
        self.opened=bool(self.cdp_port)
        self.launch_message=''
        if not self.opened:
            self.launch_message='暂时无法连接学校窗口。请确认电脑上有 Edge 或 Chrome，稍后点「重新检测」。'
            self.restore='unavailable'
            self.last_error=self.launch_message
        return self.opened

    def gateway_code(self):
        if not self.opened or not self.cdp_port or (self.auth and self.student_data):
            return ''
        _,tabs=jnu_auth.list_cdp_tabs(self.cdp_port)
        return login_network.gateway_code(tabs)

    def status_dict(self):
        connected=bool(self.auth and self.student_data)
        a=self.auth if connected else None
        st=self.student_data or {}
        return dict(connected=connected,cdp_open=self.opened,source='cdp' if a else 'none',
            restore='none' if connected else self.restore,
            student_code=a.student_code if a else '',student_name=a.student_name if a else '',
            campus_name=st.get('campusName',''),campus=a.campus if a else '',
            college_name=st.get('collegeName',''),clock_synced=False,server_offset_ms=0,
            rtt_ms=getattr(a,'latency',None),last_verified_at=self.last_verified_at if connected else '',error=self.last_error)

    @staticmethod
    def check_window(port, target=None):
        # No writes to the manager here. Cancellation must discard a late network response.
        if not port or jnu_auth.existing_login_port()!=port:
            return None,None,'closed'
        if not target:
            state=jnu_auth.school_window_state(port)
            if state!='present':
                return None,None,{'closed':'closed','missing':'closed','multiple':'ambiguous'}.get(state,'unconfirmed')
        def same_window():
            _,tabs=jnu_auth.list_cdp_tabs(port)
            return [p.get('id') for p in tabs if login_network.is_school_page(p)]==[target]
        if target and not same_window():
            return None,None,'ambiguous'
        auth=jnu_auth.try_extract_from_cdp(port)
        if not auth:
            return None,None,'pending'
        student=jnu_auth.verify_and_fetch_student(auth)
        if not student:
            return None,None,getattr(auth,'check_failure','unconfirmed')
        if jnu_auth.existing_login_port()!=port:
            return None,None,'closed'
        if target and not same_window():
            return None,None,'ambiguous'
        return auth,student,''

    def accept_check(self, auth, student, reason):
        if student and auth:
            self.auth,self.student_data=auth,student
            self.last_verified_at=datetime.now().strftime('%H:%M:%S')
            self.checked=time.monotonic()
            self.last_error=''
            self.restore='none'
            return
        self.auth=self.student_data=None
        self.restore='unavailable'
        if reason=='login':
            self.restore='login'
            self.last_error='学校要求重新认证。请回到学校窗口完成登录。'
        elif reason=='closed':
            self.opened=False
            self.last_error='学校窗口已关闭。点「重新检测」可重新打开。'
        elif reason=='pending':
            self.last_error='未检测到选课页面。请在学校窗口进入本科选课系统后重新检测。'
        elif reason=='ambiguous':
            self.last_error='请只保留一个学校选课标签页，再重新检测。'
        elif reason in ('502','503','504'):
            self.last_error=f'学校核验接口返回 {reason}，暂时无法确认登录状态，请稍后重新检测。'
        elif reason=='network':
            self.last_error='连接学校超时或中断，请检查网络后重新检测。'
        else:
            self.last_error='暂时无法核实账号和校区，请检查学校窗口后重新检测。'

    def refresh(self):
        self.accept_check(*self.check_window(self.cdp_port if self.opened else None))
        return self.status_dict()

    def revalidate(self):
        auth=self.auth
        student=jnu_auth.verify_and_fetch_student(auth) if auth else None
        self.accept_check(auth,student,getattr(auth,'check_failure','unconfirmed'))
        return self.student_data

    def run_diagnostics(self,path):
        student=self.revalidate()
        cat=load_catalog(path)
        a=self.auth
        checks=[]
        def check(name,ok,detail):
            checks.append(dict(name=name,status='ok' if ok else 'warn',summary='正常' if ok else '请核对',detail=detail))
        check('本人登录',bool(student),'登录结果与当前账号一致' if student else '暂时无法核实')
        check('课程目录',bool(student and a and cat.get('student',{}).get('code')==a.student_code),'请使用本人的最新教务目录')
        check('当前批次',bool(student and jnu_auth.get_selectable_batches(student)),'以学校实际开放安排为准')
        check('系统时钟',bool(student and not getattr(a,'offset',None)),'如有明显偏差，请同步 Windows 时间')
        return dict(checked_at=datetime.now().strftime('%H:%M:%S'),all_ok=all(c['status']=='ok' for c in checks),
                    auth=self.status_dict(),checks=checks)


def create_app(state_path:Path=STATE, catalog_path:Path=CATALOG, *, manager=None):
    app=web.Application(middlewares=[local_only],client_max_size=2**20)
    mgr=manager or AuthManager()
    ledger=Ledger(state_path.parent/'enrollment.sqlite3')
    async def journal_context(_):
        with ledger.active():
            yield
    app.cleanup_ctx.append(journal_context)
    busy=asyncio.Lock()
    cached=None
    workbenches=set()
    monitor=None
    login_task=None

    async def stop_login_retry(_=None):
        task=login_task
        if task and not task.done():
            monitor.state='stopped'
            mgr.restore='none'
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app.on_shutdown.append(stop_login_retry)

    def snapshot():
        # The scanner atomically replaces the file. Parse and hash it when the
        # page opens, not on the first submission or every automatic plan save.
        nonlocal cached
        try:
            stat=catalog_path.stat()
            key=(stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)
        except FileNotFoundError:
            key=None
        if cached is None or cached[0]!=key:
            raw=load_catalog(catalog_path)
            cached=(key,(raw,catalog_id(raw)))
        return cached[1]

    def require_auth():
        if not mgr.auth or not mgr.student_data:
            raise web.HTTPUnauthorized(text='请先完成登录验证')
        return mgr.auth

    def current_snapshot():
        if not mgr.auth or not mgr.student_data:
            return None
        try:
            current = snapshot()
        except (OSError, ValueError):
            # 文件缺失或损坏时仍可从登录页重新同步，不返回旧缓存。
            return None
        if belongs_to_session(current[0], mgr.auth, mgr.student_data):
            return current
        return None

    def require_snapshot():
        require_auth()
        current = current_snapshot()
        if current is None:
            raise web.HTTPConflict(text='请先更新当前账号和校区的课程目录')
        return current

    def manual_scope(request):
        # A stale tab must never read or write another student's timetable.
        expected = request.headers.get('X-Plan-Scope', '')
        if expected == 'guest':
            return 'guest'
        cat, _ = require_snapshot()
        if not expected or expected != scope_of(cat):
            raise web.HTTPConflict(text='登录或目录已改变，请重新打开课表')
        return owner(cat['student']['code'])

    register_manual(app, state_path.parent/'manual_schedule.json', manual_scope)

    def available():
        if busy.locked():
            raise web.HTTPConflict(text='另一窗口或队列正在处理，请先结束该任务')

    async def catalog(_):
        current = current_snapshot()
        if current is None:
            return web.json_response(empty_catalog(locked=not (mgr.auth and mgr.student_data)))
        return web.json_response(read_catalog(catalog_path, current))

    async def state(request):
        if request.method == 'GET':
            current = current_snapshot()
            if current is None:
                return web.json_response(None)
        else:
            obj = await request.json()
            current = require_snapshot()
        raw, _ = current
        scope=scope_of(raw)
        file=state_path.with_name(state_path.stem+'_'+scope+'.json')
        if request.method=='GET':
            if not file.is_file():
                return web.json_response(None)
            content=file.read_bytes()
            try:
                saved=json.loads(content)
                if not valid_state(saved) or saved.get('scope_id') != scope:
                    raise ValueError()
                ids=set(saved.get('fixed',[])+saved.get('radar',[]))
                ids.update(i for p in saved['plans'] for group in p['groups'] for i in group)
                if ids-set(raw['courses'])-set(saved.get('extra',{})):
                    preserve_plan(file)
            except (ValueError,TypeError,AttributeError):
                preserve_plan(file)
                return web.json_response(None)
            return web.Response(body=content,content_type='application/json')
        if not valid_state(obj):
            raise web.HTTPBadRequest(text='方案不完整，旧文件已保留')
        if obj.get('scope_id')!=scope and (obj.get('scope_id') or raw.get('student')):
            raise web.HTTPConflict(text='当前页面属于旧目录，请重新打开工作台')
        tmp=file.with_suffix('.tmp')
        tmp.write_text(json.dumps(obj,ensure_ascii=False,allow_nan=False),encoding='utf-8')
        tmp.replace(file)
        return web.json_response({'saved':True})

    async def clock(_):
        return web.json_response(dict(now=time.time_ns()//1_000_000,server_offset_ms=0,
                                       rtt_ms=getattr(mgr.auth,'latency',None),clock_synced=False))

    async def inspect_login(watcher):
        # A fresh gateway or a redirect may finish while the course app initializes.
        # Only recheck local page readiness, never loop on failed student verification.
        try:
            for attempt in range(8):
                await watcher.run()
                if watcher.state!='course':
                    break
                watcher.state='checking'
                checked=await asyncio.to_thread(mgr.check_window,watcher.port,watcher._target)
                if checked[2]!='pending' or attempt==7:
                    mgr.accept_check(*checked)
                    watcher.state='idle'
                    return
                await asyncio.sleep(.7)
            if watcher.state=='ready':
                mgr.restore='login'
            elif watcher.state=='ambiguous':
                mgr.accept_check(None,None,'ambiguous')
                watcher.state='idle'
            elif watcher.state=='closed':
                mgr.opened=False
                mgr.restore='none'
            elif watcher.state=='idle' and not watcher.gateway:
                mgr.accept_check(None,None,'unconfirmed')
            else:
                mgr.restore='none'
        except asyncio.CancelledError:
            raise
        except Exception:
            watcher.state='idle'
            mgr.accept_check(None,None,'unconfirmed')

    async def start_login_check():
        nonlocal monitor,login_task
        await stop_login_retry()
        monitor=login_task=None
        if workbenches and mgr.opened and mgr.cdp_port:
            mgr.restore='checking'
            monitor=login_network.LoginRetry(mgr.cdp_port)
            login_task=asyncio.create_task(inspect_login(monitor))

    async def auth_status(request):
        if request.query.get('window')=='1':
            if mgr.auth and mgr.student_data:
                return web.json_response({'connected':True})
            if monitor and monitor.port==mgr.cdp_port:
                data=monitor.snapshot()
                # A completed monitor is a snapshot. Recheck locally on focus,
                # without reopening a window or sending any school request.
                if (not busy.locked() and data['retry'] in ('ready','idle')
                        and mgr.restore in ('login','unavailable')):
                    state=await asyncio.to_thread(jnu_auth.school_window_state,monitor.port)
                    if state in ('closed','missing'):
                        return web.json_response(dict(retry='closed',gateway=''))
                if mgr.restore in ('login','unavailable'):
                    data.update(restore=mgr.restore,error=mgr.last_error)
                return web.json_response(data)
            code='' if busy.locked() else await asyncio.to_thread(mgr.gateway_code)
            return web.json_response({'gateway':code})
        info=mgr.status_dict()
        if not workbenches and not busy.locked() and info['restore']!='checking':
            # Startup only. Merely reading this route never launches a browser.
            stale=info['connected'] and time.monotonic()-mgr.checked>90
            if (stale or not info['connected']) and jnu_auth.has_login_profile():
                if stale:
                    info=AuthManager().status_dict()
                info['restore']='available'
        return web.json_response(info)

    async def auth_stop_retry(_):
        await stop_login_retry()
        return web.json_response(monitor.snapshot() if monitor else
                                 dict(gateway='',retry='stopped',attempts=0,seconds=0))

    async def auth_restore(request):
        if not workbenches:
            raise web.HTTPConflict(text='请先打开工作台再检测登录状态')
        if login_task and not login_task.done():
            return web.json_response(mgr.status_dict())
        available()
        async with busy:
            data=await request.json()
            manual=isinstance(data,dict) and data.get('manual') is True
            if mgr.auth and mgr.student_data and time.monotonic()-mgr.checked<=90:
                return web.json_response(mgr.status_dict())
            if not manual and not jnu_auth.has_login_profile():
                mgr.restore='none'
                return web.json_response(mgr.status_dict())
            if await asyncio.to_thread(mgr.launch):
                await start_login_check()
            return web.json_response(mgr.status_dict())

    async def auth_launch(request):
        available()
        async with busy:
            data=await request.json()
            active=login_task and not login_task.done()
            stopped=monitor and monitor.state=='stopped' and mgr.opened
            if active or (stopped and not (isinstance(data,dict) and data.get('manual') is True)):
                return web.json_response(dict(ok=True,auth=mgr.status_dict(),message=''))
            ok=await asyncio.to_thread(mgr.launch)
            if ok and not mgr.launch_message:
                await start_login_check()
            return web.json_response(dict(ok=ok,auth=mgr.status_dict(),message=mgr.launch_message))

    async def auth_refresh(_):
        available()
        async with busy:
            await stop_login_retry()
            return web.json_response(await asyncio.to_thread(mgr.refresh))

    async def diagnostics(_):
        available()
        async with busy:
            return web.json_response(await asyncio.to_thread(mgr.run_diagnostics,catalog_path))

    async def cloud_scan(request):
        body=await request.json()
        available()
        async with busy:
            auth=require_auth()
            if not await asyncio.to_thread(mgr.revalidate):
                raise web.HTTPUnauthorized(text=mgr.last_error or '请重新检测登录状态')
            keyword=str(body.get('keyword') or '').strip()
            previous = current_snapshot()
            if previous:
                preserve_plan(state_path.with_name(state_path.stem+'_'+scope_of(previous[0])+'.json'))
            try:
                _,ordered=await asyncio.to_thread(scanner.scan_all,'cdp',mgr.cdp_port,
                    bool(body.get('include_qxkc')),keyword,False,
                    session_auth=auth,session_student=mgr.student_data)
                fresh=read_catalog(catalog_path,require_snapshot())
            except Exception:
                raise web.HTTPBadGateway(text='目录未能完整同步，请检查登录和批次。未执行选课。') from None
            return web.json_response(dict(ok=True,scanned_count=len(ordered),
                total_catalog=len(fresh['courses']),updated=fresh['updated'],keyword=keyword))

    async def cloud_selected(_):
        available()
        async with busy:
            auth=require_auth()
            cat,_=require_snapshot()
            batches=jnu_auth.get_selectable_batches(mgr.student_data)
            if not batches:
                raise web.HTTPBadRequest(text='当前没有可核对的批次，保留已有记录')
            items,official,wishes,unresolved=[],[],[],set()
            for b in batches:
                kind=str(b.get('typeCode',''))
                rows=await asyncio.to_thread(read_results,auth,str(b['code']),kind)
                for row in rows:
                    cid=class_id(row)
                    if not result_is_identified(cat,row,str(b['code']),kind):
                        unresolved.add(cid)
                        continue
                    dest=wishes if kind=='01' else official
                    if cid not in dest:
                        dest.append(cid)
                    items.append(dict(class_id=cid,course_name=row.get('courseName',''),
                        teacher=row.get('teacherName',''),batch_code=b['code'],batch_type=kind))
            return web.json_response(dict(ok=True,class_ids=[x for x in official if x not in unresolved],
                wish_ids=[x for x in wishes if x not in unresolved],unresolved_ids=sorted(unresolved),
                items=[x for x in items if x['class_id'] not in unresolved]))

    def pending_data():
        records=ledger.describe(owner(mgr.auth.student_code)) if mgr.auth and mgr.student_data else []
        return dict(items=records,verified=[],wishes=[])

    async def pending(_):
        return web.json_response(pending_data())

    async def recheck(_):
        available()
        async with busy:
            return web.json_response(await reconcile(require_auth(),ledger))

    async def release(request):
        body=await request.json()
        available()
        async with busy:
            auth=require_auth()
            if body.get('confirmed') is not True:
                raise web.HTTPBadRequest(text='须先由本人在教务系统确认结果')
            ledger.release(owner(auth.student_code),body.get('cid'))
            return web.json_response(pending_data())

    async def cloud_capacities(request):
        body=await request.json()
        available()
        auth=require_auth()
        cat,_=require_snapshot()
        ids=body.get('class_ids') or []
        if not isinstance(ids,list) or len(ids)>40 or any(not isinstance(i,str) or i not in cat['courses'] for i in ids):
            raise web.HTTPBadRequest(text='请选择教务目录中的教学班，最多 40 个')
        results={}
        async with aiohttp.ClientSession() as session:
            for cid in dict.fromkeys(ids):
                if busy.locked():
                    break
                row=cat['courses'][cid]
                params=dict(teachingClassId=cid,capacitySuffix='',timestamp=str(int(time.time()*1000)))
                try:
                    async with session.get(CAPACITY_URL,params=params,headers=auth.build_headers(row['batch_type']),
                            timeout=aiohttp.ClientTimeout(total=5),allow_redirects=False) as r:
                        if r.status!=200:
                            break
                        obj=json.loads(await r.text())
                        if 'code' in obj and str(obj['code'])!='1':
                            break
                        d=obj.get('data',obj)
                        sel=int(next(d[k] for k in ('numberOfSelected','selected','yxrs') if k in d))
                        cap=int(next(d[k] for k in ('classCapacity','capacity','krl') if k in d))
                        if min(sel,cap)>=0:
                            results[cid]=dict(selected=sel,capacity=cap,is_full=sel>=cap)
                except (TimeoutError,OSError,ValueError,KeyError,TypeError,StopIteration,aiohttp.ClientError):
                    break
        return web.json_response(dict(ok=True,live=bool(results),partial=len(results)!=len(set(ids)),capacities=results,
            checked_at=datetime.now().strftime('%H:%M:%S')))

    async def run(ws, payload):
        try:
            current = current_snapshot()
            if current is None:
                raise ValueError('请先完成登录验证并更新当前账号和校区的课程目录')
            cat,revision=current
            live=payload.get('type')=='snatch'
            if (live or 'catalog_id' in payload) and payload.get('catalog_id')!=revision:
                raise ValueError('目录已经变化，请刷新后重新确认')
            groups=payload.get('groups')
            if not live:
                if payload.get('dry_run') is not True:
                    raise ValueError('彩排禁止实操')
                validate_plan(cat,groups,payload.get('fixed',[]),payload.get('credit_limit'))
                delay=min(2,max(.05,float(payload.get('delay',350))/1000))
                await rehearse(ws,groups,cat['courses'],delay)
                return
            if payload.get('confirm_live') is not True or cat.get('demo'):
                raise ValueError('需本人确认，示例目录不可提交')
            if busy.locked():
                raise ValueError('工作台已有任务，不能重复提交')
            async with busy:
                if not mgr.auth or not mgr.student_data:
                    raise ValueError('请先本人登录验证')
                async def refresh():
                    # Stopping a queue cannot kill a running thread. Hold the shared
                    # session lock until the last verification has finished mutating it.
                    check=asyncio.create_task(asyncio.to_thread(mgr.revalidate))
                    try:
                        return await asyncio.shield(check)
                    except asyncio.CancelledError:
                        with contextlib.suppress(Exception):
                            await check
                        raise
                if time.monotonic()-mgr.checked>90 and not await refresh():
                    raise ValueError(mgr.last_error or '请重新检测登录状态')
                await execute(ws,mgr.auth,mgr.student_data,cat,payload,ledger,refresh=refresh)
        except (ValueError,ResultError) as e:
            await ws.send_json(dict(type='error',message=str(e)[:150]))
        except (ConnectionError,asyncio.CancelledError):
            raise
        except Exception:
            await ws.send_json(dict(type='error',message='任务已暂停。请核实待核验记录和当前目录。'))

    async def socket_handler(request):
        ws=web.WebSocketResponse(max_msg_size=256*1024,heartbeat=25)
        await ws.prepare(request)
        workbenches.add(ws)
        task=None
        async def stop():
            if task:
                if not task.done():
                    task.cancel()
                with contextlib.suppress(asyncio.CancelledError,ConnectionError,RuntimeError):
                    await task
        try:
            async for msg in ws:
                if msg.type!=WSMsgType.TEXT:
                    break
                try:
                    p=msg.json()
                    if not isinstance(p,dict) or p.get('type') not in ('snatch','stop','rehearse'):
                        raise ValueError()
                except ValueError:
                    await ws.send_json(dict(type='error',message='任务格式不正确'))
                    continue
                if p['type']=='stop':
                    await stop()
                    await ws.send_json(dict(type='stopped',message='已停止。已发出的请求不能撤回，请查看待核验记录。'))
                elif task and not task.done():
                    await ws.send_json(dict(type='log',text='当前任务尚未结束，忽略重复点击'))
                else:
                    task=asyncio.create_task(run(ws,p))
        finally:
            workbenches.discard(ws)
            if not workbenches:
                await stop_login_retry()
            await stop()
        return ws

    for name,fn in [('catalog',catalog),('state',state),('clock',clock),('auth/status',auth_status),
                    ('pending',pending),('cloud/selected',cloud_selected)]:
        app.router.add_get('/api/'+name,fn)
    app.router.add_put('/api/state',state)
    for name,fn in [('auth/launch-browser',auth_launch),('auth/refresh',auth_refresh),
                    ('auth/restore',auth_restore),('auth/stop-retry',auth_stop_retry),
                    ('diagnostics',diagnostics),('cloud/scan',cloud_scan),('cloud/selected',cloud_selected),
                    ('cloud/capacities',cloud_capacities),('reconcile',recheck),('release',release)]:
        app.router.add_post('/api/'+name,fn)
    app.router.add_get('/ws',socket_handler)
    app.router.add_get('/guide/{file}',guide_asset)
    app.router.add_get('/',asset)
    app.router.add_get('/{file}',asset)
    return app

def bind(port: int) -> socket.socket:
    for candidate in range(port, min(port + 100, 65536)):
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", candidate))
            return sock
        except OSError:
            sock.close()
    raise OSError("No free local port")


def launch(url: str):
    preferred = None
    for exe in sorted(browsers(), key=lambda x: x != preferred):
        try:
            with browser_environment():
                subprocess.Popen([
                    exe, "--app=" + url, "--window-size=1440,900", "--no-first-run",
                    "--no-default-browser-check", f"--user-data-dir={DATA / '.ui_app_profile'}",
                ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            continue
    with browser_environment():
        webbrowser.open(url)


async def serve(args):
    runner = web.AppRunner(create_app())
    await runner.setup()
    sock = bind(args.port)
    await web.SockSite(runner, sock).start()
    url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    if lock:=getattr(args,'lock',None):
        lock.seek(0)
        lock.truncate()
        lock.write((' '+str(sock.getsockname()[1])).encode('ascii'))
        lock.flush()
    print(url, flush=True)
    if not args.no_window:
        print("如果工作台没有自动打开，请在 Edge 或 Chrome 中访问上面的本机地址。", flush=True)
    try:
        if not args.no_window:
            launch(url)
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    from launcher import main
    main()
