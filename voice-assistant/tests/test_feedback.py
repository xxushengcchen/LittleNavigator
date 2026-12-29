"""The feedback path must never attach runtime state or contact real services."""
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
import urllib.request

import pytest

from app.server import Handler
from src import feedback


NOTE = "按下说话键后，窗口突然变白。"


@pytest.mark.parametrize("value", [
    "", None, 4, ["内容"], "白屏", "字" * 601, "内容\ud800无效", "窗口\u200b变白",
    "回信给 name＠mail。invalid", r"路径为 C:\Users\QA", "请看 https://example.invalid",
    "联系我一下", "电话 １５８ ００００ ６６６６", "示例一二三四五六七", "微信是abc",
    "邮箱:小明", "我叫测试", "账号＝user", "看日志 /home/test", "密码:测试",
    "请查 192.168.1.1", "测试 Bearer abc", "错误 sk-123", "a" * 21, "记录 12-34-56-78",
    "不小心贴了 q a - 4 2", "文件在 \\\\Share", "访问 www.test.invalid", "异常\nToken:abc",
])
def test_reject_private_and_invalid_text_before_delivery(value, monkeypatch):
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "test")
    service = feedback.Feedback()
    with patch.object(feedback, "_deliver") as call:
        for preview in (False, True):
            body = {"description": value}
            if not preview:
                body["confirmed"] = True
            with pytest.raises(ValueError):
                service.handle(body, preview=preview, private=("qa-42",))
        call.assert_not_called()


def test_preview_local_opt_in_exact_fields_and_rate_limit(monkeypatch):
    service = feedback.Feedback()
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "")
    with patch.object(feedback, "_deliver", return_value="sent") as call:
        checked = service.handle({"description": NOTE}, preview=True)
        assert not checked["available"]
        clean = checked["description"]
        body = {"description": clean, "confirmed": True}
        assert service.handle(body, preview=False)["status"] == "offline"
        monkeypatch.setattr(feedback, "_DEPLOYMENT", "test")
        assert service.handle({"description": NOTE}, preview=True)["available"]
        for change in ({"confirmed": 1}, {"confirmed": "true"}, {"confirmed": False},
                       {"description": clean + " "}, {"recipient": "other"}, {"logs": []},
                       {"recording": "test"}, {"settings": {}}, {"url": "https://example.invalid"}):
            with pytest.raises(ValueError):
                service.handle({**body, **change}, preview=False)
        call.assert_not_called()
        with ThreadPoolExecutor(max_workers=16) as pool:
            statuses = list(pool.map(lambda _: service.handle(body, preview=False)["status"], range(100)))
        assert statuses.count("sent") == 1 and statuses.count("busy") == 99
        call.assert_called_once_with(clean)


def test_only_description_is_transmitted():
    with patch.object(urllib.request, "build_opener") as opener:
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/json"
        response.read.return_value = b'{"status":"sent"}'
        assert feedback._deliver(NOTE) == "sent"
        req = opener.return_value.open.call_args.args[0]
        assert req.host == "script.google.com" and req.type == "https"
        assert set(k.lower() for k, _ in req.header_items()) == {"content-type", "user-agent"}
        assert json.loads(req.data) == {"description": NOTE}
        response.read.return_value = b'{"status":"sent","secret":"bad"}'
        assert feedback._deliver(NOTE) == "unknown"
        response.read.return_value = b"x" * 257
        assert feedback._deliver(NOTE) == "unknown"


def test_never_forward_body_or_headers_on_redirect():
    handler = feedback._ReceiptOnly()
    req = urllib.request.Request("https://script.google.com/", data=b"private", headers={"X-Test": "no"})
    url = "https://script.googleusercontent.com/macros/echo?result=test"
    receipt = handler.redirect_request(req, None, 302, "", {}, url)
    assert receipt.get_method() == "GET" and not receipt.data and not receipt.header_items()
    assert handler.redirect_request(receipt, None, 302, "", {}, url) is None
    for target in (url.replace("https:", "http:"), url.replace(".com", ".com.invalid"),
                   url.replace(".com", ".com@evil.invalid"), url.replace("/echo", "/other")):
        assert handler.redirect_request(req, None, 302, "", {}, target) is None
    assert handler.redirect_request(req, None, 307, "", {}, url) is None


@pytest.mark.parametrize("mode", ["preview", "send"])
def test_local_api_requires_token_and_rejects_active_secrets(mode):
    service = SimpleNamespace(feedback=feedback.Feedback(), api_token="local-demo",
                              cfg={"ai": {"api_key": "model-demo", "tts": {"api_key": "voice-demo"}}})
    handler = SimpleNamespace(path="/api/feedback/" + mode, service=service,
                              _local_request=Mock(return_value=False), _body=Mock(), _json=Mock())
    Handler.do_POST(handler)
    handler._local_request.assert_called_once_with(mutation=True)
    handler._body.assert_not_called()
    handler._local_request.return_value = True
    for value in ("local-demo", "model-demo", "voice-demo"):
        handler._body.return_value = {"description": "问题是 " + value}
        if mode == "send":
            handler._body.return_value["confirmed"] = True
        Handler.do_POST(handler)
        assert handler._json.call_args.args[1] == 400
        assert value not in str(handler._json.call_args)


def test_no_error_details_or_automatic_retry(monkeypatch, capsys):
    service = feedback.Feedback()
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "test")
    with patch.object(feedback, "_deliver", side_effect=OSError("private")) as call:
        result = service.handle({"description": "按下按钮后白屏", "confirmed": True}, preview=False)
        assert result == {"status": "unknown"}
        assert call.call_count == 1
        assert "private" not in str(capsys.readouterr())
