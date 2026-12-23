"""赛道邻车、连续圈计时及实测耗油。所有查询只使用同一份已发布的快照。"""
from __future__ import annotations

from functools import partial
from statistics import median

from .numbers import seconds_to_spoken
from .qa_spec import Entry
from .telemetry import Snapshot


def _number(x, low, high):
    return type(x) in (float, int) and low <= x <= high


def _time(x):
    return type(x) in (float, int) and 0 < x < 36000


def _at(values, index):
    if isinstance(values, (list, tuple)) and 0 <= index < len(values):
        return values[index]
    return None


def _neighbor_index(s: Snapshot, side: str) -> int | None:
    """前后均按赛道位置选车，不能用名次推断是哪辆车。"""
    idx = getattr(s, f"gap_{side}_idx")
    if (type(s.car_idx) is not int or s.car_idx < 0 or type(idx) is not int or idx < 0
            or idx == s.car_idx or idx in (s.pace_car_indices or ()) or s.player_in_pits
            or not _number(getattr(s, f"gap_{side}_s"), 0, 60)):
        return None
    if s.car_in_pits and _at(s.car_in_pits, idx) not in (False, 0):
        return None
    if s.car_surfaces and _at(s.car_surfaces, idx) not in (2, 3):
        return None
    return idx


def _delta(value, reference):
    # 统一用比赛显示的毫秒精度，正数代表用时更久。
    ms = round(value * 1000) - round(reference * 1000)
    if not ms:
        return "用时相同"
    return f"{'慢了' if ms > 0 else '快了'} {abs(ms) / 1000:g} 秒"


def _neighbor(side: str, metric: str, s: Snapshot) -> str | None:
    idx = _neighbor_index(s, side)
    if idx is None:
        return None
    if metric in ("rank", "class_rank"):
        pos = _at(s.car_positions if metric == "rank" else s.car_class_positions, idx)
        if (type(pos) is int and 1 <= pos <= 999
                and (s.field_size is None or type(s.field_size) is int and pos <= s.field_size)):
            return f"第 {pos} 名"
        return None
    if metric == "same_class":
        mine, theirs = _at(s.car_classes, s.car_idx), _at(s.car_classes, idx)
        if all(type(v) is int and v >= 0 for v in (mine, theirs)):
            return "和你同组" if mine == theirs else "和你不同组"
        return None
    if metric == "gap_rate":
        # DerivedTracker 对同一辆车记录了最近 3 至 6 秒。只报告变化率，不线性外推。
        rate = getattr(s, f"gap_{side}_trend")
        if not _number(rate, -20, 20):
            return None
        if abs(rate) < .02:
            return "每秒变化不到 0.02 秒"
        return f"每秒约{'缩小' if rate < 0 else '扩大'} {round(abs(rate), 2):g} 秒"
    completed = _at(s.car_completed_laps, idx)
    if type(completed) is not int or not 0 <= completed <= 9999:
        return None
    if metric == "completed":
        return f"{completed} 圈"
    best = _at(s.car_best_laps, idx)
    if not completed or not _time(best):
        return None
    if metric == "best_delta":
        # 不拿本地观察到的个人最快替代官方成绩。
        if type(s.lap_completed) is int and s.lap_completed > 0 and _time(s.lap_best):
            return _delta(best, s.lap_best)
        return None
    last = _at(s.car_last_laps, idx)
    if metric == "last_vs_best" and _time(last):
        return _delta(last, best)
    return None


def _window(s: Snapshot, count: int, fuel: bool) -> list[float] | None:
    """取已结算的连续后缀。不能跳过进站、缺圈或刚过线尚未结算的记录。"""
    rows = s.recent_race_pace_laps if fuel else s.recent_lap_times
    if (not isinstance(rows, (tuple, list)) or len(rows) < count
            or type(s.lap_completed) is not int or not _time(s.lap_last)
            or s.lap_completed < count + int(fuel)
            or (s.lap is not None and (type(s.lap) is not int or s.lap != s.lap_completed + 1))):
        return None
    values = []
    # 发车圈、补油或中断圈在 recent_race_pace_laps 中不提供油耗，不回退到全局单圈均值。
    for number, row in enumerate(rows[-count:], s.lap_completed - count + 1):
        if (not isinstance(row, (tuple, list)) or len(row) != (3 if fuel else 2)
                or type(row[0]) is not int or row[0] != number or not _time(row[1])):
            return None
        if number == s.lap_completed and abs(row[1] - s.lap_last) > .001:
            return None
        if fuel:
            if type(row[2]) not in (int, float) or not .05 < row[2] < 20:
                return None
            values.append(row[2])
        else:
            values.append(round(row[1] * 1000))
    return values


def _timing(count: int, metric: str, s: Snapshot) -> str | None:
    times = _window(s, count, False)
    if not times:
        return None
    if metric == "spread":
        return f"{(max(times) - min(times)) / 1000:g} 秒"
    value = {"fastest": min, "slowest": max, "median": median, "total": sum}[metric](times)
    return seconds_to_spoken(value / 1000, 3)


def _fuel(count: int, metric: str, s: Snapshot) -> str | None:
    burns = _window(s, count, True)
    if not burns:
        return None
    if metric == "delta":
        delta = round((burns[-1] - burns[-2]) * 100)
        if not delta:
            return "相差不到 0.01 升"
        return f"{'多' if delta > 0 else '少'}用了约 {abs(delta) / 100:g} 升"
    amount = sum(burns) / len(burns) if metric == "average" else sum(burns)
    return f"约 {round(amount, 2):g} 升"


def _neighbors(side, car, direction, homophone):
    def entry(metric, label, asks, replies, missing):
        def render(text):
            return text.replace("@", car).replace("~", direction).replace("#", homophone)
        return Entry(f"pace_{side}_{metric}", car + label, partial(_neighbor, side, metric),
                     render(asks), render(replies), render(missing))

    yield entry(
        "rank", "总排名",
        "@第几|@第几名|@排名|@排名多少|@总排名|@排第几|@现在第几名|@总排名多少|@的全场名次|@在全场排多少|@总榜第几位|"
        "~面那辆车排第几|我~方那辆车总排名多少|@排在第几位|#现在排第几|"
        "赛道上我~面那台车是第几名|@在总榜上的位置|@总名次多少|我~边那台现在第几|"
        "@第几名呢|@现在排第几名|@在全场是第几名|@是全场第几",
        "@总排名{v}。|@现在总榜{v}。|全场排名，@是{v}。|@排在全场{v}。|"
        "按总排名，@在{v}。|赛道上的@，总排名{v}。|@目前的总名次是{v}。|"
        "看总榜，@是{v}。|你~面那台车排全场{v}。|@在总榜上排{v}。",
        "还不能确认@的总排名。|没查到赛道上@的全场名次。")
    yield entry(
        "class_rank", "组别排名",
        "@组别排名|@组内第几|@组别第几名|@组别第几|@组内排第几|@在自己组排第几|@组别排名多少|"
        "@的组别名次|~面那辆车组内第几名|@在它那组排多少|@在本组什么位置|"
        "@在组别里排第几位|赛道上我~面的车组内排第几|#组别第几名|@同级别排第几",
        "@在自己组里排{v}。|@组别排名{v}。|分组来看，@是组内{v}。|"
        "@在所属组别排{v}。|你~面那台车，组内{v}。|按组别排名，@排{v}。|"
        "@目前的组内名次是{v}。|@在自己的组别里是{v}。|@的组别成绩排{v}。|"
        "看组别榜，@排{v}。",
        "暂时查不到@的组别排名。|还没有可靠的@组内名次。")
    yield entry(
        "same_class", "是否同组",
        "@同组吗|@是同组的吗|@跟我同组吗|@和我是一个组别吗|@是不是和我同组|@和我组别一样吗|"
        "@是别的组吗|@跟我跑的是同一组吗|@和我是不同组别吗|@和我同级别吗|"
        "我~面那台车跟我同组吗|我跟@在同一个组吗|@是不是我们组的|#是同组车吗|"
        "~面那辆是咱们组的吗|@跟我是不是一个组",
        "@{v}。|按组别看，@{v}。|赛道上的@{v}。|你~面那辆车{v}。|"
        "从分组来看，@{v}。|你~方的车{v}。|看了分组，@{v}。|"
        "目前的@{v}。|按比赛分组，@{v}。|~面这台车{v}。",
        "缺少组别信息，暂时无法确认@是否同组。|还不能核实你和@的组别。")
    yield entry(
        "completed", "已完成圈数",
        "@跑完几圈|@已完成几圈|@跑完几圈了|@已经完成多少圈|@一共跑完了几圈|@的已完成圈数是多少|"
        "~面那辆车跑完多少圈了|@完成的圈数|@到现在跑完了多少圈|@完整跑了几圈|"
        "@跑完了几个圈|@已经跑了几个完整圈|#跑完多少圈|我~面那台车完成了几圈",
        "@已经跑完{v}。|@已经完成{v}。|@跑完了{v}。|@的已完成圈数是{v}。|"
        "@到现在完成了{v}。|你~面那台车跑完了{v}。|计时显示，@已完成{v}。|"
        "按已完成圈数算，@跑了{v}。|截至目前，@跑完{v}。|赛道上的@已完成{v}。",
        "还没有@的已完成圈数。|暂时查不到@跑完了几圈。")
    yield entry(
        "best_delta", "最佳圈与我对比",
        "@最佳圈比我快多少|@的PB和我的PB差几秒|我和@的个人最佳差多少|@和我谁的最佳圈更快|"
        "我的最快圈和@的最快圈差几秒|比一下@和我的最佳圈|我跟@的最快单圈相差多少秒|"
        "@的个人最佳比我慢多少|@的最快圈和我的最快圈比呢|@跟我比最佳圈谁快|"
        "我和@的最佳圈速差多少|#和我的最佳圈差几秒|我~面那台车的最佳圈比我的快多少",
        "比个人最佳，@和你相比{v}。|看最佳圈，@相对你{v}。|按各自的最佳圈，@跟你比{v}。|"
        "@的最佳圈和你的相比，{v}。|按官方最佳成绩，@相对你{v}。|"
        "比最快圈，@和你比{v}。|比较双方的最佳成绩，@相对你{v}。|"
        "@的个人最佳跟你的相比，{v}。|就最佳圈而言，@和你相比{v}。|"
        "只看各自最快圈，@相对你{v}。",
        "还没拿到你和@双方的官方最佳圈。|需要双方的官方最佳成绩，暂时没法和@比较。")
    yield entry(
        "last_vs_best", "上圈与自身最佳对比",
        "@上圈比他自己的PB慢多少|@上圈离它的最佳还差多少|@上一圈比它自己最快圈慢多少|@上圈比它自己的最佳差多少|"
        "@上一圈跟它的个人最佳比呢|@的上圈和它的最佳圈差几秒|@上圈比自己的最快圈快多少|"
        "@上圈和它自己最佳圈的差距|@上圈比它自己的最好成绩慢几秒|@上一圈离它的个人最佳多远|"
        "我~面那辆车上圈比它自己最佳慢多少|@上一圈和自己的最佳圈比一下|#上圈和它自己最快圈差几秒",
        "@上圈和它的最佳相比，{v}。|@上一圈对比它的个人最佳，{v}。|"
        "看@，上圈和它自己的最佳圈相比{v}。|@上圈跟它自己最快圈比，{v}。|"
        "按@自己的最佳圈对比，它上圈{v}。|@上一圈相对它的最佳成绩，{v}。|"
        "只看@，上圈对比自身最佳{v}。|你~面那台车，上圈相对自身最佳{v}。|"
        "以@的最快圈为准，它上圈{v}。|@上一圈和它自己的最快成绩比，{v}。",
        "还没集齐@的上圈和最佳成绩。|需要@自己的上圈和最佳圈，暂时比不了。")
    yield entry(
        "gap_rate", "秒差变化率",
        "@秒差变化率|@每秒拉开多少秒|跟@的差距每秒缩小多少|我和@的秒差每秒变多少|@和我每秒拉开多少|"
        "与@的差距每秒扩大多少|我跟@的秒差变化率|和@的间隔每秒变化多少|"
        "最近几秒我和@的差距每秒变多少|@跟我之间每秒缩小多少秒|"
        "和@的秒差每秒增加多少|我与@的差距每秒减少多少|#的秒差每秒变化多少|"
        "我跟~面那台车的差距每秒变化多少",
        "最近几秒，和@的估计差距{v}。|按刚才几秒估算，@和你的差距{v}。|"
        "和@的秒差，最近估计{v}。|最近和@的差距估计{v}。|"
        "按最近的估计秒差，你和@的间隔{v}。|刚才几秒，你跟@的估计秒差{v}。|"
        "按近期估算，你和@的差距{v}。|和@的时间差，最近估算下来{v}。|"
        "最近几秒的估计是，你和@的差距{v}。|刚才和@的差距，估计{v}。",
        "还缺同一辆@连续几秒的秒差记录。|和@的秒差变化率，再等几秒才能估算。")



def _lap_window(count: int, word: str):
    def entry(metric, label, asks, replies, missing):
        return Entry(f"pace_{metric}{count}", f"近{word}圈{label}", partial(_timing, count, metric),
                     asks.replace("@", word).replace("#", str(count)), replies.replace("@", word),
                     missing.replace("@", word))

    yield entry(
        "fastest", "最短用时",
        "近@圈最快圈|最近@圈最快圈|最近@圈最快多少|我这@圈最快跑了几分几秒|近@圈里最好的成绩是多少|"
        "最近@圈最快的圈速|过去@圈用时最短的是多少|我刚跑完的@圈最快几秒|"
        "这@个圈里跑得最快的成绩|最近#圈最快圈速多少|我最近@圈最快的一圈是多少|"
        "过去@圈最速单圈|我这@圈里面最快的那个圈时|近@圈最短用时|这@圈最快圈诉多少|"
        "最近@圈里我最快跑了几秒|我最近@圈最快几秒|最近@圈最快的一圈是多少|"
        "最近@圈中我最快的一圈是多少|近@圈个人最好成绩|最近@圈最快圈是多少",
        "最近@圈，最快跑了{v}。|近@圈里，最短用时是{v}。|你这@圈最快的一圈是{v}。|"
        "最近@圈的最好成绩是{v}。|算上刚跑完的这@圈，最快是{v}。|"
        "看最近@圈，最快那圈跑了{v}。|刚跑完的@圈中，最快成绩是{v}。|"
        "过去@圈，最短的一圈是{v}。|你最近@圈里最好的一圈跑了{v}。|"
        "只看最近@圈，最快圈是{v}。",
        "最近@圈的成绩还不全，暂时比不出最快一圈。|找最近@圈里最快的一圈，需要连续@圈成绩。")
    yield entry(
        "slowest", "最长用时",
        "近@圈最慢圈|最近@圈最慢圈|最近@圈最慢多少|我这@圈最慢跑了几分几秒|近@圈里最慢的成绩是多少|"
        "最近@圈最慢的圈速|过去@圈用时最长的是多少|我刚跑完的@圈最慢几秒|"
        "这@个圈里跑得最慢的成绩|最近#圈最慢圈速多少|我最近@圈最慢的一圈是多少|"
        "过去@圈最慢单圈|我这@圈里面最慢的那个圈时|近@圈最长用时|这@圈最慢圈诉多少|"
        "最近@圈里我最慢跑了几秒|我最近@圈最慢几秒|最近@圈最慢的一圈是多少|"
        "最近@圈中我最慢的一圈是多少|近@圈个人最慢成绩|最近@圈最慢圈是多少",
        "最近@圈，最慢跑了{v}。|近@圈里，最长用时是{v}。|你这@圈最慢的一圈是{v}。|"
        "最近@圈最慢的成绩是{v}。|刚跑完的@圈里，最慢是{v}。|"
        "看最近@圈，最慢那圈跑了{v}。|最近@圈里，用时最多的一圈是{v}。|"
        "过去@圈，最长的一圈是{v}。|你最近@圈里最慢的一圈跑了{v}。|"
        "只看最近@圈，最慢圈是{v}。",
        "最近@圈的成绩还不全，暂时比不出最慢一圈。|比较最慢单圈，还需要连续@圈成绩。")
    yield entry(
        "spread", "最快与最慢之差",
        "最近@圈稳定吗|我这@圈稳定吗|最近@圈最快最慢差多少|近@圈最快和最慢相差几秒|最近@圈圈速波动有多大|"
        "刚跑完的@圈快慢差几秒|我这@圈稳不稳|最近@圈圈速稳定吗|"
        "我最近@圈的圈速极差|最近#圈波动多少秒|近@圈圈时最大差值|"
        "我这@圈圈速最大相差多少|过去@圈稳定性怎么样|这@圈最快和最慢能差多少秒|"
        "我近@圈最大用时差|近@圈圈诉波动多少",
        "最近@圈，最快和最慢相差{v}。|按近@圈计时，最快和最慢差{v}。|"
        "你这@圈，单圈用时最多相差{v}。|最近@圈的最大用时差是{v}。|"
        "看刚跑完的@圈，最快和最慢差了{v}。|近@圈里，最长和最短用时相差{v}。|"
        "你这@圈圈速的最大差值是{v}。|只看最近@圈，快慢差了{v}。|"
        "过去@圈，最快比最慢少花了{v}。|最近@圈里，最慢和最快差{v}。",
        "要比较快慢差距，需要连续@圈的成绩。|最近@圈的计时不完整，暂时算不出波动。")
    yield entry(
        "median", "圈速中位数",
        "最近@圈圈速中位数|最近@圈圈速中位数是多少|近@圈圈时中位数|过去@圈的单圈中位数|"
        "这@圈按快慢排中间那圈是多少|@圈圈速按快慢排序正中间多少|最近#圈的中位数圈速|"
        "把最近@圈按时间排序中间那个多少|我这@圈的用时中位数多少|刚跑完的@圈圈时中位值|"
        "近@圈成绩取中位数|最近@圈的中位圈速|我最近@圈圈诉的中位数是多少",
        "最近@圈，圈速中位数是{v}。|近@圈按快慢排，中间的成绩是{v}。|"
        "看最近@圈，单圈用时的中位数是{v}。|最近@圈的中位圈速是{v}。|"
        "你这@圈的成绩，中位数为{v}。|近@圈按用时排序，正中间是{v}。|"
        "刚跑完的@圈，圈时中位数为{v}。|你最近@圈的用时中位数是{v}。|"
        "过去@圈，按圈速取中位数是{v}。|只看最近@圈，中位成绩是{v}。",
        "还没有连续@圈成绩，暂时算不出圈速中位数。|需要完整的@圈计时才能取中位数。")
    yield entry(
        "total", "累计用时",
        "最近@圈总用时|我这@圈一共跑了多久|最近@圈累计用时|最近@圈总共用了多长时间|"
        "近@圈的圈时加起来多少|刚才@圈合计几分几秒|我跑完这@圈总共花了多少时间|"
        "刚跑完的@圈总用时|最近#圈的总时间|过去@圈计时相加是多少|"
        "近@圈一共几分钟几秒|最后跑完的@圈总时长|最近@圈加起来用了多久",
        "最近@圈合计{v}。|你这@圈总共花了{v}。|算上刚才那圈，最近@圈共跑了{v}。|"
        "近@圈计时加起来是{v}。|最近@圈，累计用时为{v}。|刚跑完的@圈一共用了{v}。|"
        "只看最近@圈，总时间是{v}。|过去@圈的总用时是{v}。|"
        "你最近@圈的成绩相加是{v}。|这@圈合起来，跑了{v}。",
        "还没集齐最近@圈的计时，暂时算不了总用时。|要算累计用时，还需要连续@圈成绩。")


def _fuel_window(count: int, word: str):
    def entry(metric, label, asks, replies, missing):
        return Entry(f"pace_burn_{metric}{count}", f"近{word}圈{label}", partial(_fuel, count, metric),
                     asks.replace("@", word).replace("#", str(count)), replies.replace("@", word),
                     missing.replace("@", word))

    yield entry(
        "average", "平均油耗",
        "最近@圈平均油耗|最近@圈平均油耗多少|我最近@圈平均油耗多少|近@圈每圈平均用几升|最近@圈平均每圈烧多少油|"
        "刚跑完的@圈平均一圈几升油|我这@圈的单圈平均油耗|过去@圈平均一圈用多少油|"
        "近@圈油耗的平均值|最近#圈的平均耗油量|最近@圈每圈平均消耗多少燃油|"
        "这@圈摊下来每圈几升油|近@圈平均油号多少|我这@圈平均每圈吃多少油",
        "最近@圈，平均每圈用油{v}。|近@圈平均一圈烧了{v}油。|最近@圈测下来，每圈平均{v}油。|"
        "刚跑完的@圈，平均油耗是每圈{v}。|按最近@圈算，单圈平均用油{v}。|"
        "你这@圈，平均每圈消耗{v}燃油。|最近@圈的平均单圈油耗是{v}。|"
        "过去@圈，平均每圈用了{v}油。|只算最近@圈，平均一圈耗油{v}。|"
        "最近@圈摊下来，每圈平均用了{v}油。",
        "还缺连续@圈的完整耗油记录，暂时算不出平均值。|最近@圈的油耗还没记全，等连续@圈后再算平均。")
    yield entry(
        "total", "总耗油量",
        "最近@圈总油耗|最近@圈总共用多少油|最近@圈一共用了多少油|我这@圈总共烧了几升|近@圈总耗油量|过去@圈一共消耗多少燃油|"
        "刚跑完的@圈合计用了几升油|我这@圈总油耗多少|最近#圈累计用油|最近@圈耗油加起来多少|"
        "这@圈一共吃了多少油|近@圈烧掉的油合计几升|过去@圈总共耗了多少升|"
        "最近@圈用了多少升燃油",
        "最近@圈总共用了{v}油。|近@圈合计耗油{v}。|刚跑完的@圈，累计用油{v}。|"
        "最近@圈，你一共烧了{v}油。|你这@圈的总耗油量是{v}。|过去@圈消耗的燃油合计{v}。|"
        "只算最近@圈，一共耗油{v}。|最近@圈的耗油量加起来是{v}。|"
        "你这@圈，合起来用了{v}燃油。|按最近@圈算，总共烧掉{v}油。",
        "还没有连续@圈的耗油记录，暂时算不了总量。|要算总耗油量，还缺连续@圈的完整读数。")


ENTRIES: tuple[Entry, ...] = (
    *_neighbors("ahead", "前车", "前", "前扯"),
    *_neighbors("behind", "后车", "后", "候车"),
    *_lap_window(3, "三"),
    *_lap_window(5, "五"),
    *_fuel_window(3, "三"),
    *_fuel_window(5, "五"),
    Entry(
        "pace_burn_last", "上一圈实测油耗", partial(_fuel, 1, "total"),
        "上圈油耗|上一圈油耗|上一圈油耗多少|上圈的油耗是多少|上一圈用了多少油|上一圈烧了多少油|我刚跑完这圈用了几升油|上圈油耗多少|上圈我用了几升|"
        "我上一圈花了多少油|上一圈实际耗油量|刚才那圈消耗了几升燃油|上一圈用掉多少油|"
        "上圈跑掉几升油|我上个圈耗油多少|上一圈吃了多少油|上圈油号多少|"
        "刚才跑完那圈烧了几升油|上一圈烧了几升|上一圈油耗是多少",
        "你上圈用了{v}油。|上一圈耗油{v}。|刚跑完的那圈，烧了{v}油。|"
        "按上圈实测，用油{v}。|上圈消耗的燃油是{v}。|上圈实际用了{v}油。|"
        "上一圈，你烧掉了{v}油。|你刚才那一圈，耗油{v}。|上圈的耗油量是{v}。|"
        "刚跑完这一圈，实际用油{v}。",
        "还没收到上圈的完整耗油记录。|上圈实测油耗暂时无法确认。"),
    Entry(
        "pace_burn_delta", "上圈与上上圈油耗对比", partial(_fuel, 2, "delta"),
        "上一圈比上上圈多用了多少油|上圈油耗比上上圈少了几升|最近两圈油耗差多少|"
        "我上圈和上上圈的油耗差几升|最近两圈耗油量变化多少|刚跑完这圈比上上圈省了几升油|"
        "上圈油耗和前一圈比呢|上圈跟上上圈哪个更费油|我上圈是不是比上上圈更省油|"
        "过去两圈用油量差多少|最近两圈哪圈更省油|上一圈和上上圈的油耗对比|"
        "上圈油号跟上上圈比怎么样|最近2圈用油差多少|上一圈比之前那圈多用了几升油|"
        "上一圈比之前那圈少用了几升油|最近两圈哪一圈耗油更多",
        "上圈和上上圈比，用油{v}。|上圈用油跟上上圈比，{v}。|"
        "上圈对比上上圈，燃油{v}。|比起上上圈，上圈用油{v}。|"
        "按实测油耗，上圈和上上圈相比{v}。|跟上上圈比，你上圈用油{v}。|"
        "对比最近两圈油耗，后一圈和前一圈比{v}。|上圈相对上上圈，用油{v}。|"
        "按耗油量看，上圈跟上上圈比{v}。|只看最近两圈，后一圈比起前一圈用油{v}。",
        "还缺最近两圈的完整油耗，暂时没法比较。|需要上圈和上上圈的实测耗油记录。"),
)
