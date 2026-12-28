"""CourseGY 会话适配，仅用于本人在工作台打开的独立选课窗口。"""
from __future__ import annotations

import asyncio
import email.utils
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
import campus_direct

from login_network import is_school_page
from runtime_paths import browser_environment, data_dir

BASE_URL = "https://jwxk.jnu.edu.cn/xsxkapp/sys/xsxkapp"
JWXK_HOME = "https://jwxk.jnu.edu.cn"
DEFAULT_CDP_PORT = 9222
CN_TZ = timezone(timedelta(hours=8))

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/150.0.0.0 Safari/537.36"
)

BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    r"D:\Cent Browser\CentBrowser\Application\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]


@dataclass
class AuthContext:
    cookie: str
    token: str
    student_code: str = ""
    campus: str = ""
    student_name: str = ""
    referer: str = ""
    source: str = "unknown"
    offset: Optional[float] = None
    latency: Optional[float] = None
    batch_hints: Dict[str, Dict[str, str]] = field(default_factory=dict)
    course_type_hints: Dict[str, str] = field(default_factory=dict)
    check_failure: str = ""

    def build_headers(self, batch_type: str = "02") -> Dict[str, str]:
        page = "curriculavariable.do" if batch_type == "01" else "grablessons.do"
        ref = self.referer or f"{BASE_URL}/*default/{page}?token={self.token}"
        return {
            "accept": "application/json, text/javascript, */*; q=0.01",
            "accept-language": "zh-CN,zh;q=0.9",
            "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
            "cookie": self.cookie,
            "dnt": "1",
            "language": "zh_cn",
            "origin": JWXK_HOME,
            "referer": ref,
            "token": self.token,
            "user-agent": DEFAULT_UA,
            "x-requested-with": "XMLHttpRequest",
        }


def find_browser_executable() -> Optional[str]:
    for path in BROWSER_CANDIDATES:
        if path and os.path.isfile(path):
            return path
    return None


_LOCAL_SESSION = requests.Session()
_LOCAL_SESSION.trust_env = False


def _profile_for(exe: str) -> Path:
    name = ".browser_profile_edge" if os.path.basename(exe).lower() == "msedge.exe" else ".browser_profile"
    return data_dir(__file__) / name


def login_profile() -> Optional[Path]:
    """Only the workbench's own profile, never a browser's normal user directory."""
    exe = find_browser_executable()
    return _profile_for(exe) if exe else None


def _linked(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def has_login_profile() -> bool:
    profile = login_profile()
    return bool(profile and not _linked(profile) and not _linked(profile / "Default")
                and (profile / "Default").is_dir())


def existing_login_port() -> Optional[int]:
    """Match the dedicated browser instance, not just a possibly recycled TCP port."""
    profile = login_profile()
    if not profile or _linked(profile) or _linked(profile / "Default"):
        return None
    marker = profile / "DevToolsActivePort"
    try:
        if _linked(marker) or not marker.is_file():
            return None
        with marker.open("rb") as file:
            lines = file.read(513)
        if len(lines) > 512:
            return None
        number, endpoint = lines.decode("ascii").splitlines()
        if not re.fullmatch(r"[1-9][0-9]{0,4}", number) or not 1024 <= int(number) <= 65535:
            return None
        if not re.fullmatch(r"/devtools/browser/[A-Za-z0-9_-]+", endpoint):
            return None
        address = f"127.0.0.1:{number}"
        response = _LOCAL_SESSION.get(f"http://{address}/json/version", timeout=0.4, allow_redirects=False)
        info = response.json() if response.status_code == 200 else None
        if isinstance(info, dict) and info.get("webSocketDebuggerUrl") == f"ws://{address}{endpoint}":
            return int(number)
    except (OSError, ValueError, requests.RequestException):
        # The browser can close or rewrite the marker while it is being checked.
        pass
    return None


def _cdp_host_urls(port: int) -> List[str]:
    return [f"http://127.0.0.1:{port}", f"http://[::1]:{port}"]


def cdp_base_url(port: int = DEFAULT_CDP_PORT) -> Optional[str]:
    """探测本地 CDP 端点（同时兼容 IPv4 127.0.0.1 与 IPv6 [::1]，避免 9222 被其他本地进程占用 IPv4 时误判）。"""
    for base in _cdp_host_urls(port):
        try:
            r = _LOCAL_SESSION.get(f"{base}/json/version", timeout=0.4, allow_redirects=False)
            if r.status_code == 200 and "webSocketDebuggerUrl" in r.text:
                return base
        except Exception:
            continue
    return None


def list_cdp_tabs(port: int = DEFAULT_CDP_PORT) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    base = cdp_base_url(port)
    if not base:
        return None, []
    try:
        response = _LOCAL_SESSION.get(f"{base}/json/list", timeout=1.5, allow_redirects=False)
        if response.status_code != 200:
            return None, []
        tabs = response.json()
        if not isinstance(tabs, list) or not all(isinstance(t, dict) and t.get("type") for t in tabs):
            return None, []
        return base, tabs
    except Exception:
        return None, []


def school_window_state(port: int) -> str:
    """Only inspect the dedicated instance. A live browser may have no school tab."""
    if not port or existing_login_port() != port:
        return "closed"
    base, tabs = list_cdp_tabs(port)
    if not base:
        return "unknown"
    school = [tab for tab in tabs if is_school_page(tab)]
    if len(school) > 1:
        return "multiple"
    if school:
        return "present"
    return "missing"


def _fix_ws_url(ws_url: str, base: str) -> str:
    """若 CDP 实际监听在 IPv6 [::1]，修正 Chromium 返回的 ws://127.0.0.1 地址以免连错进程。"""
    if "[::1]" in base and "ws://127.0.0.1:" in ws_url:
        return ws_url.replace("ws://127.0.0.1:", "ws://[::1]:", 1)
    if "[::1]" in base and "ws://localhost:" in ws_url:
        return ws_url.replace("ws://localhost:", "ws://[::1]:", 1)
    return ws_url


def is_cdp_available(port: int = DEFAULT_CDP_PORT) -> bool:
    return cdp_base_url(port) is not None


def direct_enabled() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def _route_stamp(profile: Path, pac: str) -> str:
    # Tie the launch options to this exact browser instance, even after EXE restart.
    with (profile / "DevToolsActivePort").open("rb") as marker:
        return hashlib.sha256(marker.read(512) + pac.encode("ascii")).hexdigest()


def _matches_route(profile: Path, pac: str) -> bool:
    stamp = profile / ".coursekit_direct"
    try:
        return (not _linked(stamp) and stamp.stat().st_size == 64
                and stamp.read_text("ascii") == _route_stamp(profile, pac))
    except (OSError, ValueError):
        return False


def _start_browser(exe: str, port: int, profile_dir: str, url: str, pac: str = "") -> Optional[int]:
    os.makedirs(profile_dir, exist_ok=True)
    args = [
        exe,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        *(["--disable-background-mode", "--proxy-pac-url=" + pac] if pac else []),
        url,
    ]
    with browser_environment():
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(20):
        time.sleep(0.3)
        if port == 0:
            active = existing_login_port()
            if active:
                if pac:
                    profile = Path(profile_dir)
                    stamp = profile / ".coursekit_direct"
                    try:
                        if not _linked(stamp):
                            stamp.write_text(_route_stamp(profile, pac), encoding="ascii")
                    except OSError:
                        pass  # A future launch must recheck rather than assume direct mode.
                return active
        elif is_cdp_available(port):
            return port
    return None


def open_login_window() -> Optional[int]:
    """Reuse an existing school page or open the official entry exactly once."""
    pac = campus_direct.ensure_started() if direct_enabled() else ""
    active = existing_login_port()
    if active:
        if pac and not _matches_route(login_profile(), pac):
            raise RuntimeError("旧学校窗口尚未开启直连。请关闭旧助手打开的学校窗口，再点「重新检测」。")
        state = school_window_state(active)
        if state == "missing":
            # A redirect or the first window may still be initializing.
            time.sleep(.35)
            state = school_window_state(active)
        if state in ("present", "multiple"):
            return active
        if state != "missing":
            return None
    exe = find_browser_executable()
    profile = login_profile()
    if (not exe or not profile or _linked(profile) or _linked(profile / "Default")
            or _linked(profile / "DevToolsActivePort")):
        return None
    try:
        return _start_browser(exe, 0, str(profile), JWXK_HOME, pac)
    except OSError:
        return None


def launch_debug_browser(
    port: int = DEFAULT_CDP_PORT,
    profile_dir: Optional[str] = None,
    url: str = JWXK_HOME,
) -> bool:
    """启动带 --remote-debugging-port 的独立浏览器窗口（不干扰你日常使用的浏览器）。"""
    if port == 0:
        # Never silently replace an explicit profile or URL with the login window.
        if profile_dir is not None or url != JWXK_HOME:
            return False
        return bool(open_login_window())
    if is_cdp_available(port):
        return False
    exe = find_browser_executable()
    if not exe:
        print("[!] 未自动找到 Chrome / Cent Browser / Edge")
        return False
    return bool(_start_browser(exe, port, profile_dir or str(_profile_for(exe)), url))


async def _cdp_extract_from_target(ws_url: str) -> Tuple[str, str, str, str, str]:
    """通过 CDP WebSocket 从目标页面提取 (cookie, token, student_code, campus, href)。"""
    import websockets

    async with websockets.connect(ws_url, max_size=16 * 1024 * 1024, open_timeout=5) as ws:
        msg_id = 0

        async def send_cmd(method: str, params: Optional[dict] = None) -> dict:
            nonlocal msg_id
            msg_id += 1
            req_id = msg_id
            await ws.send(json.dumps({"id": req_id, "method": method, "params": params or {}}))
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=5)
                resp = json.loads(raw)
                if resp.get("id") == req_id:
                    return resp.get("result", {})

        # 1. 获取完整 Cookie（包含 HttpOnly）
        c_res = await send_cmd("Network.getCookies", {"urls": [JWXK_HOME]})
        cookies = c_res.get("cookies", [])
        cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name"))

        # 2. 读取页面 sessionStorage & URL
        js_expr = """(() => {
            let token = '';
            let studentCode = '';
            let campus = '';
            try { token = sessionStorage.getItem('token') || ''; } catch(e) {}
            try {
                const si = JSON.parse(sessionStorage.getItem('studentInfo') || '{}');
                studentCode = si.code || '';
                campus = si.campus || '';
            } catch(e) {}
            if (!token) {
                const m = location.href.match(/[?&]token=([^&#]+)/);
                if (m) token = decodeURIComponent(m[1]);
            }
            return JSON.stringify({
                href: location.href,
                token,
                studentCode,
                campus
            });
        })()"""
        ev_res = await send_cmd(
            "Runtime.evaluate",
            {"expression": js_expr, "returnByValue": True},
        )
        val_str = ev_res.get("result", {}).get("value", "{}")
        info = json.loads(val_str) if val_str else {}
        return (
            cookie_str,
            info.get("token", ""),
            info.get("studentCode", ""),
            info.get("campus", ""),
            info.get("href", ""),
        )


def try_extract_from_cdp(port: int = DEFAULT_CDP_PORT) -> Optional[AuthContext]:
    """尝试立刻从本地 CDP 调试浏览器抓取 Cookie 和 Token；未登录则返回 None。"""
    base, tabs = list_cdp_tabs(port)
    if not base or not tabs:
        return None

    # 优先选已经在选课系统页面的 tab
    candidates = [
        t for t in tabs
        if t.get("type") == "page"
        and urllib.parse.urlsplit(t.get("url") or "")[:2] == ("https", "jwxk.jnu.edu.cn")
        and t.get("webSocketDebuggerUrl")
    ]
    # 排序：包含 token / grablessons / curriculavariable / index 的优先
    def tab_score(t: dict) -> int:
        u = t.get("url") or ""
        score = 0
        if "token=" in u:
            score += 10
        if "grablessons" in u or "curriculavariable" in u:
            score += 5
        if "xsxkapp" in u:
            score += 2
        return score

    candidates.sort(key=tab_score, reverse=True)

    for tab in candidates:
        try:
            ws_url = _fix_ws_url(tab["webSocketDebuggerUrl"], base)
            cookie, token, stu_code, campus, href = asyncio.run(
                _cdp_extract_from_target(ws_url)
            )
            if cookie and token and urllib.parse.urlsplit(href)[:2] == ("https", "jwxk.jnu.edu.cn"):
                return AuthContext(
                    cookie=cookie,
                    token=token,
                    student_code=stu_code,
                    campus=campus,
                    referer=href,
                    source="cdp",
                )
        except Exception:
            continue
    return None


def verify_and_fetch_student(
    auth: AuthContext,
    timeout: float = 8.0,
) -> Optional[Dict[str, Any]]:
    """验证 Cookie/Token 是否存活，并返回学生信息 + 全部选课批次列表。"""
    auth.check_failure = "unconfirmed"
    stu_code = auth.student_code
    if not stu_code or not str(stu_code).isalnum():
        return None
    url = f"{BASE_URL}/student/{stu_code}.do?timestamp={int(time.time() * 1000)}"
    try:
        start = time.time()
        proxy = campus_direct.proxy_for(url)
        route = {"proxies": {"https": proxy}} if proxy else {}
        r = requests.get(url, headers=auth.build_headers(), timeout=timeout, allow_redirects=False, **route)
        end = time.time()
        if r.status_code == 401:
            auth.check_failure = "login"
            return None
        if r.status_code in (301, 302, 303, 307, 308):
            location = urllib.parse.urlsplit(r.headers.get("Location") or "")
            if location.scheme == "https" and location.netloc in ("auth4.jnu.edu.cn", "icas.jnu.edu.cn"):
                auth.check_failure = "login"
            return None
        if r.status_code in (502, 503, 504):
            auth.check_failure = str(r.status_code)
            return None
        if r.status_code != 200 or "<html" in r.text.lower():
            return None
        j = r.json()
        if str(j.get("code")) != "1" or not isinstance(j.get("data"), dict):
            return None
        data = j["data"]
        if str(data.get("code") or "") != str(stu_code) or not data.get("campus"):
            return None
        auth.student_code = str(stu_code)
        auth.campus = str(data["campus"])
        auth.latency = round((end - start) * 1000)
        auth.offset = None
        if r.headers.get("Date"):
            try:
                # HTTP dates have only second precision. Use solely to flag clock skew.
                server = email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
                delta = server + 0.5 - (start + end) / 2
                if abs(delta) >= 2:
                    auth.offset = delta
            except (ValueError, TypeError, OverflowError):
                pass
        auth.student_name = str(data.get("name") or "")
        auth.check_failure = ""
        return data
    except (requests.Timeout, requests.ConnectionError):
        auth.check_failure = "network"
        return None
    except Exception:
        return None


def get_selectable_batches(student_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """筛选当前学生可选（canSelect == '1'）的批次。"""
    batches = student_data.get("electiveBatchList") or []
    return [b for b in batches if str(b.get("canSelect")) == "1"]
