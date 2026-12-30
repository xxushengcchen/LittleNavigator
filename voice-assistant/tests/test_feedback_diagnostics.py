"""合成日志检查。覆盖反馈摘要的来源、输出字典、读盘边界和失败降级。"""
import json
import os
from pathlib import Path
import re
import stat
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import feedback, feedback_diagnostics as diagnostics


_SECRET = "测试车手 DEMO@private.invalid https://host.invalid/secret 2026-12-30 C:\\Users\\name"
_MAIN = "[WebView2] iRacing 小小领航员 "
_APP = (
    _MAIN + "连续恢复失败，停止自动重试",
    _MAIN + "BrowserProcessExited，重建控件",
    _MAIN + "页面内容缺失，重新加载",
    _MAIN + "RenderProcessUnresponsive，重建控件",
    "[WebView2] Overlay RenderProcessExited，重新加载",
    "Traceback (most recent call last):",
    "✗ PTT 处理失败：" + _SECRET,
    "  ⚠ 语音合成播报跳过：" + _SECRET,
)
_QA = (
    dict(layer="car_control", ok=False, reason="录音首尾可能被截断，进站指令未执行。按下稍等再说，整句说完再松开。"),
    dict(layer="car_control", ok=False, reason="两次语音识别的进站操作不一致，未执行。请完整重说一次。"),
    dict(layer="refuse", ok=False, source="ptt", q=""),
    dict(layer="local_lap", ok=True, source="voice", asr_ms=2345),
    dict(layer="local_fuel", ok=True, ai_fallback=True),
    dict(layer="ai_refused", ok=False, reason="模型调用失败：" + _SECRET),
    dict(layer="ai_refused", ok=False),
    dict(layer="ai_cancelled", ok=False),
    dict(layer="ai_unconfigured", ok=False),
    dict(layer="ai_model", ok=True),
)


def _write(path, rows):
    path.write_text("\n".join(json.dumps({
        "q": _SECRET, "text": _SECRET, "reason": _SECRET, "asr_model": _SECRET,
        "ts": _SECRET, "review_id": _SECRET, "ai_latency_ms": 4154,
        "device": _SECRET, "ai_evidence": {"context": _SECRET}, **row
    }, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")


def test_every_category_can_fit_and_only_fixed_words_escape(tmp_path):
    (tmp_path / "app.log").write_text("\n".join(_APP) + "\n", encoding="utf-8")
    _write(tmp_path / "qa.jsonl", _QA)
    _write(tmp_path / "intent_miss.jsonl", _QA)
    result = diagnostics.summarize(tmp_path)
    assert result == (
        "恢复中止一次，窗口重建一次，窗口重载一次，窗口无响应一次，悬浮窗异常一次，运行异常一次，"
        "收音异常一次，语音截断一次，识别分歧一次，语音未识别一次，识别偏慢一次，播报异常一次，"
        "模型回退一次，模型异常一次，模型拒答一次，回答取消一次，本地未答一次，已答复一次")
    assert len(result.encode("utf-16-le")) <= 260
    assert re.fullmatch("[\u4e00-\u9fff，。、]+", result)
    assert feedback.validate(result)


@pytest.mark.parametrize(("n", "bucket"), [(1, "一次"), (2, "少量"), (4, "少量"),
                                            (5, "多次"), (12, "多次"), (13, "频繁")])
def test_buckets_and_recent_outcomes_never_include_user_fields(tmp_path, n, bucket):
    _write(tmp_path / "qa.jsonl", [_QA[4]] * n + [_QA[3], _QA[2]])
    result = diagnostics.summarize(tmp_path)
    assert result == ("语音未识别一次，识别偏慢一次，模型回退" + bucket
                      + "。最近问答为模型回退、识别偏慢、语音未识别")
    assert feedback.validate(result)


def test_unrelated_logs_and_untrusted_keys_are_ignored(tmp_path):
    (tmp_path / "app.log").write_text("🎙 听到：「" + _APP[1] + "」\n" + _SECRET, encoding="utf-8")
    (tmp_path / "anything.log").write_text(_APP[1], encoding="utf-8")
    _write(tmp_path / "intent_miss.jsonl", _QA)
    _write(tmp_path / "qa.jsonl", [dict(layer=_SECRET, ok=False), dict(layer=[_SECRET], ok=False),
                                   dict(layer="ai_model", ok="true"), dict(layer="car_control", ok=False)])
    assert diagnostics.summarize(tmp_path) == "无可用记录"
    assert diagnostics.summarize(tmp_path / "missing") == "无可用记录"
    assert diagnostics.summarize(tmp_path / "qa.jsonl") == "无可用记录"


def test_tail_bounds_and_corrupt_or_oversize_records(tmp_path, monkeypatch):
    marker = (_APP[1] + "\n").encode()
    (tmp_path / "app.log").write_bytes(marker + b"x" * 1000000 + marker + b"\xff\n" +
                                      b"Traceback (most recent call last):\n")
    (tmp_path / "qa.jsonl").write_bytes(
        b'{"layer":"ai_model","ok":true}\n' + b"{}\n" * 128 +
        b'{"layer":"ai_cancelled","ok":false,"q":"' + b"x" * 9000 + b'"}\n' +
        b"[" * 3400 + b"]" * 3400 + b"\n" +
        b'{"layer":"ai_error","ok":false}\n{"ok":')
    read = Mock(wraps=os.read)
    monkeypatch.setattr(os, "read", read)
    assert diagnostics.summarize(tmp_path) == "运行异常一次，模型异常一次"
    assert read.call_count == 2 and all(call.args[1] <= 65536 for call in read.call_args_list)


@pytest.mark.parametrize("part", ["file", "directory", "ancestor", "hardlink"])
def test_links_and_reparse_points_are_not_opened(tmp_path, monkeypatch, part):
    directory = tmp_path / "logs"
    directory.mkdir()
    file = directory / "qa.jsonl"
    _write(file, _QA)
    blocked = {"file": file, "directory": directory, "ancestor": tmp_path, "hardlink": file}[part]
    original = Path.lstat

    def attributes(path):
        if path == blocked:
            if part == "hardlink":
                return SimpleNamespace(st_mode=original(path).st_mode, st_nlink=2)
            return SimpleNamespace(st_mode=original(path).st_mode,
                                   st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return original(path)

    monkeypatch.setattr(Path, "lstat", attributes)
    opened = Mock(side_effect=AssertionError("unexpected file access"))
    monkeypatch.setattr(os, "open", opened)
    assert diagnostics.summarize(directory) == "无可用记录"
    opened.assert_not_called()


def test_replaced_files_are_skipped(tmp_path, monkeypatch):
    _write(tmp_path / "qa.jsonl", _QA)
    (tmp_path / "app.log").write_text(_APP[1], encoding="utf-8")
    monkeypatch.setattr(os.path, "samestat", lambda *_: False)
    read = Mock(side_effect=AssertionError("unexpected read"))
    monkeypatch.setattr(os, "read", read)
    assert diagnostics.summarize(tmp_path) == "无可用记录"
    read.assert_not_called()


def test_stuck_drive_does_not_queue_more_reads(tmp_path, monkeypatch):
    release = threading.Event()
    stuck = Mock(side_effect=lambda *_: release.wait(2))
    monkeypatch.setattr(diagnostics, "_summarize", stuck)
    monkeypatch.setattr(diagnostics, "_WAIT", .04)
    try:
        assert diagnostics.summarize(tmp_path) == "无可用记录"
        assert diagnostics.summarize(tmp_path) == "无可用记录"
    finally:
        release.set()
        assert diagnostics._GATE.acquire(timeout=1)
        diagnostics._GATE.release()
    stuck.assert_called_once_with(tmp_path)
