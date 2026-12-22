"""更新检查只接触公开元数据。全部用本地替身，测试不连接 GitHub。"""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import threading
from unittest.mock import Mock
from urllib.error import URLError

import pytest

from src import http_transport, updates


def release(**overrides):
    payload = {"tag_name": "v1.9.6", "draft": False, "prerelease": False,
               "html_url": "https://other.invalid", "body": "<a>外部正文</a>"}
    return json.dumps({**payload, **overrides}).encode()


@pytest.fixture
def fetch(monkeypatch):
    request = Mock(return_value=release())
    monkeypatch.setattr(http_transport, "fetch_bytes", request)
    return request


@pytest.mark.parametrize("current,latest,available", [
    ("1.9.5", "1.9.5", False),
    ("1.9.5", "1.9.6", True),
    ("1.9.5", "1.9.10", True),
    ("1.9.5", "1.10.0", True),
    ("1.10.0", "1.9.99", False),
    ("v1.9.5", "2.0.0", True),
    ("1.9.5", "1.9.0", False),
])
def test_numeric_comparison_and_fixed_release_destination(fetch, current, latest, available):
    fetch.return_value = release(tag_name="v" + latest)
    assert updates.check_for_update(current) == {
        "ok": True, "current": current.removeprefix("v"), "latest": latest, "available": available,
        "url": f"https://github.com/xxushengcchen/LittleNavigator/releases/tag/v{latest}",
    }
    fetch.assert_called_once_with(
        "GET", "https://api.github.com/repos/xxushengcchen/LittleNavigator/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "LittleNavigator"},
        deadline_s=8.0, max_bytes=http_transport.DEFAULT_JSON_LIMIT,
    )


@pytest.mark.parametrize("version", [None, "", "0.0.0", "1.9", "1.9.5-rc1", "1.9.05"])
def test_local_version_missing_or_unsupported_never_calls_network(fetch, version):
    result = updates.check_for_update(version)
    assert result["ok"] is False and "当前版本" in result["error"]
    fetch.assert_not_called()


@pytest.mark.parametrize("body", [
    release(prerelease=True), release(draft=True), release(draft="false"),
    release(tag_name=None), release(tag_name="1.9.6"), release(tag_name="v1.9.6-beta"),
    release(tag_name="v1.9.6#other"), release(tag_name="v1.9.6/../foo"),
    release(tag_name="v1.9.06"), release(tag_name="v1.９.６"),
    release(tag_name="v" + "2" * 5000 + ".1.0"),
    b'{"tag_name": "v1.9.6"}', b"[]", b"null", b"\xff", b"<html>", b"[" * 2000,
])
def test_unconfirmed_release_does_not_show_success_or_offer_link(fetch, body):
    fetch.return_value = body
    result = updates.check_for_update("1.9.5")
    assert result["ok"] is False and "正式版" in result["error"]
    assert set(result) == {"ok", "error"}


@pytest.mark.parametrize("error,expected", [
    (TimeoutError(), "超时"), (URLError(TimeoutError()), "超时"),
    (URLError("private"), "网络"), (http.client.IncompleteRead(b"private"), "网络"),
    (http_transport.HttpFailure(302, "private"), "稍后"),
    (http_transport.HttpFailure(403, "private"), "限制"),
    (http_transport.HttpFailure(429, "private"), "限制"),
    (http_transport.HttpFailure(404, "private"), "找不到"),
    (http_transport.HttpFailure(503, "private"), "稍后"),
    (http_transport.HttpFailure(None, "private"), "稍后"),
])
def test_network_error_is_readable_and_retryable(fetch, error, expected):
    fetch.side_effect = [error, release()]
    result = updates.check_for_update("1.9.5")
    assert result["ok"] is False and expected in result["error"]
    assert "private" not in result["error"]
    assert updates.check_for_update("1.9.5")["available"] is True


def test_concurrent_clicks_do_not_issue_more_requests(fetch):
    started, resume = threading.Event(), threading.Event()

    def blocking_request(*args, **kwargs):
        started.set()
        assert resume.wait(5)
        return release()

    fetch.side_effect = blocking_request
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(updates.check_for_update, "1.9.5")
        try:
            assert started.wait(5)
            busy = updates.check_for_update("1.9.5")
            assert busy["ok"] is False and "正在检查" in busy["error"]
            fetch.assert_called_once()
        finally:
            resume.set()
        assert first.result(timeout=5)["available"] is True
