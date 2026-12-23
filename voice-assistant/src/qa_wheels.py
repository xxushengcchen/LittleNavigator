"""按轮位读取同一次进站检测数据。未指定检测时间时只说明限制。"""
from __future__ import annotations

from functools import partial
import re

from .qa_spec import Entry
from .qa_vehicle import _WHEELS, _decimal, _history


def _reading(name, metric, s):
    values = _history(s, metric)
    if values is None:
        return None
    return _decimal(values[name]) + "度" if metric == "temp" else _decimal(values[name] * 100) + "%"


def _entry(wheel, name, metric):
    if metric == "temp":
        label = "平均胎温"
        queries = ("胎温多少", "轮胎温度多少", "轮平均胎温多少度", "胎温几度", "轮胎有多热", "胎几度")
    else:
        label = "胎面最少还剩"
        queries = ("胎面还剩多少", "轮胎磨损多少", "轮胎还剩百分之多少", "胎面余量", "胎耗多少", "轮胎磨损情况")
    asks = (prefix + name + q for prefix in ("上次进站", "刚才进站测的", "上次检测的", "进站记录里", "上回进站")
            for q in queries)
    replies = ("上次进站，", "进站检测时，", "按上次检测，", "最近一次进站测得，", "进站记录显示，",
               "上回进站检测，", "轮胎检测时，", "按进站时的记录，")
    return Entry(f"wheel_{wheel.lower()}_{metric}", "进站检测" + name + ("平均胎温" if metric == "temp" else "胎面余量"),
                 partial(_reading, name, metric), "|".join(asks),
                 "|".join(prefix + name + label + "{v}。" for prefix in replies),
                 "没有同次进站的完整记录，暂时不能报" + name + ("胎温。" if metric == "temp" else "胎面余量。"))


ENTRIES = tuple(_entry(wheel, name, metric) for wheel, name in _WHEELS.items() for metric in ("temp", "wear"))
_NAMES = {name: wheel.lower() for wheel, name in _WHEELS.items()}
_WHEEL = re.compile(r"(左前|右前|左后|右后)(?:轮胎|轮|胎)?的?")
_STOP = re.compile(r"(?:(?:(?:上一次|上次|上回|刚才|最近一次|最后一次)?(?:进站|进维修区|停站|回站)|上一停)(?:检查|检测)?|"
                   r"(?:上一次|上次|上回|刚才|最近一次)(?:检测|检查))"
                   r"(?:时|的时候|我的|看|的|测得|测出来|量出来|测到|测|量下来|量|记录里|那会儿){0,4}")
_WEAR = re.compile(r"(?:胎面|胎皮|磨损|磨耗|胎耗|剩余胎面|剩余橡胶|余量|轮胎)?"
                   r"(?:的|余量|比例|情况|还有|还剩|剩下?|剩余|剩了|是|有|百分之|百分比|胎面|胎皮|磨了|几成|了|几|多少|怎么样|多厚){0,8}")
_TEMP = re.compile(r"(?:的|值|三(?:个)?点平均|平均|均温|温度|胎温|是|有|到|了|怎么样|情况|多少|几|度|多热|多高){1,9}")


def match(q):
    # 只解析单轮。站内检测与轮位的先后顺序不影响含义。
    q = re.sub(r"^(?:我车|我的|我这车|我|咱们|咱车)的?", "", q)
    live = re.match(r"(?:(?:现在|当前|实时|这会儿|目前)的?){1,2}", q)
    if live:
        q = q[live.end():]
    past = _STOP.match(q)
    if past:
        q = q[past.end():]
    thermal = bool(past and q.startswith("胎温"))
    if thermal:
        q = q[2:]
    if not (wheel := _WHEEL.match(q)):
        return None
    tail = q[wheel.end():]
    if extra := re.match(r"(?:(?:现在|当前|实时|这会儿|目前)的?){1,2}", tail):
        live = extra
        tail = tail[extra.end():]
    if not past and (past := _STOP.match(tail)):
        tail = tail[past.end():]
    if live and past:
        return None
    # “左前胎耗”中的“胎”可能已被轮位表达消耗。
    if tail.startswith(("面", "皮", "耗", "压", "温")) and not tail.startswith("温度"):
        tail = "胎" + tail
    if _TEMP.fullmatch(tail) and (thermal or re.search("温|度|多热", tail)):
        metric = "temp"
    elif not thermal and _WEAR.fullmatch(tail) and re.search("磨|胎面|胎皮|胎耗|余量|剩|几成|百分之", tail):
        metric = "wear"
    elif not past and re.fullmatch(r"(?:胎压|气压|压力)(?:是|有|多少|几|怎么样|情况)*", tail):
        metric = "pressure"
    else:
        return None
    if not past:
        return "live_tyre_" + metric
    return "wheel_" + _NAMES[wheel[1]] + "_" + metric


def follow_up(q, previous):
    if previous.startswith("wheel_") and (w := re.fullmatch(r"那?(左前|右前|左后|右后)(?:轮胎|轮|胎)?呢", q)):
        return "wheel_" + _NAMES[w[1]] + "_" + previous.rsplit("_", 1)[1]
