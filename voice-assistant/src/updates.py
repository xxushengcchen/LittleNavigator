"""用户手动检查正式版。只读取公开的发布信息，不下载或运行安装程序。"""
from __future__ import annotations

import http.client
import json
import re
import threading

from . import http_transport


_REPOSITORY = "xxushengcchen/LittleNavigator"
_LATEST = f"https://api.github.com/repos/{_REPOSITORY}/releases/latest"
_CHECKING = threading.Lock()
_NUMBER = r"(?:0|[1-9][0-9]*)"
_VERSION = re.compile(rf"{_NUMBER}\.{_NUMBER}\.{_NUMBER}")


def _valid_version(value: str) -> bool:
    return len(value) <= 64 and _VERSION.fullmatch(value) is not None


def _latest_release() -> dict:
    try:
        raw = http_transport.fetch_bytes(
            "GET", _LATEST,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "LittleNavigator"},
            deadline_s=8.0, max_bytes=http_transport.DEFAULT_JSON_LIMIT,
        )
    except http_transport.HttpFailure as exc:
        if exc.status in (403, 429):
            return {"ok": False, "error": "GitHub 暂时限制了访问，请稍后重试。"}
        if exc.status == 404:
            return {"ok": False, "error": "暂时找不到 GitHub 上的正式版，请稍后重试。"}
        return {"ok": False, "error": "暂时无法从 GitHub 获取版本信息，请稍后重试。"}
    except (OSError, http.client.HTTPException, ValueError) as exc:
        if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
            return {"ok": False, "error": "连接 GitHub 超时，请稍后重试。"}
        return {"ok": False, "error": "无法连接 GitHub，请检查网络后重试。"}

    try:
        release = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        release = None
    if (isinstance(release, dict) and release.get("draft") is False
            and release.get("prerelease") is False):
        tag = release.get("tag_name")
        if isinstance(tag, str) and tag.startswith("v") and _valid_version(tag[1:]):
            # 不使用响应中的外部地址，也不将发布正文转发到界面。
            return {"ok": True, "latest": tag[1:],
                    "url": f"https://github.com/{_REPOSITORY}/releases/tag/{tag}"}
    return {"ok": False, "error": "无法确认 GitHub 正式版的版本号，请到发布页查看。"}


def check_for_update(current_version: str) -> dict:
    """仅在用户点击检查更新时调用，多个窗口同时点击也只发出一次请求。"""
    current = current_version.removeprefix("v") if isinstance(current_version, str) else ""
    if not _valid_version(current) or current == "0.0.0":  # app_version 读取失败的占位值
        return {"ok": False, "error": "无法读取当前版本号，请检查安装目录中的 VERSION 文件。"}
    if not _CHECKING.acquire(blocking=False):
        return {"ok": False, "error": "正在检查更新，请稍候。"}
    try:
        result = _latest_release()
    finally:
        _CHECKING.release()
    if result["ok"]:
        newest = tuple(map(int, result["latest"].split(".")))
        result["current"] = current
        result["available"] = newest > tuple(map(int, current.split(".")))
    return result
