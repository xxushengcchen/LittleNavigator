"""只用同一帧中的本车和赛道邻车信息组织回答。"""
from __future__ import annotations

from .local_answer import Answer, snapshot_issue
from .numbers import seconds_to_spoken
from .race_intent import LABELS, LAP_LABELS, SIDES
from .telemetry import Snapshot


_LAP_COUNTS = {"vs_prev": 2, "lap_trend": 3, "avg3": 3, "avg5": 5}


def _lap(value) -> bool:
    return type(value) in (float, int) and 0 < value < 36000


def _last(s: Snapshot) -> float | None:
    if ((s.lap_completed is not None and (type(s.lap_completed) is not int or s.lap_completed <= 0))
            or not _lap(s.lap_last)):
        return None
    # 跨线后官方成绩可能稍晚才更新，不能把上一帧的成绩再报一遍。
    if s.recent_lap_times:
        number, settled = s.recent_lap_times[-1]
        if (s.lap_completed is not None and number != s.lap_completed
                or not _lap(settled) or abs(settled - s.lap_last) > .001):
            return None
    return s.lap_last


def _compare(left: str, right: str, a: float, b: float, prefix: str = "") -> Answer:
    # 先把各自成绩变为毫秒，再做有符号的差。措辞不采信问题中预设的快慢。
    delta = round(a * 1000) - round(b * 1000)
    if not delta:
        return Answer(f"{prefix}{left}和{right}用时相同。")
    direction = "慢" if delta > 0 else "快"
    return Answer(f"{prefix}{left}比{right}{direction} {abs(delta) / 1000:g} 秒。")


def _history(s: Snapshot, count: int) -> list[float]:
    """上圈已核对后，从末圈倒查。编队圈、进站圈和缺失成绩都不能跨过。"""
    expected = None
    times = []
    for number, lap_time in reversed(s.recent_lap_times[-count:]):
        if type(number) is not int or number < 1 or not _lap(lap_time):
            break
        if expected is not None and number != expected:
            break
        times.append(lap_time)
        expected = number - 1
    return times[::-1]


def _waiting_for_lap(s: Snapshot, intent: str, *, missing_best: bool = False) -> Answer:
    """缺成绩不一定是越界或进站，不从空值推断原因。"""
    count = _LAP_COUNTS.get(intent)
    if s.player_in_pits:
        text = "你在维修区，进站圈不计入连续圈。" if count else "你在维修区，等出站后的有效成绩。"
    elif s.session_type == "race" and s.session_state in (1, 2, 3):
        stage = "还在编队" if s.session_state == 3 else "还没发车"
        text = f"{stage}，需要连续 {count} 圈成绩。" if count else f"{stage}，要等首圈成绩。"
    elif (type(s.lap_completed) is int and s.lap_completed in (-1, 0)
          and type(s.lap) is int and s.lap in (0, 1) and s.session_state not in (5, 6)):
        text = f"首圈还没跑完，需要连续 {count} 圈成绩。" if count else "首圈还没跑完，暂时没有成绩。"
    elif missing_best:
        text = "还没有个人最佳，需要一圈有效成绩。"
    else:
        text = "还没确认你的上圈成绩，稍后再问。"
    return Answer(text, "unavailable")


def _personal(intent: str, s: Snapshot) -> Answer:
    official = _lap(s.lap_best)
    best = s.lap_best if official else s.local_best_lap
    if intent in ("best", "vs_best") and not _lap(best):
        return _waiting_for_lap(s, intent, missing_best=True)
    if intent == "best":
        prefix = "你的个人最佳是" if official else "本地记录里，这场最快圈是"
        return Answer(f"{prefix}{seconds_to_spoken(best, 3)}。")
    last = _last(s)
    if last is None:
        return _waiting_for_lap(s, intent)
    if intent == "last":
        return Answer(f"你上一圈跑了{seconds_to_spoken(last, 3)}。")
    if intent == "vs_best":
        if official:
            return _compare("上一圈", "个人最佳", last, best)
        return _compare("上一圈", "本场最快圈", last, best, "按本地记录，")
    count = _LAP_COUNTS[intent]
    times = _history(s, count)
    if not times:
        return Answer(f"需要连续 {count} 圈有效成绩，进站圈不计。", "unavailable")
    if len(times) < count:
        recorded = "已记下上圈" if len(times) == 1 else f"已连续记录 {len(times)} 圈"
        return Answer(f"{recorded}，还差 {count - len(times)} 圈。", "unavailable")
    if intent == "vs_prev":
        return _compare("上一圈", "上上圈", times[-1], times[-2])
    if intent == "lap_trend":
        # 仅描述三圈内一致的方向，不能用首尾差把中间的波动说成持续进步。
        changes = [round(b * 1000) - round(a * 1000) for a, b in zip(times, times[1:])]
        if max(changes) <= -50 or min(changes) >= 50:
            direction = "变快" if changes[0] < 0 else "变慢"
            return Answer(f"最近三圈连续{direction}，首尾相差 {abs(sum(changes)) / 1000:g} 秒。")
        if max(times) - min(times) < .05:
            return Answer("最近三圈用时基本持平。")
        return Answer("最近三圈有波动，没有持续变快或变慢。")
    return Answer(f"最近 {count} 圈平均{seconds_to_spoken(sum(times) / count, 3)}。")


def _at(values, idx):
    return values[idx] if values and 0 <= idx < len(values) else None


def _neighbor(intent: str, s: Snapshot) -> Answer:
    side = "ahead" if "ahead" in intent else "behind"
    car = SIDES[side]
    idx = getattr(s, f"gap_{side}_idx")
    gap = getattr(s, f"gap_{side}_s")
    if s.player_in_pits:
        return Answer(f"你在维修区，出站后再看{car}。", "unavailable")
    if (type(s.car_idx) is not int or s.car_idx < 0 or type(idx) is not int or idx < 0
            or idx == s.car_idx or idx in s.pace_car_indices
            or _at(s.car_in_pits, idx) or (s.car_surfaces and _at(s.car_surfaces, idx) not in (2, 3))
            or type(gap) not in (int, float) or not 0 <= gap <= 60):
        return Answer(f"暂时无法确认赛道上的{car}，稍后再问。", "unavailable")
    seconds = "不到 0.01" if 0 < gap < .01 else f"{round(gap, 2):g}"
    if intent.endswith("_gap"):
        return Answer(f"和{car}的差距估计是 {seconds} 秒。")
    if intent.endswith("_trend"):
        trend = getattr(s, f"gap_{side}_trend")
        if type(trend) not in (float, int) or not -20 <= trend <= 20:
            return Answer(f"和{car}估计相差 {seconds} 秒，等几秒再判断趋势。", "unavailable")
        if abs(trend) < .02:
            return Answer(f"最近几秒，和{car}的估计差距基本没变。")
        subject = "你在追近前车" if side == "ahead" else "后车在追近你"
        if trend > 0:
            subject = "前车在拉开差距" if side == "ahead" else "你在甩开后车"
        return Answer(f"按最近几秒的估计，{subject}。")

    best = intent.endswith("_best")
    lap_time = _at(s.car_best_laps if best else s.car_last_laps, idx)
    name = "最佳圈" if best else "上一圈"
    completed = _at(s.car_completed_laps, idx)
    if not _lap(lap_time) or (completed is not None and (type(completed) is not int or completed <= 0)):
        if s.session_type == "race" and s.session_state in (1, 2, 3):
            return Answer(f"还没发车，等{car}跑完首圈。", "unavailable")
        if type(completed) is int and completed == 0:
            return Answer(f"{car}还没完成首圈，等它过线。", "unavailable")
        return Answer(f"还没收到{car}的{name}成绩，稍后再问。", "unavailable")
    if "_vs_" not in intent:
        # “用时一分”连读容易听成“用十一分”。
        prefix = f"{car}的最佳圈是" if best else f"{car}上一圈跑了"
        return Answer(f"{prefix}{seconds_to_spoken(lap_time, 3)}。")
    mine = _last(s)
    if mine is None:
        return _waiting_for_lap(s, intent)
    if intent.startswith("me_"):
        return _compare("你", car, mine, lap_time, "按各自上一圈，")
    return _compare(car, "你", lap_time, mine, "按各自上一圈，")


def answer(intent: str, snap: Snapshot) -> Answer:
    if intent not in LABELS or intent == "clarify":
        return Answer("请说清要查谁的圈速，或是和哪辆车的差距。", "clarify")
    if issue := snapshot_issue(snap):
        return issue
    return _personal(intent, snap) if intent in LAP_LABELS else _neighbor(intent, snap)
