"""One manually reviewed description per request. No files, logs or AI client."""
from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request

# The public Apps Script web app is fixed at build time. Never accept a URL,
# recipient, API key or extra metadata from the UI or from a model response.
_DEPLOYMENT = ""
_LIMIT = 600
_PRIVATE = re.compile(
    r"@|[\\/]|www\.|(?:sk-|gh[pousr]_|github_pat_|bearer|password|token|secret|cookie|authorization)"
    r"|(?:key|密码|密钥|口令|令牌|验证码|手机|微信|邮箱|身份证|住址|电话|账号|帐号|姓名|qq|用户名)[:=是为]"
    r"|(?:我叫|我住|我的名字|真实姓名|联系我|家庭地址|收件地址|身份证号|银行卡号)"
    r"|(?:[a-z0-9_-]{18,})|(?:\d[-.()]*){7}|(?:\d{1,3}\.){3}\d"
    r"|[a-z0-9-]+\.[a-z]{2,}|[0-9a-f]*:[0-9a-f]*:[0-9a-f]*:"
    r"|[零一二三四五六七八九幺〇]{7,}|[a-zA-Z]:\\|[<>]|-----BEGIN",
    re.IGNORECASE | re.ASCII,
)
_REJECT = "可能含有个人信息、密钥、链接或路径。请只写操作和现象，删除这些内容后再试。"


def _compact(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def validate(text: str, private=()) -> str:
    if not isinstance(text, str) or len(text) > _LIMIT:
        raise ValueError("请用 4 到 600 个字描述问题。")
    text = unicodedata.normalize("NFKC", text).strip()
    compact = _compact(text)
    if len(compact) < 4 or any(unicodedata.category(c).startswith("C") for c in text if c != "\n"):
        raise ValueError("请用 4 到 600 个字描述问题，移除不可见字符。")
    if len(text.encode("utf-16-le")) > 2 * _LIMIT:
        raise ValueError("描述过长，请缩短后再试。")
    if (_PRIVATE.search(compact) or re.search(r"\d{6,}", re.sub(r"[^\w]|_", "", compact))
            or re.search(r"(?:[a-z0-9_-]*[a-z])(?=[a-z0-9_-]*\d)[a-z0-9_-]{11,}", compact)
            or any(_compact(value) in compact for value in private if value and _compact(value))):
        raise ValueError(_REJECT)
    return text


class _ReceiptOnly(urllib.request.HTTPRedirectHandler):
    """Apps Script ContentService serves the result via one anonymous GET."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urllib.parse.urlsplit(newurl)
        if (code in (302, 303) and req.get_method() == "POST"
                and url.scheme == "https" and url.netloc == "script.googleusercontent.com"
                and url.path == "/macros/echo" and not url.fragment):
            return urllib.request.Request(newurl, method="GET")
        return None


def _deliver(text: str) -> str:
    url = f"https://script.google.com/macros/s/{_DEPLOYMENT}/exec"
    data = json.dumps({"description": text}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", "User-Agent": "LittleNavigator",
    })
    with urllib.request.build_opener(_ReceiptOnly()).open(request, timeout=10) as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            return "unknown"
        body = response.read(257)
        if len(body) <= 256:
            result = json.loads(body)
            for status in ("sent", "busy", "invalid"):
                if result == {"status": status}:
                    return status
    return "unknown"


class Feedback:
    @staticmethod
    def available() -> bool:
        return bool(_DEPLOYMENT)

    def __init__(self):
        self._gate = threading.Lock()
        self._next = 0.0

    def handle(self, body, *, preview: bool, private=()) -> dict:
        expected = {"description"} if preview else {"description", "confirmed"}
        if set(body) != expected or (not preview and body.get("confirmed") is not True):
            raise ValueError("本次未发送，请先核对描述并确认。")
        text = validate(body["description"], private)
        if preview:
            return {"description": text, "available": bool(_DEPLOYMENT)}
        if text != body["description"]:
            raise ValueError("描述已改变，请重新预览。")
        if not _DEPLOYMENT:
            return {"status": "offline"}
        if not self._gate.acquire(blocking=False):
            return {"status": "busy"}
        if time.monotonic() < self._next:
            self._gate.release()
            return {"status": "busy"}
        self._next = time.monotonic() + 30
        result = {"status": "unknown"}

        def send():
            try:
                result["status"] = _deliver(text)
            except Exception:
                # Exceptions may include private data. Never echo, log or auto-retry.
                pass
            finally:
                self._gate.release()

        worker = threading.Thread(target=send, name="feedback", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            self._gate.release()
            return {"status": "busy"}
        worker.join(18)
        return result.copy()
