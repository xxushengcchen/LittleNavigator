"""文本规整工具：繁简转换、全半角统一、去标点空白与叠字收敛。

供 `query_class`、`command_match`、`ai_learn` 共用；原短语库与预录语音包匹配已移除。
"""
from __future__ import annotations

import re

from opencc import OpenCC

_CC = OpenCC("t2s")
_KEEP = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")


def normalize(text: str) -> str:
    """繁→简、去标点空白、全角转半角、英文小写。"""
    t = _CC.convert(text or "")
    t = t.replace("　", "")
    out = []
    for ch in t:
        if "\uff01" <= ch <= "\uff5e":          # 全角字符
            ch = chr(ord(ch) - 0xFEE0)
        out.append(ch)
    clean = _KEEP.sub("", "".join(out).lower())
    return re.sub(r"([\u4e00-\u9fff])\1+", r"\1", clean)  # 不吞掉 11、100 等数值。
