"""一个独立的只读查询。问法、遥测读数和口播分开，缺值文案不带数值槽。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .telemetry import Snapshot


@dataclass(frozen=True)
class Entry:
    key: str
    label: str
    read: Callable[[Snapshot], str | None]
    asks: str
    replies: str
    missing: str

    def templates(self, available: bool) -> tuple[str, ...]:
        return tuple((self.replies if available else self.missing).split("|"))
