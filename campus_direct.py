"""Loopback-only tunnel to Jinan University. No TLS interception, credentials or request logs."""
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import socket
import socketserver
import struct
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

from runtime_paths import browser_environment, data_dir

VALID = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*jnu\.edu\.cn', re.ASCII)
def permitted(host):
    return len(host) <= 253 and VALID.fullmatch(host.lower().removesuffix('.')) is not None

def take(sock, size):
    result = bytearray()
    while len(result) < size:
        data = sock.recv(size-len(result))
        if not data:
            raise EOFError()
        result.extend(data)
    return bytes(result)

def skipname(buf, pos):
    while buf[pos]:
        if buf[pos] & 192 == 192:
            return pos+2
        if buf[pos]>63:
            raise ValueError()
        pos+=buf[pos]+1
    return pos+1

class Physical:
    def __init__(self, index, local, resolvers):
        self.index=int(index)
        self.local=str(ipaddress.IPv4Address(local))
        self.resolvers=[str(ipaddress.IPv4Address(x)) for x in resolvers if x]
        self.cache={}
        self.lock=threading.Lock()
        self.count=0
        if self.index<=0 or not self.resolvers:
            raise ValueError('No physical DNS available')

    def new_socket(self, kind=socket.SOCK_STREAM):
        s=socket.socket(socket.AF_INET,kind)
        try:
            s.settimeout(7)
            # Windows IP_UNICAST_IF takes the interface index in network byte order.
            s.setsockopt(socket.IPPROTO_IP,31,struct.pack('!I',self.index))
            s.bind((self.local,0))
            return s
        except Exception:
            s.close()
            raise

    def query(self, host, server):
        if not permitted(host):
            raise ValueError('Only school domains allowed')
        query=secrets.token_bytes(2)+struct.pack('!5H',256,1,0,0,0)
        query+=b''.join(bytes([len(k)])+k.encode('ascii') for k in host.split('.'))+b'\0\0\1\0\1'
        with self.new_socket(socket.SOCK_DGRAM) as sock:
            sock.settimeout(2.5)
            sock.connect((server,53))
            sock.send(query)
            msg=sock.recv(4096)
        if len(msg)>3 and msg[2]&2:
            with self.new_socket() as sock:
                sock.connect((server,53))
                sock.sendall(struct.pack('!H',len(query))+query)
                msg=take(sock,int.from_bytes(take(sock,2),'big'))
        if (len(msg)<len(query) or msg[:2]!=query[:2] or msg[2]&0xfa!=128 or msg[3]&15
                or msg[4:6]!=b'\x00\x01' or msg[12:len(query)].lower()!=query[12:]):
            raise ValueError('Invalid DNS answer')
        out=[]
        i=len(query)
        ttl=300
        for _ in range(int.from_bytes(msg[6:8],'big')):
            i=skipname(msg,i)
            kind,cls,life,size=struct.unpack_from('!HHIH',msg,i)
            i+=10
            ttl=min(ttl,life)
            if kind==1 and cls==1 and size==4:
                ip=ipaddress.IPv4Address(msg[i:i+4])
                if ip.is_global and not ip.is_multicast and not ip.is_reserved:
                    out.append(str(ip))
            i+=size
        if not out:
            raise ValueError('No public A record')
        return list(dict.fromkeys(out)),max(1,ttl)

    def addresses(self, host):
        if not permitted(host):
            raise ValueError()
        with self.lock:
            ips, expires=self.cache.get(host,([],0))
            if time.monotonic()<expires:
                return ips
        for server in self.resolvers:
            try:
                ips,ttl=self.query(host,server)
            except (OSError,ValueError,IndexError,EOFError,struct.error):
                continue
            with self.lock:
                if len(self.cache)>512:
                    self.cache.clear()
                self.cache[host]=(ips,time.monotonic()+ttl)
            return ips
        raise OSError('School DNS failed')

    def connect(self, host, port):
        host=host.lower().removesuffix('.')
        if port not in (80,443) or not permitted(host):
            raise ValueError()
        for ip in self.addresses(host)[:4]:
            s=self.new_socket()
            try:
                s.connect((ip,port))
                with self.lock:
                    self.count+=1
                return s
            except OSError:
                s.close()
        with self.lock:
            self.cache.pop(host,None)
        raise OSError('School connection failed')

def relay(a,b):
    a.settimeout(25)
    b.settimeout(25)
    with selectors.DefaultSelector() as selector:
        selector.register(a,selectors.EVENT_READ,b)
        selector.register(b,selectors.EVENT_READ,a)
        while selector.get_map():
            ready=selector.select(180)
            if not ready:
                return
            for key,_ in ready:
                data=key.fileobj.recv(65536)
                if data:
                    key.data.sendall(data)
                else:
                    selector.unregister(key.fileobj)
                    with contextlib.suppress(OSError):
                        key.data.shutdown(socket.SHUT_WR)

class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            self.request.settimeout(8)
            first=take(self.request,1)
            if first==b'\x05':
                return self.socks()
            if first in (b'C',b'G'):
                return self.http(first)
        except (OSError,EOFError,UnicodeError,ValueError,IndexError,struct.error):
            return

    def socks(self):
        c=self.request
        if 0 not in take(c,take(c,1)[0]):
            return c.sendall(b'\x05\xff')
        c.sendall(b'\x05\x00')
        if take(c,4)!=b'\x05\x01\x00\x03':
            return
        host=take(c,take(c,1)[0]).decode('ascii')
        port=int.from_bytes(take(c,2),'big')
        if not permitted(host) or port not in (443,80):
            return c.sendall(b'\x05\x02\x00\x01'+bytes(6))
        with self.server.net.connect(host,port) as remote:
            c.sendall(b'\x05\x00\x00\x01'+bytes(6))
            relay(c,remote)

    def http(self, first):
        c=self.request
        request=bytearray(first)
        while b'\r\n\r\n' not in request:
            buf=c.recv(4096)
            if not buf or len(request)+len(buf)>16384:
                return
            request.extend(buf)
        headers,tail=request.split(b'\r\n\r\n',1)
        method,path,ver=headers.split(b'\r\n',1)[0].decode('ascii').split(' ')
        if method=='GET' and path==self.server.path:
            self.server.pac_reads+=1
            content=self.server.pac
            return c.sendall(b'HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/x-ns-proxy-autoconfig\r\nCache-Control: no-store\r\nContent-Length: '+str(len(content)).encode()+b'\r\n\r\n'+content)
        if method!='CONNECT' or not path.endswith(':443') or not permitted(path[:-4]):
            return c.sendall(b'HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
        try:
            remote=self.server.net.connect(path[:-4],443)
        except (OSError,ValueError):
            return c.sendall(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
        with remote:
            c.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            if tail:
                remote.sendall(tail)
            relay(c,remote)

class CampusServer(socketserver.ThreadingTCPServer):
    daemon_threads=True
    request_queue_size=48
    def __init__(self, net, port=0, token=None):
        self.net=net
        self.pac_reads=0
        self.token = token or secrets.token_hex(20)
        self.path='/'+self.token+'/jnu.pac'
        super().__init__(('127.0.0.1',port),Handler)
        self.port=self.server_address[1]
        self.url='http://127.0.0.1:'+str(self.port)+self.path
        self.pac=('''function FindProxyForURL(url,host) {
  host=host.toLowerCase().replace(/[.]$/, "");
  if (host==="jnu.edu.cn" || host.slice(-11)===".jnu.edu.cn") {
    if (/^https:/i.test(url)) return "PROXY 127.0.0.1:PORT";
    if (/^http:/i.test(url)) return "SOCKS5 127.0.0.1:PORT";
  }
  return "DIRECT";
}
'''.replace('PORT',str(self.port))).encode('ascii')

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def network():
    """Read the best active physical IPv4 interface. Do not change OS routes or DNS."""
    script = r"""
$ErrorActionPreference='Stop'
$info=foreach ($dev in (Get-NetAdapter -Physical | Where-Object Status -eq 'Up')){
    $idx=$dev.ifIndex
    $route=Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' -InterfaceIndex $idx -ErrorAction SilentlyContinue | Sort-Object RouteMetric | Select-Object -First 1
    if (!$route) { continue }
    $src=(Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {$_.AddressState -eq 'Preferred' -and !$_.SkipAsSource} | Select-Object -First 1).IPAddress
    $dns=(Get-DnsClientServerAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses
    if ($src -and $dns) {
        [pscustomobject]@{index=$idx;local=$src;resolvers=@($dns);metric=[int]$route.InterfaceMetric+[int]$route.RouteMetric}
    }
}
$info | Sort-Object metric | Select-Object -First 1 | ConvertTo-Json -Compress
"""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with browser_environment():
        result = subprocess.run(
            [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=12,
        )
    conf = json.loads(result.stdout.strip())
    return Physical(conf["index"], conf["local"], conf["resolvers"])


def _endpoint(state):
    try:
        if state.is_symlink() or state.stat().st_size > 512:
            return 0, None
        info = json.loads(state.read_bytes())
        port, token = info["port"], info["token"]
        if type(port) is int and 1024 <= port <= 65535 and re.fullmatch("[0-9a-f]{40}", token):
            return port, token
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return 0, None


def _persist(state, server):
    state.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=state.parent, suffix=".tmp", delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_text(json.dumps({"port": server.port, "token": server.token}), encoding="ascii")
        temp.replace(state)
    finally:
        temp.unlink(missing_ok=True)


_lifecycle = threading.Lock()
_server = None


def ensure_started() -> str:
    """Call from a worker. Preserve the PAC endpoint for Edge across app restarts."""
    global _server
    with _lifecycle:
        if _server is not None:
            return _server.url
        server = None
        try:
            net = network()
            state = data_dir(__file__) / ".campus_route.json"
            port, token = _endpoint(state)
            try:
                server = CampusServer(net, port, token)
            except OSError:
                if not port:
                    raise
                server = CampusServer(net)
            if server.port != port or server.token != token:
                _persist(state, server)
            threading.Thread(
                target=server.serve_forever, args=(0.1,), name="JNU-direct", daemon=True
            ).start()
        except Exception as exc:
            if server is not None:
                server.server_close()
            raise RuntimeError("无法启动学校直连，请检查有线或无线网络后重试。") from exc
        _server = server
        return server.url


def proxy_for(url: str):
    """Return a loopback CONNECT endpoint only for supported university URLs."""
    server = _server
    if server is not None:
        try:
            parsed = urlsplit(url)
            if (parsed.scheme == "https" and parsed.username is None and parsed.hostname
                    and permitted(parsed.hostname) and parsed.port in (None, 443)):
                return f"http://127.0.0.1:{server.port}"
        except (ValueError, TypeError):
            pass
    return None


def status() -> dict:
    # Non-blocking even while the worker is still discovering network interfaces.
    server = _server
    return {
        "direct_ready": server is not None,
        "direct_used": server is not None and server.net.count > 0,
        "direct_pac": server is not None and server.pac_reads > 0,
    }


def shutdown():
    global _server
    with _lifecycle:
        server, _server = _server, None
        if server is not None:
            server.shutdown()
            server.server_close()
