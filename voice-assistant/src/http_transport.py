"""受限的外部 HTTP 取数：不跟随重定向、限字节数、按时返回。

为什么不用裸 ``urllib.request.urlopen``：
- 默认 opener **会跟随 30x**，而且跳转后仍带着 ``Authorization`` /
  ``X-Api-Key`` 这类头。服务商或中间人回一个 302 到自己的域名，用户的
  密钥就被送到那边去了（审计 S02）。
- ``timeout=`` 只约束单次 socket 操作，不管请求总时长；也不限制响应体
  大小。一个慢速大响应能把一次问答拖死（S04/A13/A14）。

所以这里只做三件事：**拒跳转、限字节、按墙钟返回**。
"""
from __future__ import annotations

from contextlib import contextmanager
import threading
import http.client
import re
import select
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

# 响应体上限：JSON 1 MiB、音频 8 MiB。错误体直接关闭。
DEFAULT_JSON_LIMIT = 1 << 20
DEFAULT_AUDIO_LIMIT = 8 << 20

# 真正卡住（已经超时返回、但线程还没退）的请求最多允许 2 个。
# 标准库没法强杀阻塞中的 DNS/read，只能限制同时卡住的数量，让
# 后续请求有界失败而不是无限建线程。
_MAX_STRANDED = 2
_stranded_lock = threading.Lock()
_stranded = [0]


class Cancelled(RuntimeError):
    """调用方主动取消。不算网络失败，不计熔断。"""


class HttpFailure(OSError):
    """HTTP 层失败。message 已脱敏，可直接给用户看。"""

    def __init__(self, status: int | None, message: str):
        super().__init__(message)
        self.status = status
        self.message = message

    def __str__(self) -> str:      # pragma: no cover - 只影响显示
        return self.message


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """所有 30x 都不跟随——不给凭据离开原地址的机会。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
# 只保存已读完且仍可用的直连 TLS 套接字。请求头和凭据按次提交。
_idle_https: dict[tuple[str, int], tuple[float, http.client.HTTPSConnection]] = {}
_idle_https_lock = threading.Lock()
_https_idle_s = 30.0
_max_idle_https = 4


def _socket_idle(conn: http.client.HTTPSConnection) -> bool:
    try:
        sock = conn.sock
        if sock is None:
            return False
        readable, _, exceptional = select.select([sock], [], [sock], 0)
        return not readable and not exceptional
    except (OSError, ValueError):
        return False


def _take_https(origin: tuple[str, int], timeout: float
                ) -> tuple[http.client.HTTPSConnection, bool]:
    with _idle_https_lock:
        now = time.monotonic()
        for key, (expires, conn) in list(_idle_https.items()):
            if expires <= now:
                _idle_https.pop(key)
                conn.close()
        cached = _idle_https.pop(origin, None)
    if cached is not None:
        conn = cached[1]
        if _socket_idle(conn):
            conn.timeout = timeout
            try:
                conn.sock.settimeout(timeout)
            except OSError:
                pass
            else:
                return conn, True
        conn.close()
    return http.client.HTTPSConnection(*origin, timeout=timeout), False


def _park_https(origin: tuple[str, int], conn: http.client.HTTPSConnection) -> None:
    with _idle_https_lock:
        replaced = _idle_https.pop(origin, None)
        if replaced is not None:
            replaced[1].close()
        if len(_idle_https) >= _max_idle_https:
            oldest = next(iter(_idle_https))
            _idle_https.pop(oldest)[1].close()
        _idle_https[origin] = (time.monotonic() + _https_idle_s, conn)


_STALE_HTTPS_ERRORS = (
    http.client.RemoteDisconnected, http.client.BadStatusLine,
    ConnectionResetError, BrokenPipeError,
)


class _RequestInterrupt:
    """中断底层 TCP I/O，SSL 对象始终由发起请求的工作线程管理。"""

    def __init__(self):
        self.abandoned = threading.Event()
        self._lock = threading.Lock()
        self._socket = None

    @contextmanager
    def watch(self, sock):
        # 持有 makefile 的 I/O 引用。即使 HTTPConnection 提前 close，
        # 底层句柄也只能在取消线程退出临界区、工作线程释放引用后回收。
        with sock.makefile("rb", buffering=0):
            with self._lock:
                self._socket = sock
            try:
                yield
            finally:
                with self._lock:
                    self._socket = None

    def abort(self):
        self.abandoned.set()
        with self._lock:
            if self._socket is not None:
                try:
                    # 直接调用 TCP 实现。SSLSocket 的覆写会清空 _sslobj。
                    socket.socket.shutdown(self._socket, socket.SHUT_RDWR)
                except OSError:
                    pass


def _direct_https_fetch(parsed, method, headers, body, deadline, max_bytes,
                        stopped, interrupt) -> bytes:
    origin = (parsed.hostname, parsed.port or 443)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    for attempt in range(2):
        if stopped():
            raise Cancelled("请求已取消")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("HTTPS 请求开始前已超时")
        if attempt == 0:
            conn, reused = _take_https(origin, remaining)
        else:
            conn = http.client.HTTPSConnection(*origin, timeout=remaining)
            reused = False
        reusable = False
        try:
            if conn.sock is None:
                conn.connect()
            with interrupt.watch(conn.sock):
                if stopped():
                    raise Cancelled("请求已取消")
                if time.monotonic() >= deadline:
                    raise TimeoutError("HTTPS 请求发送前已超时")
                try:
                    conn.request(method, path, body=body, headers=headers or {})
                    resp = conn.getresponse()
                except _STALE_HTTPS_ERRORS:
                    if reused and not stopped() and time.monotonic() < deadline:
                        continue
                    raise
                with resp:
                    if not 200 <= resp.status < 300:
                        raise HttpFailure(resp.status, _status_reason(resp.status))
                    data = _read_capped(resp, max_bytes, stopped)
                    if time.monotonic() >= deadline:
                        raise TimeoutError("HTTPS 响应超过请求时限")
                    reusable = not resp.will_close and conn.sock is not None
                return data
        except http.client.HTTPException as exc:
            raise HttpFailure(None, "HTTPS 响应不完整或连接已关闭") from exc
        finally:
            if reusable and not stopped():
                _park_https(origin, conn)
            else:
                conn.close()


def _stranded_count() -> int:
    with _stranded_lock:
        return _stranded[0]


def _take_slot() -> bool:
    with _stranded_lock:
        if _stranded[0] >= _MAX_STRANDED:
            return False
        _stranded[0] += 1
        return True


def _drop_slot() -> None:
    with _stranded_lock:
        if _stranded[0] > 0:
            _stranded[0] -= 1


def _status_reason(status: int) -> str:
    if 300 <= status < 400:
        return "服务端要求跳转到别的地址；为避免把密钥发给第三方，这里不跟随跳转，请直接填写最终接口地址"
    if status == 401:
        return "鉴权失败：检查密钥是否有效"
    if status == 403:
        return "服务端拒绝访问：检查密钥权限或所在地区"
    if status == 404:
        return "接口地址不存在：检查 base_url 是否写全（通常以 /v1 结尾）"
    if status == 429:
        return "请求太频繁或额度用尽，稍后再试"
    if status >= 500:
        return f"服务端错误（HTTP {status}），稍后再试"
    return f"请求失败（HTTP {status}）"


URL_CREDENTIAL_ERROR = "接口地址不能包含账号、密码或密钥，请将密钥单独填入 API Key 栏。"
_CREDENTIAL = re.compile(
    r"(?:^|[?&#;/])\s*(?:x[-_]?)?(?:(?:api|access|auth|client|private|refresh)[-_]?)?"
    r"(?:key|secret|token|auth|authorization|password|passwd|signature|sig|credential)\s*="
    r"|(?:^|[/=?&#])sk-[a-z0-9_-]{8,}", re.IGNORECASE)


def url_contains_credentials(url: str) -> bool:
    """旧版允许把带凭据的地址存进 YAML。读取时隐去，发送之前再次拒绝。"""
    decoded = urllib.parse.unquote(url.strip())
    try:
        return (urllib.parse.urlsplit(decoded).username is not None
                or bool(_CREDENTIAL.search(decoded)))
    except ValueError:
        return True


def fetch_bytes(method: str, url: str, headers: dict | None = None,
                body: bytes | None = None, *, deadline_s: float = 8.0,
                max_bytes: int = DEFAULT_JSON_LIMIT,
                cancelled=None, reuse_https: bool = False) -> bytes:
    """取回响应体字节；超时/超限/跳转都抛 HttpFailure(或 TimeoutError)。

    ``deadline_s`` 是**整次请求**的墙上时间预算，不是单次 socket 超时。
    """
    if method not in ("GET", "POST"):
        raise ValueError(f"不支持的方法：{method}")
    if url_contains_credentials(url):
        raise HttpFailure(None, URL_CREDENTIAL_ERROR)
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HttpFailure(None, "接口地址必须以 http:// 或 https:// 开头")
    if not parsed.hostname:
        raise HttpFailure(None, "接口地址缺少主机名")

    if deadline_s is None or deadline_s <= 0:
        raise HttpFailure(None, "请求超时预算无效")
    if cancelled is not None and cancelled():
        raise Cancelled("请求已取消")
    if not _take_slot():
        raise HttpFailure(None, "有网络请求卡住还没返回，请稍后再试")

    box: dict = {}
    deadline = time.monotonic() + deadline_s
    interrupt = _RequestInterrupt()

    def stopped():
        return interrupt.abandoned.is_set() or (cancelled is not None and cancelled())

    def work() -> None:
        try:
            if reuse_https and parsed.scheme == "https":
                proxies = urllib.request.getproxies()
                if (not (proxies.get("https") or proxies.get("all"))
                        or urllib.request.proxy_bypass(parsed.netloc)):
                    box["data"] = _direct_https_fetch(
                        urllib.parse.urlsplit(url), method, headers, body, deadline,
                        max_bytes, stopped, interrupt)
                    return
            req = urllib.request.Request(url, data=body, method=method)
            for key, value in (headers or {}).items():
                req.add_header(key, value)
            try:
                if stopped():
                    raise Cancelled("请求已取消")
                with _OPENER.open(req, timeout=deadline_s) as resp:
                    box["data"] = _read_capped(resp, max_bytes, stopped)
            except urllib.error.HTTPError as exc:
                status = int(getattr(exc, "code", 0) or 0)
                # 不等待错误正文。HTTPError 本身持有文件和套接字，必须显式关闭。
                exc.close()
                raise HttpFailure(status, _status_reason(status)) from None
        except BaseException as exc:   # noqa: BLE001
            # 不让网络线程的异常回溯通过闭包保留请求头、响应和原生句柄。
            exc.__context__ = None
            box["error"] = exc.with_traceback(None)
        finally:
            _drop_slot()

    try:
        worker = threading.Thread(target=work, name="http-fetch", daemon=True)
        worker.start()
    except RuntimeError as exc:
        _drop_slot()
        raise HttpFailure(None, "暂时无法启动网络请求，请稍后重试") from exc
    if cancelled is None:
        worker.join(max(0., deadline - time.monotonic()))
    else:
        while worker.is_alive() and time.monotonic() < deadline:
            if cancelled():
                break
            worker.join(min(.015, max(0., deadline - time.monotonic())))
    if cancelled is not None and cancelled():
        if worker.is_alive():
            interrupt.abort()
            worker.join(min(.025, max(0., deadline - time.monotonic())))
        raise Cancelled("请求已取消")
    if worker.is_alive():
        interrupt.abort()
        raise TimeoutError(f"网络请求超过 {deadline_s:.1f} 秒没有返回")
    if "error" in box:
        raise box.pop("error")
    return box.get("data", b"")


def _read_capped(resp, max_bytes: int, cancelled=None) -> bytes:  # noqa: ANN001
    chunks: list[bytes] = []
    total = 0
    declared = resp.headers.get("Content-Length") if resp.headers else None
    expected = None
    if declared and not getattr(resp, "chunked", False):
        if len(declared) > 20 or not declared.isascii() or not declared.isdigit():
            raise HttpFailure(None, "响应体长度字段无效")
        expected = int(declared)
        if expected > max_bytes:
            raise HttpFailure(None, f"响应体过大（{declared} 字节），已拒绝")
    # read(65536) 会等到整块填满。慢速响应也要在每次底层读取后处理取消。
    read = resp.read1 if isinstance(resp, http.client.HTTPResponse) else resp.read
    while True:
        if cancelled is not None and cancelled():
            raise Cancelled("请求已取消")
        chunk = read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HttpFailure(None, "响应体超过上限，已拒绝")
        chunks.append(chunk)
    if expected is not None and total != expected:
        raise HttpFailure(None, "响应体不完整，请检查网络连接")
    return b"".join(chunks)
