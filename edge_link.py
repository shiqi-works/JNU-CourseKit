"""A single, user-opened Edge course tab. Only structured school responses cross loopback."""
import asyncio
import contextlib
import email.utils
import os
from pathlib import Path
import re
import secrets
import sys
import time
from urllib.parse import urlsplit

from aiohttp import web, WSMsgType

import campus_direct
import jnu_auth
from runtime_paths import data_dir

EXTENSION_ID = 'gfgcajbcldinnkjmijalkiepngfdfcbe'
ORIGIN = 'chrome-extension://' + EXTENSION_ID
EXT_FILES = ('manifest.json', 'worker.js', 'route.js', 'school.js', 'popup.html', 'popup.js')
ALLOWED = frozenset({'student', 'capacity', 'volunteerResult.do', 'courseResult.do', 'programCourse.do',
                     'publicCourseResult.do', 'publicCourse.do', 'recommendedCourse.do', 'volunteer.do', 'studentstatus.do'})


def extension_dir():
    src = Path(__file__).resolve().parent / 'edge_extension'
    if not getattr(sys, 'frozen', False):
        return src
    path = data_dir(__file__) / 'EdgeExtension-1.3.0'
    if jnu_auth._linked(path):
        raise ValueError('扩展目录不安全，请重新安装。')
    path.mkdir(exist_ok=True, parents=True)
    for name in EXT_FILES:
        dst = path / name
        if jnu_auth._linked(dst):
            raise ValueError('请核对扩展文件夹。')
        content = (src / name).read_bytes()
        if dst.exists() and dst.read_bytes() == content:
            continue
        temp = path / (name + '.' + secrets.token_hex(8) + '.tmp')
        with temp.open('xb') as f:
            f.write(content)
        temp.replace(dst)
    return path


def check_network():
    # The extension cannot faithfully inherit custom WinINET or PAC rules.
    if sys.platform == 'win32':
        import winreg
        def value(key, name):
            try:
                return winreg.QueryValueEx(key, name)[0]
            except FileNotFoundError:
                return None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as key:
                if value(key,'ProxyEnable') or value(key,'AutoConfigURL'):
                    raise ValueError('系统已有代理配置，为保留原规则，未启用 Edge 直连。')
                with winreg.OpenKey(key,'Connections') as connections:
                    blob = value(connections,'DefaultConnectionSettings')
                    if blob and (len(blob)<12 or int.from_bytes(blob[8:12],'little') & 14):
                        raise ValueError('检测到系统代理或自动配置，未修改 Edge 网络设置。')
        except OSError:
            raise ValueError('无法确认系统代理状态，未更改网络设置。') from None
    return urlsplit(campus_direct.ensure_started()).port


class EdgeLink:
    def __init__(self, manager):
        self.manager = manager
        self.pending = {}
        self.ws = self.loop = self.ticket = self.inspector = None
        self.expires = self.retry_at = 0
        self.port = None
        self.checking = asyncio.Lock()
        self.connected_tab = False

    def invalidate(self):
        self.connected_tab = False
        self.retry_at = 0
        self.manager.opened = False
        self.manager.auth = self.manager.student_data = None
        self.manager.last_verified_at = ''
        self.manager.restore = 'none'
        if self.inspector and self.inspector is not asyncio.current_task():
            self.inspector.cancel()
        for future in tuple(self.pending.values()):
            if not future.done():
                future.set_result({'error':'closed'})

    async def close(self, _=None):
        self.ticket = None
        ws, self.ws = self.ws, None
        self.invalidate()
        if ws and not ws.closed:
            await ws.close()

    async def prepare(self):
        port = await asyncio.to_thread(check_network)
        if self.ws:
            await self.close()
        self.ticket = secrets.token_hex(32)
        self.expires = time.monotonic() + 30
        self.port = port
        self.manager.last_error = ''
        return {'nonce':self.ticket}

    async def socket(self, request):
        if request.headers.get('Origin') != ORIGIN:
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(max_msg_size=8*1024*1024, heartbeat=22)
        await ws.prepare(request)
        try:
            first = await ws.receive_json(timeout=5)
            if (not self.ticket or self.ws or time.monotonic() > self.expires or not isinstance(first,dict)
                    or first.get('type')!='hello' or not isinstance(first.get('nonce'),str)
                    or not secrets.compare_digest(first['nonce'],self.ticket)):
                await ws.close(code=1008)
                return ws
            self.ticket = None
            self.loop = asyncio.get_running_loop()
            self.ws = ws
            await ws.send_json({'type':'route','port':self.port})
            async for msg in ws:
                if self.ws is not ws or msg.type!=WSMsgType.TEXT:
                    break
                packet = msg.json()
                if not isinstance(packet,dict):
                    break
                kind = packet.get('type')
                if kind=='ping':
                    await ws.send_json({'type':'pong'})
                elif kind=='opened' and not self.connected_tab:
                    self.connected_tab = self.manager.opened = True
                    self.manager.restore = 'login'
                    self.inspector = asyncio.create_task(self.inspect(ws))
                elif kind=='gateway':
                    self.retry_at = time.monotonic()+min(60,max(1,int(packet.get('seconds',5))))
                elif kind=='reply':
                    waiter = self.pending.get(packet.get('id'))
                    if waiter and not waiter.done() and isinstance(packet.get('result'),dict):
                        waiter.set_result(packet['result'])
        except (TypeError,ValueError,ConnectionError,asyncio.TimeoutError):
            pass
        finally:
            if self.ws is ws:
                self.ws = None
                self.invalidate()
            await ws.close()
        return ws

    async def request(self, ws, account, op, payload, timeout):
        if ws is None or self.ws is not ws or ws.closed or not self.connected_tab or op not in ALLOWED:
            raise ValueError('学校标签页已断开，请重新连接。')
        key = secrets.token_hex(16)
        waiter = self.pending[key] = self.loop.create_future()
        try:
            await ws.send_json(dict(type='request',id=key,account=account,op=op,body=payload))
            return await asyncio.wait_for(waiter, timeout)
        finally:
            self.pending.pop(key,None)

    def make_request(self, ws, account):
        def invoke(op, payload, timeout):
            future = asyncio.run_coroutine_threadsafe(self.request(ws,account,op,payload,timeout),self.loop)
            try:
                result = future.result(timeout+1)
            except Exception:
                future.cancel()
                raise ValueError('学校标签页未响应，请先核对登录状态。') from None
            if result.get('error') or not isinstance(result.get('data'),dict) or self.ws is not ws:
                raise ValueError('学校标签页未能确认请求，已停止。')
            return result['data']
        return invoke

    async def verify(self, manual=False):
        async with self.checking:
            mgr, ws = self.manager, self.ws
            if not ws or not self.connected_tab:
                mgr.accept_check(None,None,'closed')
                return False
            previous = mgr.auth.student_code if mgr.auth else ''
            start = time.time()
            try:
                result = await self.request(ws,previous,'student',{},10)
            except (TimeoutError,ValueError,ConnectionError):
                result = {'error':'network'}
            if self.ws is not ws:
                return False
            err = result.get('error')
            if err=='pending':
                mgr.restore = 'login'
                mgr.auth = mgr.student_data = None
                mgr.last_error = '请在 Edge 的学校标签页完成登录，再回到助手。' if manual else ''
                return None
            data = result.get('data')
            if err or not isinstance(data,dict):
                mgr.accept_check(None,None,'network' if err=='network' else 'login')
                return False
            account, campus = str(data.get('code') or ''), str(data.get('campus') or '')
            if (not re.fullmatch('[A-Za-z0-9]{1,64}',account) or not campus
                    or (previous and (account!=previous or campus!=mgr.auth.campus))):
                mgr.accept_check(None,None,'unconfirmed')
                return False
            auth = jnu_auth.AuthContext('', '', student_code=account, campus=campus,
                    student_name=str(data.get('name') or ''),source='edge',latency=round(1000*(time.time()-start)))
            auth.browser_request = self.make_request(ws,account)
            with contextlib.suppress(TypeError,ValueError,OverflowError):
                delta = email.utils.parsedate_to_datetime(result.get('date')).timestamp()+.5-(start+time.time())/2
                if abs(delta)>=2:
                    auth.offset = delta
            self.retry_at=0
            mgr.accept_check(auth,data,'')
            return True

    async def inspect(self, ws):
        while self.ws is ws and self.connected_tab and not self.manager.auth:
            if await self.verify() is not None:
                return
            await asyncio.sleep(2)

    def revalidate(self):
        ws = self.ws
        if not ws or not self.manager.auth:
            return None
        try:
            future = asyncio.run_coroutine_threadsafe(self.verify(), self.loop)
            if future.result(12) and self.ws is ws:
                return self.manager.student_data
        except Exception:
            return None
        return None
