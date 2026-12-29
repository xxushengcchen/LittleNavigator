"""只读燃油问答。规则只决定查什么，答案只来自本次遥测。"""
from __future__ import annotations

import math
import re
from statistics import median
from typing import NamedTuple

from .local_answer import Answer, snapshot_issue
from .phrase_match import normalize
from .telemetry import Snapshot


# 预留半圈作为提醒阈值，不从实际续航扣除，不把余量小误报成无法完赛。
RESERVE_LAPS = 0.5
# 只消除浮点除法在整圈和半圈边界的尾差，不使用展示值作判断。
_LAP_EPS = 1e-10
# 仅对包含短暂越界的估算生效。两圈相互校验，避免一次明显慢圈或滑行造成假余量。
_MAX_TIME_RATIO = 1.05
_MAX_BURN_RATIO = 1.10
LABELS = {
    "level": "剩余油量", "burn": "单圈油耗", "range": "燃油续航",
    "finish": "完赛油量", "save": "省油判断", "clarify": "确认燃油问题",
}

# 无法使用本车当前数据回答的对象、时段、单位和假设。宁可漏掉一句，也不替换问题。
_OUTSIDE = re.compile(
    r"前车|后车|前[面边]|后[面边](?!这?几圈)|前[十五三]|对手|队友|别人|别的车|他|她|那[辆台]|对方|头车|"
    r"隔壁|安全车|领跑|领先|落后|差距|第[一二三四五六七八九十]|[前后].{0,3}[位名辆台车]|"
    r"加油|加满|补油|添油|进站|停站|维修|进坑|黑框|换胎|轮胎|取消|设置|勾选|清空|指令|"
    r"油门|油温|油压|机油|变速箱|齿轮油|润滑油|制动油|刹车油|油价|油路|漏油|油泵|油表灯|"
    r"容量|空间|能装|能加|可加|装满|满油|满箱|瞬[间时]|即时|实时油耗|刹车液|冷却液|电池|电量|"
    r"赛段|弯道|排位|练习赛|黄旗|安全车|初始|最初|原来|发车|车手交换|模拟一下|"
    r"升力|公斤|千克|kg|加仑|gallon|磅|毫升|时速|油耗率|公里|英里|分钟|小时|多久|时间|秒|百分|几成|比例|几分之|"
    r"上[一两]?圈|刚才(?!补完)|上次|过去|这[一]?圈(?!下来|开始)|本圈|上一场|起步时|出站时|出发时|"
    r"开赛|带了|跑掉多少|总共用了|进站前|(?<!报)下圈|下一圈|下一站|刚刚|前一圈|那圈|比.{0,6}圈|"
    r"如果|假如|假设|要是|为什么|为啥|怎么开|怎么省|怎样省|如何省|省多少|省几|省下|差多少|差几|"
    r"趋势|变化|对比|相比|比较|正常吗|正不正常|高不高|低不低|偏高|偏低|报警|建议加|再加|需要加|要加|还得用|"
    r"没问|别|禁止|不(?:想|用|要|必)(?:再)?(?:提醒|回答|报|说|告诉|问|管|查)|不省|不节|不算|不问|不是问|"
    r"并且|以及|同时|顺便|或者|[0-9]|油量和|油耗和|还有多少油.*几圈|几圈.*还剩多少油")
_QUANTITY = re.compile(r"多少|几(?:个)?(?:公?升|生)|多大|升数|余量|读数|几多")
_PER_LAP = re.compile(r"每(?:一|个)?圈|单圈|一圈|圈均|平均|圈耗")
_SPAN = re.compile(r"(?:几|多少)(?:个)?圈|圈数")
_FINISH = re.compile(r"完赛|终点|方格旗|格子旗|全程|最后|结束|跑完(?!一圈)|开完|撑完|冲线|[跑开撑]到底|到头|"
                     r"完场|收旗|收车|终场|剩下的?比赛|剩下的?圈数|全跑下来")
_SAVING = re.compile(
    r"省(?:着|一点|点|些|一?下|着点|一点儿)?(?:汽|燃|用)?油|节(?:约|省)?(?:点|一点)?(?:燃|用)?油|"
    r"控油|油.{0,6}省|省着.{0,3}(?:开|用)|省[吗么不].?油|"
    r"(?:控制?|降低|减少|少烧|少用).{0,4}(?:耗油|油耗|油)|油耗.{0,4}(?:控|降|压)|油.{0,3}悠着")
_REQUEST = re.compile(r"要|需|得|该|用不用|是否|有必要|应该|能否|吗|么|不$|是不是|还用|建议|开始")
_DISTRACTOR = re.compile(r"[二两三四五六七八九十百](?:个)?(?:圈|升)|一升|一圈后|再跑一圈")
_CLARIFY = re.compile(r"够|怎么样|情况|状态|咋样|行不行|还好|还行|如何|可以吗|问题|这边|方面|还能|"
                      r"回报|说下|说说|看[看下]|瞅|报一下|想问|问下|撑得住|顶得住|油呢")
_HOMOPHONES = (("剩余有量", "剩余油量"), ("油好多少", "油耗多少"), ("几生油", "几升油"),
               ("每圈有耗", "每圈油耗"), ("每圈油号", "每圈油耗"), ("箱由", "箱油"),
               ("省由", "省油"), ("完塞", "完赛"))


def candidate(text: str) -> str | None:
    """规则和离线评测共享边界。改车识别始终使用原文，不使用这里的规整结果。"""
    if "%" in text or "％" in text:
        return None
    q = normalize(text).replace("燃料", "燃油")
    if not q or len(q) > 64:
        return None
    for old, new in _HOMOPHONES:
        q = q.replace(old, new)
    # 只接受完整的剩油量问句，不把邮件、其他车辆或调油口令当作本车油量。
    if re.fullmatch(r"(?:我的?|现在|目前)?(?:邮箱|油箱)里?(?:还剩|剩下|还有)(?:几|多少)(?:升|生|声|身)油?[啊呢]?", q):
        return "油箱还剩几升油"
    if _OUTSIDE.search(q) or _DISTRACTOR.search(q) or q.count("多少") > 1:
        return None
    if "油" in q or "续航" in q:
        return q
    if "升" in q and (_PER_LAP.search(q) or re.fullmatch(
            r"(?:我|我们|现在|车里|车上|目前)*(?:还剩|还有|剩下)(?:几|多少)公?升[了啊呢]?", q)):
        return q
    if re.search(r"还(?:能|可以)再?(?:跑|撑|坚持|开)(?:几|多少)圈", q):
        return q
    return None


def match(text: str) -> str | None:
    q = candidate(text)
    if not q:
        return None
    # 先判断目标，不能把“按每圈油耗还能跑几圈”当成在问油耗。
    span, finish, save = _SPAN.search(q), _FINISH.search(q), _SAVING.search(q)
    quantity = _QUANTITY.search(q)
    if "还是" in q and not (save and ("放开跑" in q or "正常跑" in q)):
        return None
    if save:
        if quantity or "怎么" in q or "如何" in q or "能省" in q:
            return None
        if _REQUEST.search(q) or q in ("省油", "节油"):
            return "save"
        return None
    if span and "剩下的圈数" not in q:
        if ("升" in q and "折合" not in q) or "比赛还剩" in q:
            return None
        if "油" not in q and "续航" not in q:
            return "clarify"
        if finish and "跑完几圈" not in q and "跑完多少圈" not in q:
            return None
        return "range"
    if finish:
        if quantity or "升" in q or "该怎么" in q:
            return None
        if re.search(r"能|够|可|撑|支持|足|行吗|行不行|得完|得到|顶到|坚持|把握|还有油|没油|差油|缺油|断油|[用烧耗]光", q):
            return "finish"
        return "clarify"
    if "续航" in q:
        return "range"
    if _PER_LAP.search(q) or "油耗" in q or "耗油" in q:
        if "剩" in q or "余油" in q:
            return None
        if quantity or (_PER_LAP.search(q) and re.search(r"耗|用油|烧油|几个油", q)):
            return "burn"
        return "clarify"
    if quantity:
        if re.search(r"需要|还需|缺|耗|烧|应|设置|加|用掉|用了|消耗|省|够用|准备|最多|最少|带多少", q):
            return None
        return "level"
    if re.search(r"剩油|剩余油|余油|油量|剩下的油", q) and "够" not in q:
        return "level"
    if _CLARIFY.search(q) or re.fullmatch(r"(?:我的?|现在|目前|这箱)?(?:燃油|油|油箱)[呢啊嘛]?", q):
        return "clarify"
    return None


def _valid(value, limit: float) -> bool:
    return type(value) in (int, float) and 0 <= value <= limit and math.isfinite(value)


def _remaining_distance(s: Snapshot) -> tuple[float, float] | None:
    """返回目标距离的下界、上界。剩余圈数和本人圈数不一致时不擅自扣除圈内进度。"""
    remaining = s.laps_remain
    if (type(remaining) is not int or not 0 < remaining <= 9999
            or s.session_type not in (None, "race")
            or s.session_state in (5, 6) or "checkered" in s.flags
            or (s.total_laps is not None and
                (type(s.total_laps) is not int or not remaining <= s.total_laps <= 9999))
            or (s.source == "irsdk" and (s.total_laps is None or s.session_type != "race"))):
        return None
    idx = s.car_idx
    if (s.total_laps is not None and type(s.lap_completed) is int
            and s.lap_completed + remaining == s.total_laps
            and s.lap == s.lap_completed + 1 and type(idx) is int
            and s.car_lap_dist and 0 <= idx < len(s.car_lap_dist)):
        fraction = s.car_lap_dist[idx]
        if _valid(fraction, 1) and fraction < 1:
            return remaining - fraction, remaining - fraction
    return remaining - 1, remaining


class _TimedBounds(NamedTuple):
    shortest: float
    longest: float
    low_burn: float
    high_burn: float
    cautious: bool


def _timed_estimate(s: Snapshot) -> _TimedBounds | str:
    """给出余程和油耗范围，或说明阻止本次估算的具体原因。"""
    duration, remaining = s.session_time_total_s, s.time_remain_s
    if s.session_type != "race" or s.session_state != 4:
        return "当前不在正赛计时阶段"
    if s.player_in_pits:
        return "进站期间先不判断完赛油量"
    if not s.session_flags_known or type(s.session_flags) is not int:
        return "暂时读不到比赛旗号"
    if {"yellow", "yellow_waving", "caution", "caution_waving"}.intersection(s.flags):
        return "黄旗期间先不判断完赛油量"
    if not s.pace_flags_clear or {"checkered", "white"}.intersection(s.flags):
        return "当前旗号下先不判断完赛油量"
    if (s.laps_remain is not None or not _valid(duration, 604800) or not _valid(remaining, duration)
            or not 0 < remaining < duration < 604800):
        return "比赛倒计时还不可靠"
    if type(s.lap_completed) is not int or type(s.lap) is not int or s.lap != s.lap_completed + 1:
        return "等圈数更新后再判断"
    if s.lap_completed <= 1:
        return "发车圈不计，还要跑两圈才能判断"
    if s.pace_lap_interrupted:
        return "本圈节奏中断，先不判断完赛油量"
    if not _valid(s.lap_last, 36000) or not 0 < s.lap_last < 36000:
        return "等上一圈成绩更新后再判断"

    # 圈速和油耗必须来自同一组完整比赛圈。黄旗刚恢复时，通用油耗可能仍然偏低。
    times, burns = [], []
    cautious = False
    for number, seconds, used in reversed((s.recent_race_pace_laps or ())[-3:]):
        if (type(number) is not int or number <= 1 or number != s.lap_completed - len(times)
                or not _valid(seconds, 36000) or not 0 < seconds < 36000
                or not _valid(used, 20) or not .05 < used < 20):
            break
        # 最近两圈足够时，不让更早的短暂越界改变正常估算。
        if len(times) == 2 and (cautious or number in s.fuel_only_laps):
            break
        cautious |= number in s.fuel_only_laps
        times.append(seconds)
        burns.append(used)
    if times and abs(times[0] - s.lap_last) > .001:
        return "等上一圈成绩更新后再判断"
    if len(times) < 2:
        return "估算完赛油量还差一圈数据" if times else "还需要连续两圈的圈速和油耗"
    if cautious and (max(times) > min(times) * _MAX_TIME_RATIO or max(burns) > min(burns) * _MAX_BURN_RATIO):
        return "两圈节奏或油耗差异大，等下一圈再判断"
    low = high = median(burns)
    if cautious:
        low, high = min(burns), max(burns)
    return _TimedBounds(remaining / max(times), remaining / min(times) + 1, low, high, cautious)


def _timed_answer(intent: str, s: Snapshot, fuel: float, estimate: str) -> Answer:
    bounds = _timed_estimate(s)
    if isinstance(bounds, str):
        return Answer(f"还能跑{estimate} 圈，{bounds}。", "unavailable")
    prefix = "按较高油耗估算，" if bounds.cautious else "按最近圈速估算，"
    laps = fuel / bounds.high_burn + _LAP_EPS
    if fuel / bounds.low_burn + _LAP_EPS < bounds.shortest:
        return Answer("按最近圈速估算，油不够完赛，需要省油或补油。")
    if laps < bounds.longest:
        return Answer(prefix + "要是多跑一圈，油可能不够。建议省油。")
    if laps - bounds.longest < RESERVE_LAPS:
        return Answer(prefix + "多留一圈后，余量不足半圈。建议省油。")
    if intent == "save":
        return Answer(prefix + "多留一圈也有余量，暂时不用额外省油。")
    return Answer(prefix + "多留一圈也够完赛。")


def answer(intent: str, snap: Snapshot) -> Answer:
    if intent == "clarify":
        return Answer("想问剩几升油、还能跑几圈，还是够不够完赛？", "clarify")
    if issue := snapshot_issue(snap):
        return issue

    fuel, burn = snap.fuel_level, snap.fuel_per_lap
    if intent != "burn" and not _valid(fuel, 1000):
        return Answer("暂时读不到剩余油量。", "unavailable")
    if intent == "level":
        if 0 < fuel < .1:
            return Answer("剩油不足 0.1 升。")
        return Answer(f"还剩 {round(fuel, 1):g} 升油。")
    if not _valid(burn, 20) or not .05 < burn < 20:
        if snap.session_type == "race" and snap.session_state in (1, 2, 3):
            return Answer("还没发车，等首圈跑完再看油耗。", "unavailable")
        if snap.player_in_pits:
            return Answer("进站圈不计，出站后跑一整圈再看油耗。", "unavailable")
        if snap.lap_completed in (-1, 0) and snap.lap in (0, 1):
            return Answer("首圈还没跑完，暂时算不出单圈油耗。", "unavailable")
        return Answer("还没有有效单圈油耗，请先跑完一个完整计时圈。", "unavailable")
    if intent == "burn":
        return Answer(f"按最近的有效圈，每圈约用 {round(burn, 2):g} 升油。")

    # 同一帧的原始值做判断，不能拿已经四舍五入的展示圈数比较。
    laps = fuel / burn
    estimate = "不到 0.1" if 0 < laps < .1 else f"约 {round(laps, 1):g}"
    if intent == "range":
        return Answer(f"按当前油耗，还能跑{estimate} 圈。")
    if intent not in ("finish", "save"):
        raise ValueError(intent)
    # 缺少圈数也可能只是元数据没读到，只有官方明确不限圈时才采用倒计时。
    if snap.session_laps_unlimited is True and snap.total_laps is None:
        return _timed_answer(intent, snap, fuel, estimate)
    distance = _remaining_distance(snap)
    if distance is None:
        return Answer(f"还能跑{estimate} 圈，缺少可靠的比赛剩余圈数，暂时无法判断。", "unavailable")
    shortest, longest = distance
    if laps < shortest:
        return Answer("按当前油耗预计不够完赛，需要省油或补油。")
    if laps < longest or laps - longest < RESERVE_LAPS <= laps - shortest:
        return Answer(f"还能跑{estimate} 圈，缺少可靠的本圈进度，暂时无法判断余量。", "unavailable")
    if laps - longest < RESERVE_LAPS:
        return Answer("预计刚够完赛，余量不足半圈，建议省油。")
    if intent == "save":
        return Answer("按当前油耗，预计完赛还余至少半圈，暂时不用额外省油。")
    return Answer("按当前油耗，预计够完赛，余量至少半圈。")
