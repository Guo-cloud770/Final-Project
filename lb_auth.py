"""Local, market-data-only Longbridge OAuth client. No brokerage operations."""
import base64
from contextlib import contextmanager
import ctypes
from hashlib import sha256
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import webbrowser


ENDPOINTS = ("https://openapi.longbridge.com", "https://openapi.longbridge.cn")
QUOTES = "/v1/quote/quotes"
PATHS = frozenset((QUOTES, "/v1/quote/trades", "/v1/quote/intraday"))
_guard = threading.RLock()
_refresh_guard = threading.Lock()
_session = None
_loaded = False
_version = None
_generation = 0
_state = "unbound"
_message = "未绑定长桥，可使用公开行情和其他已连接来源"
_retry = 0
_invalid = False


class APIError(OSError):
    """Only safe codes may leave the HTTP layer. Never log response bodies or URLs."""
    def __init__(self, code=-1):
        self.code = int(code) if str(code).lstrip("-").isdigit() else -1
        super().__init__(f"长桥行情暂不可用（{self.code}）")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _request(host, path, fields, *, bearer=None, form=False, timeout=8):
    if host not in ENDPOINTS or (path not in PATHS if bearer else
                                 path not in ("/oauth2/register", "/oauth2/token")):
        raise APIError()
    headers = {"Accept": "application/json", "User-Agent": "TidePaper/1.0",
               "Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    payload = urlencode(fields).encode() if form else json.dumps(fields).encode()
    try:
        request = Request(host+path, data=payload, headers=headers)
        with build_opener(_NoRedirect).open(request,timeout=timeout) as resp:
            data = json.loads(resp.read(6*1024**2))
        if not isinstance(data,dict):
            raise APIError()
        return data
    except HTTPError as exc:
        code = exc.code
        exc.close()
    except (ValueError, OSError, EOFError, OverflowError, HTTPException):
        code = -1
    raise APIError(code)


def _file():
    # One grant per OS login, shared by locally installed and portable editions.
    # Keep it out of the course project, exported portfolio and all installers.
    if os.name == "nt":
        home = Path(os.environ["LOCALAPPDATA"]) / "TidePaperQuotes"
    elif sys.platform == "darwin":
        home = Path.home() / "Library" / "Application Support" / "TidePaperQuotes"
    else:
        home = Path.home() / ".local" / "share" / "tide-paper-quotes"
    return home / "longbridge.dat"


def _revision():
    try:
        stat_info = _file().lstat()
        return stat_info.st_mtime_ns,stat_info.st_size,stat_info.st_ino
    except OSError:
        return None


@contextmanager
def _writer():
    # Refresh tokens can rotate. Serialize refresh, rebind and unlink across apps.
    path = _file().with_suffix(".lock")
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with path.open("a+b") as handle:
        if os.name=="nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(),msvcrt.LK_LOCK,1)
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_EX)
        yield


def _protect(data, decrypt=False):
    """Use per-user DPAPI on Windows. Unix uses an owner-only file."""
    if os.name != "nt":
        return data
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [("size",wintypes.DWORD), ("buf",ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(data)
    src, dst = Blob(len(data),ctypes.cast(buf,ctypes.c_void_p)), Blob()
    api = ctypes.WinDLL("crypt32",use_last_error=True)
    fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst)):
        raise OSError("无法访问本机长桥凭据")
    try:
        return ctypes.string_at(dst.buf,dst.size)
    finally:
        ctypes.WinDLL("kernel32").LocalFree(ctypes.c_void_p(dst.buf))


def _save(session):
    global _version
    path = _file()
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    encrypted = _protect(json.dumps(session).encode())
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        filename = Path(tmp.name)
        try:
            tmp.write(encrypted)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(filename,path)
            _version = _revision()
        finally:
            tmp.close()
            filename.unlink(missing_ok=True)


def _load():
    global _session, _loaded, _state, _message, _version, _generation, _invalid, _retry
    rev = _revision()
    if _loaded and rev == _version:
        return
    if _loaded:
        _generation += 1
    _session, _invalid, _retry = None, False, 0
    _state, _message = "unbound", "未绑定长桥，可使用公开行情和其他已连接来源"
    _loaded = True
    _version = rev
    path = _file()
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 128*1024:
            raise ValueError()
        if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError()
        session = json.loads(_protect(path.read_bytes(),True))
        if (not isinstance(session,dict) or session.get("host") not in ENDPOINTS
                or not isinstance(session.get("expires"),(float,int))
                or not all(isinstance(session.get(k),str) and session[k]
                           for k in ("access_token","client_id","refresh_token"))):
            raise ValueError()
        _session = session
        _state, _message = "connected", "本机已授权 · 仅行情 · 逐只比较可用来源"
    except FileNotFoundError:
        return
    except (ValueError,OSError,TypeError):
        _state, _message = "error", "本机授权不可用，请重新绑定。其他行情源不受影响"


def _offline():
    return os.getenv("PAPER_OFFLINE") == "1"


def status():
    with _guard:
        _load()
        if _offline():
            return dict(state="offline",message="离线模式 · 只显示本机快照",bound=bool(_session))
        return dict(state=_state,message=_message,bound=bool(_session))


def connected():
    if _offline():
        return False
    with _guard:
        _load()
        return bool(_session and not _invalid and time.monotonic() >= _retry)


def generation():
    with _guard:
        _load()
        return _generation


def _parse_grant(data, client, host, old=None):
    # A market-data-only registration requests no account, order or watchlist scopes.
    scopes = set(str(data.get("scope") or "").split())
    if scopes - {"3", "quote", "quote.read", "market_data", "market.read"}:
        raise APIError(-3)
    token = data.get("access_token")
    refresh = data.get("refresh_token") or (old or {}).get("refresh_token")
    if not all(isinstance(x,str) and x and x.isascii() and x.isprintable()
               for x in (token,refresh,client)):
        raise APIError(-2)
    expires = data.get("expires_in",3600)
    if not str(expires).isdigit() or int(expires) <= 0:
        raise APIError(-2)
    return dict(host=host,client_id=client,access_token=token,refresh_token=refresh,
                expires=time.time()+int(expires))


def _usable(session,force=False):
    global _session
    with _refresh_guard:
        with _guard:
            if not _session or _invalid:
                raise APIError(401)
            if session is not _session:
                if session["client_id"] != _session["client_id"]:
                    raise APIError(401)
                return _session
            if not force and time.time() < session["expires"]-90:
                return session
        with _writer():
            with _guard:
                _load()
                if session is not _session:
                    if _session and _session["client_id"] == session["client_id"]:
                        return _session
                    raise APIError(401)
            try:
                data = _request(session["host"],"/oauth2/token",dict(grant_type="refresh_token",
                    client_id=session["client_id"],refresh_token=session["refresh_token"]), form=True,timeout=4)
            except APIError as exc:
                if exc.code in (400,401,403):
                    raise APIError(401) from None
                raise
            updated = _parse_grant(data,session["client_id"],session["host"],session)
            with _guard:
                if session is not _session:
                    raise APIError(401)
                _save(updated)
                _session = updated
                return updated


def _query(session,path,payload,timeout):
    data = _request(session["host"],path,payload,bearer=session["access_token"],timeout=timeout)
    code = data.get("code",-1)
    if str(code) != "0" or not isinstance(data.get("data"),dict):
        raise APIError(code)
    return data["data"]


def post(path,payload,timeout=3.0):
    global _retry, _invalid, _state, _message
    if path not in PATHS or not connected():
        raise APIError()
    with _guard:
        session = _session
        generation_id = _generation
    if not session:
        raise APIError()
    try:
        session = _usable(session)
        try:
            answer = _query(session,path,payload,timeout)
        except APIError as e:
            if e.code not in (401,401001,401002,401003):
                raise
            session = _usable(session,True)
            answer = _query(session,path,payload,timeout)
        with _guard:
            _load()
            if generation_id != _generation:
                raise APIError()
            if _state != "waiting":
                _state, _message = "connected", "已连接长桥 · 仅行情 · 逐只比较可用来源"
        return answer
    except OSError as e:
        code = getattr(e,"code",-1)
        with _guard:
            if generation_id == _generation and _state != "waiting":
                if code in (401,-3,401001,401002,401003):
                    _invalid = True
                    _state, _message = "error","授权失效，请重新绑定。其他行情源不受影响"
                elif code == 429 or (path == QUOTES and code in (-1,500,502,503,504)):
                    _retry = time.monotonic()+(30 if code == 429 else 10)
                    _state, _message = "error","长桥暂不可用，稍后自动重试"
                elif path == QUOTES:
                    _state, _message = "error",f"长桥未返回报价（{code}），逐只比较可用来源"
        raise APIError(code) from None


class _Callback(BaseHTTPRequestHandler):
    """One local callback with PKCE and state verification, no request logging."""
    def log_message(self,*args):
        pass

    def do_GET(self):
        parsed = urlsplit(self.path)
        fields = parse_qs(parsed.query,max_num_fields=24)
        provided = fields.get("state",[""])[0]
        expected = "127.0.0.1:"+str(self.server.server_port)
        if (self.headers.get("Host") != expected or parsed.path != "/callback" or
                not secrets.compare_digest(provided.encode(),self.server.nonce.encode())):
            self.send_error(404)
            return
        code = fields.get("code",[""])[0]
        self.server.result = code if code and not fields.get("error") else ""
        note = "已收到授权回调，请回到潮汐模拟盘查看连接状态。" if self.server.result else "未授权。潮汐模拟盘仍可使用公开行情。"
        body = ('<!doctype html><html lang="zh"><meta charset="utf-8">'
                '<title>潮汐模拟盘 · 长桥行情</title><style>body{margin:12vh auto;padding:32px;'
                'max-width:540px;background:#f3f6fb;color:#23304b;font:17px/1.8 system-ui}'
                'h2{color:#1762e8}</style><h2>潮汐模拟盘 · 长桥行情</h2><p>'+note+
                '</p><p>可以关闭此页面。</p></html>').encode()
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _LocalServer(HTTPServer):
    allow_reuse_address = False
    def get_request(self):
        sock,addr = super().get_request()
        sock.settimeout(2)
        return sock, addr

    def handle_error(self,request,client_address):
        pass


def _authorize(seq):
    global _session, _state, _message, _generation, _invalid, _retry
    try:
        with _LocalServer(("127.0.0.1",0),_Callback) as server:
            uri = f"http://127.0.0.1:{server.server_port}/callback"
            server.timeout = .4
            server.nonce = secrets.token_urlsafe(32)
            server.result = None
            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
            registration = dict(client_name="Tide Paper - Market Data Only",
                redirect_uris=[uri],token_endpoint_auth_method="none",
                grant_types=["authorization_code","refresh_token"],response_types=["code"],scope="")
            for host in ENDPOINTS:
                try:
                    registered = _request(host,"/oauth2/register",registration)
                    client = registered.get("client_id")
                    if isinstance(client,str) and client and not registered.get("client_secret"):
                        break
                except APIError:
                    if host == ENDPOINTS[-1]:
                        raise
            else:
                raise APIError(-2)
            if seq != generation():
                return
            auth_url = host+"/oauth2/authorize?"+urlencode(dict(response_type="code",
                client_id=client,redirect_uri=uri,scope="3",state=server.nonce,
                code_challenge=challenge,code_challenge_method="S256"))
            if not webbrowser.open(auth_url,new=2):
                raise APIError(-4)
            with _guard:
                if seq != _generation:
                    return
                _message = "请在长桥页面仅授权行情，完成后自动连接"
            expires = time.monotonic()+480
            while server.result is None and seq == generation() and time.monotonic()<expires:
                server.handle_request()
            if seq != generation():
                return
            if not server.result:
                raise APIError(-5)
            grant = _request(host,"/oauth2/token",dict(grant_type="authorization_code",
                client_id=client,redirect_uri=uri,code=server.result,code_verifier=verifier),form=True)
            session = _parse_grant(grant,client,host)
        with _writer(), _guard:
            _load()
            if seq != _generation:
                return
            _save(session)
            _session, _retry, _invalid = session, 0, False
            _generation += 1
            _state, _message = "connected", "本机已授权 · 仅行情 · 逐只比较可用来源"
        try:
            post(QUOTES,{"symbol":["AAPL.US"]})
        except APIError:
            pass
    except Exception as e:
        code = getattr(e,"code",-1)
        message = {-3:"请重新绑定，仅勾选行情权限", -4:"无法启动浏览器，请检查默认浏览器",
                   -5:"授权未完成，可重新绑定"}.get(code,f"长桥授权失败（{code}），请重试")
        with _guard:
            if seq == _generation:
                _state, _message = "error", message


def start():
    global _state, _message, _generation
    with _guard:
        _load()
        if _offline() or _state == "waiting":
            return
        _generation += 1
        _state, _message = "waiting","正在打开长桥官方授权页…"
        threading.Thread(target=_authorize,args=(_generation,),daemon=True,name="longbridge-login").start()


def disconnect():
    global _session, _generation, _retry, _state, _message, _invalid, _version
    with _writer(), _guard:
        _load()
        _generation += 1
        _session, _retry, _invalid = None, 0, False
        try:
            _file().unlink(missing_ok=True)
            _version = None
        except OSError:
            _state, _message = "error","本机授权文件无法删除，请检查文件权限后重试"
            return
        _state, _message = "unbound", "本机长桥已解绑，其他行情源不受影响"


if __name__ == "__main__":
    start()
    current = ""
    while True:
        info = status()
        if info["message"] != current:
            current = info["message"]
            print(current,flush=True)
        if info["state"] != "waiting":
            break
        time.sleep(.4)
