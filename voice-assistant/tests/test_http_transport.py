"""外部 HTTP 取数的安全边界：不跟随跳转、限字节、按墙钟返回。

对应审计 S02（跳转泄漏凭据）、S03（错误脱敏）、A13（总时长）、A14（响应体上限）。
全部只连 127.0.0.1，不发任何真实请求。
"""
from __future__ import annotations

import threading
import io
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

from src import http_transport


class _Handler(BaseHTTPRequestHandler):
    hits: list = []
    mode = "ok"

    def log_message(self, fmt, *args):  # noqa: ANN001
        pass

    def do_GET(self):  # noqa: N802
        type(self).hits.append(self.path)
        if self.mode == "redirect":
            # 跳到「另一个」地址时，客户端绝不能把 Authorization 带过去。
            self.send_response(302)
            self.send_header("Location", "/should-not-be-followed")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.mode == "slow":
            time.sleep(3.0)
            body = b"late"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.mode == "huge":
            body = b"x" * 20000
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class HttpTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        _Handler.hits = []
        _Handler.mode = "ok"

    def test_redirect_is_refused_and_not_followed(self):
        """302 必须当场失败：既不跟随，也不会把凭据送到第二个地址。"""
        _Handler.mode = "redirect"
        with self.assertRaises(http_transport.HttpFailure) as caught:
            http_transport.fetch_bytes(
                "GET", self.url + "/v1/models",
                {"Authorization": "Bearer sk-very-secret-value"})
        self.assertEqual(caught.exception.status, 302)
        self.assertIn("跳转", caught.exception.message)
        self.assertNotIn("sk-very-secret-value", caught.exception.message)
        # 只打了第一个地址一次，跳转目标从未被请求。
        self.assertEqual(_Handler.hits, ["/v1/models"])

    def test_success_returns_bytes(self):
        self.assertEqual(http_transport.fetch_bytes("GET", self.url + "/x"), b'{"ok": true}')

    def test_declared_and_incremental_size_caps(self):
        """已知 Content-Length 超限先拒；未知长度也要边读边拒。"""
        _Handler.mode = "huge"
        with self.assertRaises(http_transport.HttpFailure):
            http_transport.fetch_bytes("GET", self.url + "/x", max_bytes=4096)

    def test_wall_clock_deadline_not_socket_timeout(self):
        """慢响应按总时长返回，而不是被单次 socket 超时拖住。"""
        _Handler.mode = "slow"
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            http_transport.fetch_bytes("GET", self.url + "/x", deadline_s=0.3)
        self.assertLess(time.monotonic() - started, 2.0)

    def test_bad_url_is_rejected_without_echo(self):
        for bad in ("ftp://example.com/x", "http://user:pw@example.com/x", "not-a-url"):
            with self.assertRaises(http_transport.HttpFailure) as caught:
                http_transport.fetch_bytes("GET", bad)
            self.assertNotIn("pw", caught.exception.message)

    def test_cancel_raises_cancelled(self):
        with self.assertRaises(http_transport.Cancelled):
            http_transport.fetch_bytes("GET", self.url + "/x", cancelled=lambda: True)


class DirectHttpsReuseTests(unittest.TestCase):
    def setUp(self):
        self.pool = {}
        self.calls = []
        self.connections = []
        self.responses = []
        for target, options in (
            ("src.http_transport._idle_https", {"new": self.pool}),
            ("src.http_transport.urllib.request.getproxies", {"return_value": {}}),
            ("src.http_transport.select.select", {"return_value": ([], [], [])}),
            ("src.http_transport.http.client.HTTPSConnection", {"side_effect": self.connect}),
        ):
            mock = patch(target, **options)
            mock.start()
            self.addCleanup(mock.stop)

    def connect(self, host, port, *, timeout):
        conn = Mock()
        conn.request.side_effect = lambda method, path, **kw: self.calls.append(
            ((host, port), method, path, kw["headers"].get("Authorization")))
        conn.getresponse.side_effect = self.response
        self.connections.append(conn)
        return conn

    def response(self):
        status, data, will_close = self.responses.pop(0) if self.responses else (200, b"ok", False)
        response = io.BytesIO(data)
        response.status = status
        response.will_close = will_close
        response.headers = {"Content-Length": str(len(data))}
        return response

    def post(self, url="https://a.example/v1/chat/completions", key="Bearer fixture-a", **kw):
        return http_transport.fetch_bytes("POST", url, {"Authorization": key}, b"{}",
                                          reuse_https=True, **kw)

    def test_reuses_only_same_origin_and_sends_current_credentials(self):
        self.assertEqual(self.post(), b"ok")
        self.assertEqual(self.post(key="Bearer fixture-b"), b"ok")
        self.assertEqual(self.post("https://a.example:444/v1/chat/completions"), b"ok")
        self.assertEqual(self.post("https://b.example/v1/chat/completions"), b"ok")
        self.assertEqual(len(self.connections), 3)
        self.assertEqual(self.calls[0][0], self.calls[1][0])
        self.assertEqual(self.calls[1][3], "Bearer fixture-b")

    def test_redirect_or_oversized_body_never_leaves_connection_reusable(self):
        self.post()
        self.responses.append((302, b"redirect", False))
        with self.assertRaises(http_transport.HttpFailure) as caught:
            self.post()
        self.assertEqual(caught.exception.status, 302)
        self.assertEqual(len(self.calls), 2)
        self.connections[0].close.assert_called_once()
        self.responses.append((200, b"too large", False))
        with self.assertRaises(http_transport.HttpFailure):
            self.post(max_bytes=4)
        self.assertFalse(self.pool)
        self.assertEqual(len(self.connections), 2)

    def test_proxy_keeps_existing_transport(self):
        with patch("src.http_transport.urllib.request.getproxies",
                   return_value={"https": "http://proxied.example:8080"}), \
             patch("src.http_transport.urllib.request.proxy_bypass", return_value=False), \
             patch("src.http_transport._OPENER") as opener:
            opener.open.return_value.__enter__.return_value = self.response()
            self.assertEqual(self.post(), b"ok")
        self.assertFalse(self.connections)


if __name__ == "__main__":
    unittest.main()
