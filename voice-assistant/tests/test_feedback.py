"""Real logs and identifiers never leave the computer. All deliveries here are fakes."""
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
    "", None, 4, ["内容"], "白屏", "字" * 451, "内容\ud800无效", "窗口\u200b变白",
    "回信给 name＠mail。invalid", r"路径为 C:\Users\QA", "请看 https://example.invalid",
    "联系我一下", "电话 １５８ ００００ ６６６６", "示例一二三四五六七", "微信是abc",
    "邮箱:小明", "我叫测试", "账号＝user", "看日志 /home/test", "密码:测试",
    "请查 192.168.1.1", "测试 Bearer abc", "错误 sk-123", "a" * 21, "记录 12-34-56-78",
    "不小心贴了 q a - 4 2", "文件在 \\\\Share", "访问 www.test.invalid", "异常\nToken:abc",
    "微信号是abcdefgh", "联系 abc (at) example。com", "住址为这里", "🔊" * 226,
])
def test_reject_private_and_invalid_text_before_delivery(value, monkeypatch):
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "test")
    service = feedback.Feedback()
    with patch.object(feedback, "_deliver") as call:
        for preview in (False, True):
            body = {"description": value}
            if not preview:
                body.update(confirmed=True, preview_id="fake")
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
        body = {"description": clean, "confirmed": True, "preview_id": checked["preview_id"]}
        assert service.handle(body, preview=False)["status"] == "offline"
        monkeypatch.setattr(feedback, "_DEPLOYMENT", "test")
        checked = service.handle({"description": NOTE}, preview=True)
        assert checked["available"]
        body["preview_id"] = checked["preview_id"]
        for change in ({"confirmed": 1}, {"confirmed": "true"}, {"confirmed": False},
                       {"description": clean + " "}, {"recipient": "other"}, {"logs": []},
                       {"diagnostics": "附加内容"}, {"recording": "test"}, {"settings": {}},
                       {"url": "https://example.invalid"}):
            with pytest.raises(ValueError):
                service.handle({**body, **change}, preview=False)
        call.assert_not_called()
        with ThreadPoolExecutor(max_workers=16) as pool:
            statuses = list(pool.map(lambda _: service.handle(body, preview=False)["status"], range(100)))
        assert statuses.count("sent") == 1 and statuses.count("expired") == 99
        call.assert_called_once_with(clean + "\n\n" + checked["diagnostics"])
        body["preview_id"] = service.handle({"description": NOTE}, preview=True)["preview_id"]
        assert service.handle(body, preview=False)["status"] == "busy"
        assert call.call_count == 1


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
            handler._body.return_value.update(confirmed=True, preview_id="test")
        Handler.do_POST(handler)
        assert handler._json.call_args.args[1] == 400
        assert value not in str(handler._json.call_args)


def test_no_error_details_or_automatic_retry(monkeypatch, capsys):
    service = feedback.Feedback()
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "test")
    with patch.object(feedback, "_deliver", side_effect=OSError("private")) as call:
        checked = service.handle({"description": "按下按钮后白屏"}, preview=True)
        result = service.handle({"description": checked["description"], "confirmed": True,
                                 "preview_id": checked["preview_id"]}, preview=False)
        assert result == {"status": "unknown"}
        assert call.call_count == 1
        assert "private" not in str(capsys.readouterr())


def test_log_snapshot_review_and_wire_privacy(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "fixture")
    service = feedback.Feedback(tmp_path, "2.1.1")
    (tmp_path / "app.log").write_text("✗ PTT 处理失败：private device\n", encoding="utf-8")
    row = {"layer": "local_fuel", "ok": True, "ai_fallback": True,
           "q": "private name", "text": "private@example.invalid", "telemetry": {"fuel": 54321}}
    (tmp_path / "qa.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    with patch.object(urllib.request, "build_opener") as opener:
        checked = service.handle({"description": NOTE}, preview=True)
        opener.assert_not_called()
        assert checked["diagnostics"] == "日志摘要 v2.1.1\n收音异常一次,模型回退一次"
        (tmp_path / "app.log").write_text("Traceback (most recent call last):\n", encoding="utf-8")
        assert NOTE not in repr(vars(service))
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/json"
        response.read.return_value = b'{"status":"sent"}'
        body = {"description": checked["description"], "confirmed": True, "preview_id": checked["preview_id"]}
        for change in ({"description": "别的问题"}, {"preview_id": "fake"}):
            assert service.handle({**body, **change}, preview=False) == {"status": "expired"}
        opener.assert_not_called()
        assert service.handle(body, preview=False) == {"status": "sent"}
        request = opener.return_value.open.call_args.args[0]
        assert json.loads(request.data) == {"description": checked["description"] + "\n\n" + checked["diagnostics"]}
        assert checked["preview_id"].encode() not in request.data
        assert not any(s in request.data for s in [b"private", b"54321", b"@", b"Traceback"])


def test_previews_expire_and_are_replaced(monkeypatch):
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "fixture")
    service = feedback.Feedback()
    with patch.object(feedback, "_deliver") as send, patch.object(feedback.time, "monotonic", return_value=1) as clock:
        first, second = [service.handle({"description": NOTE}, preview=True) for _ in range(2)]
        assert first["preview_id"] != second["preview_id"]
        body = {"description": first["description"], "confirmed": True, "preview_id": first["preview_id"]}
        assert service.handle(body, preview=False) == {"status": "expired"}
        clock.return_value = 301
        body["preview_id"] = second["preview_id"]
        assert service.handle(body, preview=False) == {"status": "expired"}
        send.assert_not_called()


def test_summary_cannot_overflow_or_expose_free_form_version(monkeypatch):
    monkeypatch.setattr(feedback, "_DEPLOYMENT", "fixture")
    with patch.object(feedback.feedback_diagnostics, "summarize", return_value="窗" * 130), \
         patch.object(feedback, "_deliver", return_value="sent") as send:
        service = feedback.Feedback(version="12.12.12")
        checked = service.handle({"description": "事" * 450}, preview=True)
        result = service.handle({"description": checked["description"], "confirmed": True,
                                 "preview_id": checked["preview_id"]}, preview=False)
        assert result["status"] == "sent"
        assert len(send.call_args.args[0].encode("utf-16-le")) <= 1200
    with patch.object(feedback.feedback_diagnostics, "summarize", return_value="private@example.invalid"):
        result = feedback.Feedback(version="username").handle({"description": NOTE}, preview=True)
        assert result["diagnostics"] == "日志摘要 v未知\n无可用记录"
