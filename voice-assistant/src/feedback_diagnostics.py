"""手动反馈用的本机统计。只输出固定事件和次数档位，不截取或拼接日志原文。"""
from __future__ import annotations

from collections import Counter, deque
import json
import os
import pathlib
import stat
import threading


_EMPTY = "无可用记录"
_TAIL_BYTES = 64 * 1024
_MAX_LINE = 8192
_WAIT = 0.4
_GATE = threading.Lock()

# 顺序固定，不使用日志提供的标签。即使所有类别同时出现也能完整展示各档。
_EVENTS = (
    "恢复中止", "窗口重建", "窗口重载", "窗口无响应", "悬浮窗异常", "运行异常",
    "收音异常", "语音截断", "识别分歧", "语音未识别", "识别偏慢", "播报异常",
    "模型回退", "模型异常", "模型拒答", "回答取消", "本地未答", "已答复",
)


def _linked(info) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _tail(path: pathlib.Path):
    try:
        info = path.lstat()
        if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))
        try:
            opened = os.fstat(fd)
            if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                return
            start = max(0, opened.st_size - _TAIL_BYTES)
            os.lseek(fd, start, os.SEEK_SET)
            data = os.read(fd, _TAIL_BYTES)
        finally:
            os.close(fd)
    except OSError:
        return
    if start:
        data = data.partition(b"\n")[2]  # 不解析被截掉开头的行
    if data.endswith(b"\n"):
        data = data[:-1]
    for line in data.rsplit(b"\n", 128)[-128:]:
        if len(line) <= _MAX_LINE:
            try:
                yield line.rstrip(b"\r").decode("utf-8")
            except UnicodeDecodeError:
                continue


def _runtime(line: str) -> str | None:
    if line.startswith(("[WebView2] iRacing 小小领航员 ", "[WebView2] Overlay ")):
        if line.endswith(" 连续恢复失败，停止自动重试"):
            return "恢复中止"
        if line.endswith(("，重建控件", "，重新加载")):
            if line.startswith("[WebView2] Overlay "):
                return "悬浮窗异常"
            if "RenderProcessUnresponsive" in line or "超时，" in line:
                return "窗口无响应"
            return "窗口重建" if line.endswith("，重建控件") else "窗口重载"
    if line.startswith(("⚠ Overlay 初始化失败：", "⚠ Overlay 窗口创建返回空")):
        return "悬浮窗异常"
    if line == "Traceback (most recent call last):":
        return "运行异常"
    if line.startswith(("✗ PTT 处理失败：", "PTT 监听：未启动（")):
        return "收音异常"
    if line.startswith(("  ⚠ 语音合成初始化失败：", "  ⚠ 语音合成播报跳过：")):
        return "播报异常"
    if line.startswith(("  ⚠ AI 初始化失败：", "AI 问答失败，请检查模型设置后重试")):
        return "模型异常"
    return None


def _answer(line: str) -> str | None:
    try:
        row = json.loads(line)
    except (ValueError, OverflowError, RecursionError):
        return None
    if not isinstance(row, dict) or type(row.get("ok")) is not bool:
        return None
    layer = row.get("layer")
    if not isinstance(layer, str):
        return None
    if layer == "car_control":
        reason = row.get("reason")
        if reason == "录音首尾可能被截断，进站指令未执行。按下稍等再说，整句说完再松开。":
            return "语音截断"
        if reason == "两次语音识别的进站操作不一致，未执行。请完整重说一次。":
            return "识别分歧"
        return None
    voice = row.get("source") in ("voice", "ptt", "analysis")
    if layer == "refuse" and voice and row.get("q") == "":
        return "语音未识别"
    if layer == "ai_cancelled":
        return "回答取消"
    if layer in ("ai_error", "ai_busy"):
        return "模型异常"
    if layer == "ai_unconfigured":
        return "本地未答"
    if layer == "ai_refused":
        reason = row.get("reason")
        if isinstance(reason, str) and reason.startswith(("模型调用失败：", "模型连续超时", "模型返回格式异常：")):
            return "模型异常"
        return "模型拒答"
    if layer not in ("local_info", "local_fuel", "local_lap", "local_neighbor",
                     "local_race", "ai_model", "ai_learn", "refuse"):
        return None
    if row.get("ai_fallback") is True:
        return "模型回退"
    if not row["ok"]:
        return "本地未答"
    if voice and type(row.get("asr_ms")) is int and row["asr_ms"] >= 1000:
        return "识别偏慢"
    return "已答复"


def _bucket(n: int) -> str:
    return "一次" if n == 1 else "少量" if n <= 4 else "多次" if n <= 12 else "频繁"


def _summarize(directory: pathlib.Path) -> str:
    if directory.anchor.startswith(("\\\\", "//")) or ".." in directory.parts:
        return _EMPTY
    directory = directory.absolute()
    for part in (*reversed(directory.parents), directory):
        info = part.lstat()
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            return _EMPTY
    counts = Counter()
    recent = deque(maxlen=3)
    for line in _tail(directory / "app.log"):
        if event := _runtime(line):
            counts[event] += 1
    # engine._log 已将 intent_miss.jsonl 的事件同步写入 qa.jsonl。
    for line in _tail(directory / "qa.jsonl"):
        if event := _answer(line):
            counts[event] += 1
            recent.append(event)
    result = "，".join(label + _bucket(counts[label]) for label in _EVENTS if counts[label])
    if len(recent) >= 2:
        suffix = "。最近问答为" + "、".join(recent)
        if len(result + suffix) <= 130:
            result += suffix
    return result or _EMPTY


def summarize(log_dir: pathlib.Path) -> str:
    """仅允许应用内传入日志目录。磁盘阻塞时预览有界返回，后台最多一个读取任务。"""
    if not isinstance(log_dir, pathlib.Path) or not _GATE.acquire(blocking=False):
        return _EMPTY
    result = _EMPTY

    def read():
        nonlocal result
        try:
            result = _summarize(log_dir)
        except Exception:
            pass  # 读取失败也不输出异常，防止暴露路径或正文。
        finally:
            _GATE.release()

    try:
        worker = threading.Thread(target=read, name="feedback-summary", daemon=True)
        worker.start()
    except RuntimeError:
        _GATE.release()
        return _EMPTY
    worker.join(_WAIT)
    return result if not worker.is_alive() else _EMPTY
