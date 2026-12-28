"""Status only. No authentication material, browser control or application access."""
import asyncio
import contextlib
import os
from pathlib import Path
import subprocess
import time

from runtime_paths import browser_environment

HOME = "https://jwxk.jnu.edu.cn/"
PROBE = Path(__file__).resolve().parent / "native" / "EdgePage.exe"
STATES = frozenset(("login", "network", "course", "signed_in", "unknown"))
MAX_AGE = 60
TIME_LIMIT = 360

class PageWatch:
    def __init__(self):
        self.task = None
        self.state = 'idle'
        self.updated = 0
        self.error = ''

    def snapshot(self):
        state = self.state
        if state in STATES and time.monotonic()-self.updated > MAX_AGE:
            state = 'waiting' if self.task and not self.task.done() else 'expired'
        return dict(page_state=state, page_error=self.error,
                    page_watching=bool(self.task and not self.task.done()))

    async def stop(self, _=None):
        task,self.task=self.task,None
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self.state='idle'
        self.error=''

    async def start(self):
        await self.stop()
        if not PROBE.is_file() or os.name!='nt':
            self.error='未找到页面检测组件，请使用完整的 Windows 免安装版。'
            self.state='expired'
            return
        self.state='waiting'
        self.task=asyncio.create_task(self._read())

    def record(self, label):
        # On return to the workbench the official document is no longer in front.
        # Retain only the recent result, never treat it as account verification.
        if label == 'unknown' and self.state in ('signed_in','login','network','course') and time.monotonic()-self.updated<15:
            return
        if label in STATES:
            self.state=label
            self.updated=time.monotonic()

    async def _read(self):
        proc=None
        try:
            with browser_environment():
                proc=await asyncio.create_subprocess_exec(
                    str(PROBE), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, limit=256)
            async with asyncio.timeout(TIME_LIMIT):
                while True:
                    raw=await asyncio.wait_for(proc.stdout.readline(),timeout=20)
                    if not raw:
                        break
                    self.record(raw.decode('ascii','ignore').strip())
        except asyncio.TimeoutError:
            pass
        except (OSError, RuntimeError, ValueError):
            self.error='未能启动 Edge 页面检测，请重新检测。'
        finally:
            self.state='expired'
            if proc:
                if proc.stdin:
                    proc.stdin.close()
                with contextlib.suppress(asyncio.TimeoutError, OSError):
                    await asyncio.wait_for(proc.wait(), .75)
                if proc.returncode is None:
                    with contextlib.suppress(OSError):
                        proc.kill()
                        await proc.wait()
