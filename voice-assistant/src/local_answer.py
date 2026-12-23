"""本地只读问答的通用返回值与遥测时效检查。"""
from dataclasses import dataclass
import time
from typing import Literal

from .telemetry import Snapshot


@dataclass(frozen=True)
class Answer:
    text: str
    status: Literal["answered", "clarify", "unavailable"] = "answered"


def snapshot_issue(s: Snapshot) -> Answer | None:
    if (not s.connected or type(s.t) not in (int, float)
            or not 0 <= s.t <= 1e11 or not 0 <= time.time() - s.t <= 2):
        return Answer("没收到最新遥测，请检查游戏连接。", "unavailable")
    if s.in_garage or s.is_on_track is False or s.on_track_player is False:
        return Answer("请先进入驾驶位，再查比赛数据。", "unavailable")
    return None
