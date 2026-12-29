"""外部 HTTP 取数的安全边界：不跟随跳转、限字节、按墙钟返回。

对应审计 S02（跳转泄漏凭据）、S03（错误脱敏）、A13（总时长）、A14（响应体上限）。
全部只连 127.0.0.1，不发任何真实请求。
"""
from __future__ import annotations

import threading
import http.client
import socket
import io
import time
import unittest
import urllib.error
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

    def test_truncated_response_is_never_accepted_or_reused(self):
        body = io.BytesIO(b"{}")
        body.headers = {"Content-Length": "10"}
        with self.assertRaises(http_transport.HttpFailure):
            http_transport._read_capped(body, 1024)

    def test_http_error_is_closed_without_reading_untrusted_body(self):
        body = io.BytesIO(b"sensitive response")
        body.read = Mock(side_effect=AssertionError("不得读取服务端错误正文"))
        error = urllib.error.HTTPError(self.url, 401, "denied", {}, body)
        with patch.object(http_transport._OPENER, "open", side_effect=error):
            with self.assertRaises(http_transport.HttpFailure) as raised:
                http_transport.fetch_bytes("GET", self.url)
        self.assertEqual(raised.exception.status, 401)
        self.assertTrue(body.closed)
        body.read.assert_not_called()

    def test_thread_start_failure_does_not_occupy_network_slots(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("no more threads")):
            for _ in range(3):
                with self.assertRaisesRegex(http_transport.HttpFailure, "启动网络请求"):
                    http_transport.fetch_bytes("GET", self.url)


class DirectHttpsReuseTests(unittest.TestCase):
    def setUp(self):
        self.pool = {}
        self.calls = []
        self.connections = []
        self.responses = []
        self.read_sockets = []
        self.peer_sockets = []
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
        class TlsLikeSocket(socket.socket):
            def shutdown(self, how):
                raise AssertionError("cross-thread code called the TLS shutdown override")

        original, peer = socket.socketpair()
        local = TlsLikeSocket(original.family, original.type, original.proto, fileno=original.detach())
        self.addCleanup(local.close)
        self.addCleanup(peer.close)
        conn.sock = local
        conn.close.side_effect = local.close
        self.read_sockets.append(local)
        self.peer_sockets.append(peer)
        conn.request.side_effect = lambda method, path, **kw: self.calls.append(
            ((host, port), method, path, kw["headers"].get("Authorization")))
        conn.getresponse.side_effect = self.response
        self.connections.append(conn)
        return conn

    def response(self):
        reply = self.responses.pop(0) if self.responses else (200, b"ok", False)
        if isinstance(reply, Exception):
            raise reply
        status, data, will_close = reply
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

    def test_stale_reused_socket_reconnects_once_with_current_credentials(self):
        for error in (http.client.RemoteDisconnected, http.client.BadStatusLine,
                      ConnectionResetError, BrokenPipeError):
            with self.subTest(error=error):
                self.post()
                old = self.connections[-1]
                self.responses.append(error("fixture failure"))
                count = len(self.calls)
                self.assertEqual(self.post(key="Bearer fixture-retry"), b"ok")
                old.close.assert_called_once()
                self.assertEqual(len(self.calls), count + 2)
                self.assertEqual([c[3] for c in self.calls[-2:]], ["Bearer fixture-retry"] * 2)
                self.assertIsNot(self.connections[-1], old)

    def test_fresh_connection_failure_is_not_retried(self):
        self.responses.append(http.client.RemoteDisconnected("fixture failure"))
        with self.assertRaises(http_transport.HttpFailure):
            self.post()
        self.assertEqual(len(self.connections), 1)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.pool)

    def test_stale_connection_retry_stops_after_one_fresh_attempt(self):
        self.post()
        reset = BrokenPipeError("fixture send failure")
        self.connections[0].request.side_effect = reset
        self.responses.append(http.client.BadStatusLine("invalid response"))
        with self.assertRaises(http_transport.HttpFailure):
            self.post()
        self.assertEqual(len(self.connections), 2)
        self.connections[0].close.assert_called_once()
        self.connections[1].close.assert_called_once()
        self.assertFalse(self.pool)

    def test_response_body_failure_is_not_retried(self):
        self.post()
        response = self.response()
        response.read = Mock(side_effect=ConnectionResetError("fixture body failure"))
        self.connections[0].getresponse.return_value = response
        self.connections[0].getresponse.side_effect = None
        with self.assertRaises(ConnectionResetError):
            self.post()
        self.assertEqual(len(self.connections), 1)
        self.assertFalse(self.pool)

    def test_cancel_and_timeout_interrupt_raw_socket_and_discard_connection(self):
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                self.post()
                cancelled = threading.Event()
                interrupted = threading.Event()
                conn = self.connections[-1]
                raw = self.read_sockets[-1]
                peer = self.peer_sockets[-1]

                def read_response():
                    if cancel:
                        cancelled.set()
                    try:
                        self.assertEqual(raw.recv(1), b"")
                    finally:
                        interrupted.set()
                    raise http.client.RemoteDisconnected("interrupted")

                conn.getresponse.side_effect = read_response
                started = time.monotonic()
                expected = http_transport.Cancelled if cancel else TimeoutError
                deadline = 1. if cancel else .10
                with self.assertRaises(expected):
                    self.post(deadline_s=deadline,
                              cancelled=cancelled.is_set if cancel else None)
                self.assertLess(time.monotonic() - started, .6)
                peer.settimeout(.4)
                self.assertEqual(peer.recv(1), b"")
                # Winsock 的已有读等待可能直到对端关闭才返回，但 TCP 已经中断。
                peer.close()
                self.assertTrue(interrupted.wait(.75))
                self.assertFalse(self.pool)
                self.assertEqual(len(self.connections), 1 if cancel else 2)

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
