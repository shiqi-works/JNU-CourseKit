"""Watch one dedicated login tab and retry only pre-login 502 pages."""
import asyncio
import json
import math
import re
import time
from urllib.parse import urlsplit

import aiohttp

_SCHOOL_HOSTS = frozenset(("jwxk.jnu.edu.cn", "auth4.jnu.edu.cn", "icas.jnu.edu.cn"))
_GATEWAY = re.compile(r"^(?:http(?: error)?\s*)?(502|503|504)(?:\s|$)", re.I)


def is_school_page(tab):
    if not isinstance(tab, dict) or tab.get("type") != "page":
        return False
    try:
        url = urlsplit(str(tab.get("url") or ""))
        return (url.scheme == "https" and url.hostname in _SCHOOL_HOSTS
                and url.port in (None, 443) and not url.username and not url.password)
    except ValueError:
        return False


def gateway_code(tabs):
    """An old failure must not obscure an active login tab. Return only a code."""
    errors = set()
    for tab in tabs:
        if not is_school_page(tab):
            continue
        match = _GATEWAY.match(str(tab.get("title") or "").strip())
        if not match:
            return ""
        errors.add(match[1])
    return next(iter(errors)) if len(errors) == 1 else ""


# One synchronous check in the page guards the actual navigation too. Only a
# classification and a document identifier leave the page, never field values.
_INSPECT = r"""(expected => {
    if (location.href === 'about:blank') return ['loading'];
    if (window.top !== window || location.protocol !== 'https:' || location.port ||
        location.username || location.password) return ['idle'];
    const host = location.hostname, path = location.pathname;
    if (!['jwxk.jnu.edu.cn','auth4.jnu.edu.cn','icas.jnu.edu.cn'].includes(host)) return ['idle'];
    if (document.querySelector('input[type=password]')?.getClientRects().length) return ['ready'];
    if (document.readyState === 'loading' || !document.body) return ['loading'];
    const title = document.title.trim();
    const error = /^(?:http(?: error)?\s*)?(502|503|504)(?:\s|$)/i.exec(title)?.[1];
    const status = performance.getEntriesByType('navigation')[0]?.responseStatus;
    if (status === 503 || status === 504) return [String(status)];
    if (host === 'jwxk.jnu.edu.cn' && !error && (!status || status === 200)) return ['course'];
    if (status && status !== 502) return ['idle'];
    if (error === '503' || error === '504') return [error];
    const heading = document.querySelector('h1')?.textContent.trim() || '';
    const badGateway = /^502\s+Bad Gateway$/i.test(heading);
    if (status === 502 ? (!badGateway && error !== '502') : (!badGateway || error !== '502'))
        return ['idle'];
    const keys = [...new URLSearchParams(location.search).keys()];
    const entry = (host === 'jwxk.jnu.edu.cn' && path === '/' && !keys.length) ||
        (host === 'auth4.jnu.edu.cn' && path === '/cas_auth/public/casLogin' &&
            keys.every(k => k === 'verifyID')) ||
        (host === 'icas.jnu.edu.cn' && ['/cas/login','/login'].includes(path) &&
            keys.every(k => k === 'service'));
    // Never refresh a form, a challenge, a post-login callback or another app.
    if (!entry || location.hash ||
        document.querySelector('input,form,textarea,select,iframe,button,canvas,[contenteditable],[role=button]'))
        return ['idle'];
    const documentId = String(performance.timeOrigin);
    if (expected === documentId) {
        location.replace('https://jwxk.jnu.edu.cn/');
        return ['sent'];
    }
    return ['502', documentId];
})"""


class LoginRetry:
    """Follow only the first page of one fresh, dedicated login window."""

    def __init__(self, port, delays=(5, 10, 20, 40, 60)):
        self.port = port
        self.delays = delays
        self.state = "checking"
        self.gateway = ""
        self.attempts = 0
        self.due = 0
        self._target = None
        self._waiting_for = None
        self._last_sent = None

    def snapshot(self):
        left = math.ceil(self.due - time.monotonic()) if self.state == "waiting" else 0
        return dict(retry=self.state, gateway=self.gateway, attempts=self.attempts,
                    seconds=max(0, left))

    async def _inspect(self, session, expected):
        base = f"127.0.0.1:{self.port}"
        async with session.get(f"http://{base}/json/list", allow_redirects=False) as response:
            if response.status != 200:
                return "closed", None
            pages = [t for t in await response.json(content_type=None)
                     if isinstance(t, dict) and t.get("type") == "page"]
        # Edge can announce an extra internal page while its first window opens.
        # Never follow a replacement tab or choose between multiple school tabs.
        school = [p for p in pages if is_school_page(p)]
        if self._target and not any(p.get("id") == self._target for p in pages):
            return "closed", None
        if not school:
            if not self._target and all(urlsplit(str(p.get("url") or "")).scheme in
                                        ("", "about", "chrome", "edge", "chrome-extension") for p in pages):
                return "loading", None
            return "idle", None
        if len(school) != 1:
            return "ambiguous", None
        page = school[0]
        target = page.get("id") or ""
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", target):
            return "idle", None
        if self._target and self._target != target:
            return "closed", None
        self._target = target
        async with session.ws_connect(f"ws://{base}/devtools/page/{target}") as ws:
            await ws.send_json({"id": 1, "method": "Runtime.evaluate",
                                "params": {"expression": _INSPECT + "(" + json.dumps(expected) + ")",
                                           "returnByValue": True}})
            while True:
                msg = await ws.receive_json()
                if msg.get("id") == 1:
                    result = msg.get("result", {}).get("result", {}).get("value") or []
                    if not result:
                        return "loading", None   # document changed during inspection
                    if result[0] == "502" and len(result) == 2 and re.fullmatch(r"\d+(\.\d+)?", str(result[1])):
                        return "502", str(result[1])
                    if result[0] in ("503", "504", "ready", "idle", "sent", "loading", "course"):
                        return result[0], None
                    return "idle", None

    def _update(self, event, document, expected, now):
        if expected and event == "sent":
            # The old page can linger while the next navigation is pending.
            # Don't send two requests from that document.
            self._last_sent = expected
            self.attempts += 1
        if event == "502" and document != self._last_sent:
            if self._waiting_for != document:
                self._waiting_for = document
                self.due = now + self.delays[min(self.attempts, len(self.delays) - 1)]
            self.state, self.gateway = "waiting", "502"
            return
        self._waiting_for = None
        self.gateway = event if event in ("503", "504") else ""
        if event in ("sent", "loading", "502"):
            self.state = "checking"
        else:
            self.state = event if event in ("ready", "closed", "course", "ambiguous") else "idle"

    async def run(self):
        # Local observations only. A delayed navigation is the sole school request.
        last_progress = time.monotonic()
        try:
            async with aiohttp.ClientSession(trust_env=False) as session:
                while self.state in ("checking", "waiting"):
                    now = time.monotonic()
                    expected = self._waiting_for if now >= self.due else None
                    try:
                        async with asyncio.timeout(3):
                            event, document = await self._inspect(session, expected)
                    except (aiohttp.ClientConnectorError, ConnectionRefusedError):
                        event, document = "closed", None
                    except (aiohttp.ClientError, TimeoutError, ConnectionError, TypeError):
                        event, document = "loading", None
                    now = time.monotonic()
                    self._update(event, document, expected, now)
                    if self.state == "waiting" or event == "sent":
                        last_progress = now
                    if self.state not in ("checking", "waiting"):
                        return
                    if now - last_progress > 90:
                        # No identifiable gateway/server page. Don't refresh a hung navigation.
                        self.state = "idle"
                        return
                    delay = min(1.0, max(.05, self.due - now)) if self.state == "waiting" else .8
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            self.state = "stopped"
            raise
        except Exception:
            # Do not log URLs or browser protocol payloads.
            self.state, self.gateway = "idle", ""
