"""赛程、本圈、近期表现与赛道邻车。所有比较只取当前快照里已发布的量。"""
from __future__ import annotations

from functools import partial
from itertools import product
from statistics import pstdev

from .numbers import seconds_to_spoken
from .qa_pace import _at, _neighbor_index, _number, _time, _window
from .qa_session import _count, _elapsed
from .qa_spec import Entry
from .telemetry import Snapshot


def _percent(part, total):
    # 未到线时不能四舍五入成 100%，刚开始也不能说成 0%。
    value = part / total * 100
    if 0 < value < .1:
        return "不到0.1%"
    if 99.9 < value < 100:
        return "超过99.9%"
    return f"{round(value, 1):g}%"


def _time_pct(s: Snapshot):
    elapsed = _elapsed(s)
    if elapsed is not None:
        return _percent(elapsed, s.session_time_total_s)


def _laps_pct(s: Snapshot):
    # 圈数按本人已经完成的整圈计算。领先车决定的剩余圈数不参与。
    if (s.session_type == "race" and s.session_state == 4 and s.session_laps_unlimited is False
            and _count(s.total_laps, 1) and _count(s.lap_completed, 0, s.total_laps)):
        return _percent(s.lap_completed, s.total_laps)


def _live_lap(s: Snapshot):
    return (_count(s.lap, 1) and not s.in_garage and s.is_on_track is not False
            and s.on_track_player is not False
            and not s.in_pit_stall and s.tow_time_s in (None, 0)
            and (s.lap_completed is None or _count(s.lap_completed) and s.lap_completed + 1 == s.lap))


def _lap_pct(s: Snapshot):
    if _live_lap(s) and _count(s.car_idx):
        distance = _at(s.car_lap_dist, s.car_idx)
        if _number(distance, 0, 1):
            return _percent(distance, 1)


def _current(s: Snapshot):
    if _live_lap(s) and _time(s.lap_current):
        if s.lap_current < .1:
            return "不到0.1秒"
        return seconds_to_spoken(s.lap_current, 1)


def _temp_diff(s: Snapshot):
    if not (_number(s.oil_temp, .1, 250) and _number(s.water_temp, .1, 200)):
        return None
    diff = s.oil_temp - s.water_temp
    if not diff:
        return "两者一样高"
    if abs(diff) < .1 - 1e-9:
        return "相差不到0.1度"
    return f"{'油温' if diff > 0 else '水温'}高{round(abs(diff), 1):g}度"


def _pit_speed_delta(s: Snapshot):
    # 仅比较两项读数，不宣称已经进入限速区或有处罚。
    if not (_number(s.speed_kph, 0, 600) and _number(s.pit_speed_limit_kph, 1, 300)):
        return None
    diff = s.speed_kph - s.pit_speed_limit_kph
    if not diff:
        return "车速正好等于限速"
    amount = "不到0.1" if abs(diff) < .1 - 1e-9 else f"约{round(abs(diff), 1):g}"
    return f"车速{'高' if diff > 0 else '低'}了{amount}公里每小时"


def _engine_alert(s: Snapshot):
    # irsdk.EngineWarnings 还含限速器、转速限制器和维修位，这些不代表发动机警报。
    bits = s.engine_warnings
    if not _count(bits, 0, 0x1ff):
        return None
    alarms = ((1, "水温"), (2, "燃油压力"), (4, "机油压力"), (8, "熄火"), (64, "油温"))
    active = [name for flag, name in alarms if bits & flag]
    return f"有{'、'.join(active)}警报" if active else "未见发动机警报"


def _history(count: int, kind: str, s: Snapshot):
    fuel = kind.startswith("burn_")
    values = _window(s, count, fuel)
    if not values or s.lap_completed > 9999:
        return None
    if fuel:
        if kind == "burn_vs_avg":
            diff = values[-1] - sum(values) / count
            if abs(diff) < .01 - 1e-9:
                return "相差不到0.01升"
            return f"{'多' if diff > 0 else '少'}用了约{round(abs(diff), 2):g}升"
        if kind == "burn_spread":
            amount = max(values) - min(values)
            if 0 < amount < .01 - 1e-9:
                return "不到0.01升"
        else:
            amount = min(values) if kind == "burn_low" else max(values)
        return f"约{round(amount, 2):g}升"

    first = s.lap_completed - count + 1
    if (not min(values) or not isinstance(s.fuel_only_laps, (tuple, list))
            or any(lap in s.fuel_only_laps for lap in range(first, s.lap_completed + 1))):
        return None
    if kind == "prev":
        return seconds_to_spoken(values[-2] / 1000, 3)
    if kind in ("fastest_lap", "slowest_lap"):
        extreme = min(values) if kind == "fastest_lap" else max(values)
        # 以毫秒为准，出现并列时不能只说第一次或最后一次。
        laps = [f"第{n}圈" for n, ms in enumerate(values, first) if ms == extreme]
        return "、".join(laps[:-1]) + "和" + laps[-1] if len(laps) > 1 else laps[0]
    if kind == "std":
        # 这里描述的是所选这些圈本身的离散程度，分母用 N。
        deviation = pstdev(values)
        if 0 < deviation < 1:
            return "不到0.001秒"
        return f"{round(deviation) / 1000:g}秒"
    # 均值和最快都包含上圈自身。先取整到毫秒再相减。
    reference = round(sum(values) / count) if kind == "vs_avg" else min(values)
    diff = values[-1] - reference
    if not diff:
        return "用时相同"
    return f"{'慢了' if diff > 0 else '快了'}{abs(diff) / 1000:g}秒"


def _rank_diff(side: str, by_class: bool, s: Snapshot):
    # 始终以赛道前后车为对象。即使遇到套圈，赛道前车也可能排在本人之后。
    idx = _neighbor_index(s, side)
    if idx is None or (s.field_size is not None and not _count(s.field_size, 2, 999)):
        return None
    if by_class:
        classes = [_at(s.car_classes, i) for i in (s.car_idx, idx)]
        if any(type(v) is not int or v < 0 for v in classes) or classes[0] != classes[1]:
            return None
        mine, theirs = s.class_position, _at(s.car_class_positions, idx)
        if any(_count(overall, 1, 999) and _count(rank, 1, 999) and rank > overall
               for rank, overall in ((mine, s.position), (theirs, _at(s.car_positions, idx)))):
            return None
    else:
        mine, theirs = s.position, _at(s.car_positions, idx)
    if mine == theirs or not all(_count(v, 1, s.field_size or 999) for v in (mine, theirs)):
        return None
    return f"比你靠{'前' if theirs < mine else '后'}{abs(mine - theirs)}位"


def _both(faster: bool, s: Snapshot):
    front, back = (_neighbor_index(s, side) for side in ("ahead", "behind"))
    if front is None or back is None or front == back:
        return None
    if faster:
        if not all(_count(_at(s.car_completed_laps, i), 1) for i in (front, back)):
            return None
        a, b = (_at(s.car_last_laps, i) for i in (front, back))
        if not (_time(a) and _time(b)):
            return None
        diff = round(a * 1000) - round(b * 1000)
        if not diff:
            return "两车用时一样"
        return f"{'前车' if diff < 0 else '后车'}快{abs(diff) / 1000:g}秒"
    # 间隔由赛道位置估算，按十分之一秒比较，不推断距离或圈差。
    a, b = round(s.gap_ahead_s, 1), round(s.gap_behind_s, 1)
    if a == b:
        return "前后间隔差不多"
    return "前车更近" if a < b else "后车更近"


def _forms(*parts: str) -> str:
    """每个位置只选语法、指代和单位兼容的说法，拼成完整口语问句。"""
    return "|".join("".join(row) for row in product(*(part.split("|") for part in parts)))


def _replies(subjects: str, frames: str) -> str:
    return "|".join(frame.replace("@", subject) for subject in subjects.split("|")
                    for frame in frames.split("|"))


def _single():
    yield Entry(
        "ext_time_pct", "正赛已用时间占比", _time_pct,
        _forms("比赛时间|正赛时间|本场比赛时间|本场正赛时间|这场比赛的时间|这场正赛的时间|总比赛时间|比赛总时长",
               "用了百分之多少|已经过了百分之多少|耗掉了百分之几|用掉几成了|过了几成|已经用了几成|过去多少比例了|已用百分比")
        + "|按时间算比赛过去多少了|比赛按时间跑了百分之多少|按时间看正赛进度多少|比赛时间进度",
        _replies("比赛时间|正赛时间",
                 "@已用{v}。|按@算，已过{v}。|@已经过去{v}。|@用掉了{v}。|"
                 "目前，@已过{v}。|已经用了@的{v}。|看倒计时，@已用{v}。|按@看，进度是{v}。"),
        "正赛计时还不能用来算进度。|需要正赛总时长和当前倒计时。|暂时算不出比赛时间已用的比例。")
    yield Entry(
        "ext_laps_pct", "本人完成整圈占总圈数比例", _laps_pct,
        _forms("按圈数算|按跑完的圈数|按已完成的圈数|按整圈算|按我跑完的圈数算|按总圈数看|只算跑完的圈|只看完整圈",
               "我跑了百分之多少|我跑完几成了|比赛完成了多少比例|赛程进度多少|我完成了百分之几|"
               "我跑完多少比例了|现在完成几成了|进度百分之多少")
        + "|我跑完的圈数占总圈数多少|已完成圈数百分比|我完成了总圈数的百分之多少|圈数进度",
        _replies("按整圈算|只算跑完的圈",
                 "@，你完成了总圈数的{v}。|@，你已跑完{v}。|@，你的进度是{v}。|"
                 "@，你跑了总圈数的{v}。|@，你已完成{v}。|@，你的圈数进度是{v}。|"
                 "@，你跑完的占总圈数的{v}。|@，你目前跑了全程的{v}。"),
        "需要正赛总圈数和你已完成的圈数。|还没法按整圈算你的进度。|暂时算不出你跑完了总圈数的多少。")
    yield Entry(
        "ext_lap_pct", "本圈赛道距离进度", _lap_pct,
        _forms("这圈|这一圈|本圈|当前这一圈|我这圈|我这一圈|现在这圈|正在跑的这圈",
               "跑到百分之几了|跑了百分之多少|完成几成了|距离进度多少|跑到哪儿了|已经跑了多远了|"
               "里程走了百分之多少|跑了几成了|进度百分之多少")
        + "|单圈进度|我在赛道百分之几的位置|本圈进度|当前圈进度|这圈跑了多少了",
        _replies("本圈|这一圈",
                 "@跑了{v}。|@距离已完成{v}。|@，你跑到了{v}的位置。|按赛道距离算，@走了{v}。|"
                 "@的里程进度是{v}。|@已跑完全圈的{v}。|按里程看，@已经跑了{v}。|@已走过赛道的{v}。"),
        "还没有你在本圈的位置。|暂时读不到本圈的距离进度。|缺少可靠的赛道位置，没法算这圈跑了多少。")
    yield Entry(
        "ext_current", "本圈已用时间", _current,
        _forms("这圈|这一圈|本圈|当前圈|我这一圈|我这圈|现在这圈|正在跑的这圈",
               "已用多少秒|已经跑了多久|计时多少|到现在用了几秒|目前用了多长时间|跑到几秒了|"
               "现在计时多少秒|用时到多少了|已经用了多少时间")
        + "|本圈计时|这圈计时|这圈跑多久了|当前圈已用时间|这一圈到现在多久了|过线到现在多少秒了",
        _replies("本圈|这一圈",
                 "@已用{v}。|@你已经跑了{v}。|@计时，{v}。|@目前用时为{v}。|"
                 "@到现在用了{v}。|@计时到了{v}。|@已经过去{v}。|@到目前为止，跑了{v}。"),
        "当前圈还没有有效计时。|暂时读不到这圈已经跑了多久。|还没拿到本圈的已用时间。")
    yield Entry(
        "ext_prev", "上上圈成绩", partial(_history, 2, "prev"),
        _forms("上上圈|上上一圈|我上上圈|我上上一圈|我的上上圈|倒数第二个完整圈|刚跑完那圈的前一圈",
               "成绩多少|跑了多久|用了多少秒|用时多少|跑了多少|成绩是多少|计时多少|圈速多少|"
               "是多少秒|跑了几分几秒|圈速是多少")
        + "|上上圈圈速|上上圈成绩|报下上上圈|上上圈多少|上上圈几秒|上上圈跑多快",
        _replies("上上圈|上一圈之前那一圈",
                 "@是{v}。|@的用时为{v}。|@你跑了{v}。|@的成绩是{v}。|"
                 "你@用了{v}。|@计时，{v}。|@的圈速是{v}。|看计时，@是{v}。"),
        "还没有连续两圈的有效成绩。|暂时读不到上上圈的计时。|需要最近两圈都已结算，才能确认上上圈。")
    yield Entry(
        "ext_temp_diff", "机油与冷却液温差", _temp_diff,
        _forms("油温跟水温|水温和油温|油温和水温|水温跟油温|机油温度和水温|水温和机油温度|机油温度跟冷却液温度|冷却液温度和机油温度",
               "差多少度|哪个更高|的温差多少|相差几度|哪个温度高|差几度|相差多少|哪边更热")
        + "|油温比水温高几度|水温比油温高多少|水温油温差|油水温差|油温高还是水温高",
        _replies("油温和水温|水温和机油温度",
                 "@相比，{v}。|看@，{v}。|@，{v}。|比较@，{v}。|"
                 "按现在的@，{v}。|对比@，{v}。|@放在一起看，{v}。|刚读到的@，{v}。"),
        "需要同时读到油温和水温。|还不能比较机油和冷却液的温度。|油温和水温的读数不全。")
    yield Entry(
        "ext_pit_speed_delta", "当前车速与维修区限速差", _pit_speed_delta,
        _forms("当前车速和|我现在的车速跟|现在车速比|我这速度跟|当前时速比|我的车速和",
               "维修区限速|进站限速|站区限速|维修通道限速", "差多少|相差多少公里每小时|差多少公里每小时")
        + "|我比维修区限速高多少|车速比进站限速低多少|我离进站限速差多少|车速和维修区限速差多少",
        _replies("维修区限速|进站限速",
                 "和@相比，{v}。|比起@，{v}。|参照@，{v}。|对照@，{v}。|"
                 "按@比较，{v}。|以@为准，{v}。|和@一比，{v}。|跟@比，{v}。"),
        "还缺车速或维修区限速。|目前没法比较车速和进站限速。|需要同时读到当前车速和站区限速。")
    yield Entry(
        "ext_engine_alert", "发动机警报", _engine_alert,
        _forms("发动机|我的发动机|引擎|我的引擎|这台车的发动机|咱们的引擎|车上的发动机|这车的引擎",
               "报警了吗|有警报吗|有什么警告|现在有没有报警|有报警没|有警告吗|报了什么警|现在有警报没有|有没有报警")
        + "|发动机警告|引擎警报|有没有发动机报警|发动机有没有警告|报一下发动机警报",
        _replies("发动机状态|引擎状态",
                 "@，{v}。|看@，{v}。|当前@，{v}。|根据@，{v}。|"
                 "@显示，{v}。|刚读到的@，{v}。|从@看，{v}。|按当前@，{v}。"),
        "暂时读不到发动机警报。|缺少有效的引擎警告信息。|目前还不能确认发动机有没有报警。")


def _recent(count: int, word: str):
    periods = _forms("最近|近|过去|我最近|刚跑完的|这", f"{word}圈|{count}圈")
    subjects = f"最近{word}圈|过去{word}圈"

    def entry(kind, label, asks, replies, missing):
        return Entry(f"ext_{kind}{count}", f"近{word}圈{label}", partial(_history, count, kind),
                     asks, _replies(subjects, replies), missing.replace("@", word))

    for kind, degree, length in (("fastest_lap", "快", "短"), ("slowest_lap", "慢", "长")):
        yield entry(
            kind, f"最{degree}圈的圈号",
            _forms(periods, "哪圈最快|哪一圈最快|里最快是哪一圈|最快是第几圈|跑得最快的是哪圈|"
                   "最快的圈号|哪一圈用时最短|里第几圈最快|最快的那圈是哪一圈|最快圈是第几圈"
                   .replace("快", degree).replace("短", length)),
            ("@，最快的是{v}。|@里，{v}最快。|看@，{v}用时最短。|"
             "@中，跑得最快的是{v}。|@里，最快成绩出在{v}。|只看@，{v}的用时最短。|"
             "@，你在{v}跑得最快。|@当中，最短用时出现在{v}。").replace("快", degree).replace("短", length),
            ("最近@圈成绩还不齐，没法确定哪圈最快。|缺少连续@圈计时，暂时找不到最快那圈。|"
             "还不能确认近@圈里最快的是第几圈。").replace("快", degree))

    yield entry(
        "vs_avg", "上圈对平均圈速",
        _forms("上圈|上一圈|我上圈|我上一圈|刚跑完那圈", "比最近|比近|比过去",
               f"{word}圈|{count}圈", "平均圈速快多少|平均圈时慢多少|平均用时快几秒|的平均成绩慢几秒|平均成绩快多少秒")
        + "|" + _forms("上圈和|上一圈跟", periods, "平均圈速相差多少|的平均成绩比怎么样|平均圈时差几秒"),
        "和@的平均圈速比，上圈{v}。|上圈和@的平均用时相比，{v}。|@算下来，上圈对比平均圈时，{v}。|"
        "比起@的平均成绩，你上圈{v}。|按照@的平均圈速，你上圈{v}。|"
        "以@的平均用时为准，上圈{v}。|看@，上圈和平均圈速相比{v}。|"
        "对照@的平均圈时，上一圈{v}。",
        "最近@圈成绩不全，还不能和平均圈速比较。|需要连续@圈计时，才能比较上圈和平均圈时。|"
        "暂时算不出上圈跟近@圈平均成绩的差距。")
    yield entry(
        "std", "圈速标准差",
        _forms(periods, "圈速标准差|的圈时标准差|单圈用时的标准差|的用时标准差|圈速的总体标准差",
               "|是多少|多少秒|有多大")
        + "|" + _forms("报一下|算一下", periods, "的圈速标准差|成绩的标准差"),
        "@，圈速标准差是{v}。|@的圈时标准差为{v}。|看@，单圈用时的标准差是{v}。|"
        "按@统计，圈速标准差为{v}。|@的用时，标准差是{v}。|@，圈速的总体标准差是{v}。|"
        "只算@，圈时标准差是{v}。|用@的成绩算，标准差是{v}。",
        "最近@圈的成绩不全，没法算标准差。|还缺连续@圈计时，算不了圈速标准差。|"
        "暂时没有近@圈的用时标准差。")
    yield entry(
        "vs_best", "上圈对这几圈的最快成绩",
        _forms("上圈|上一圈|我上圈|我上一圈|刚跑完那圈", "比最近|比近|比过去",
               f"{word}圈|{count}圈", "最快圈慢多少|最快成绩慢几秒|最快那圈慢多少秒|最好成绩慢了多少|最佳圈慢多少")
        + "|" + _forms("上圈离|上一圈离", periods, "最快圈还差多少|最快成绩差几秒|最好成绩有多远"),
        "上圈和@最快圈比，{v}。|以@最快圈为准，你上圈{v}。|@里，上圈对比最快成绩，{v}。|"
        "比起@的最好成绩，你上圈{v}。|和@最快那圈相比，上圈{v}。|"
        "对照@的最短用时，上一圈{v}。|你上圈和@的最快成绩相比，{v}。|"
        "看@，上一圈跟最快圈比{v}。",
        "需要连续@圈成绩，才能比较上圈和最快圈。|最近@圈的计时不全，暂时比不了最好成绩。|"
        "还不能确认上圈跟近@圈最快成绩的差距。")

    for kind, high, much in (("burn_low", "低", "少"), ("burn_high", "高", "多")):
        yield entry(
            kind, f"最{high}单圈耗油",
            _forms(periods, ("最低油耗|单圈油耗最低多少|最少一圈用几升油|单圈最少耗油多少|最少一圈烧了多少油|"
                             "里耗油最少的一圈用了几升|单圈用油最少多少升|最低的单圈油耗是多少|"
                             "油耗最低的一圈用了多少油|单圈最少烧几升油").replace("低", high).replace("最少", "最" + much)),
            ("@，单圈最低油耗{v}。|@里，单圈最少用了{v}油。|看@，耗油最少的一圈用了{v}。|"
             "@，单圈最少烧了{v}油。|只看@，单圈用油最低{v}。|"
             "@中，用油最少的那圈烧了{v}。|@，每圈用油量最低{v}。|"
             "对比@，单圈最少耗油{v}。").replace("低", high).replace("最少", "最" + much),
            f"最近@圈用油记录不全，找不到最{high}单圈油耗。|需要连续@圈的实测耗油，才能确定单圈最{much}用了多少油。|"
            f"暂时没有近@圈的最{high}单圈耗油量。")
    yield entry(
        "burn_spread", "单圈耗油极差",
        _forms(periods, "油耗极差|油耗波动有多大|单圈油耗相差最大是多少|烧油最多和最少差几升|"
               "单圈用油最多能差多少|油耗最高最低差多少|耗油最多和最少相差多少升|用油量最大相差几升|"
               "每圈油耗最大差值|单圈用油最多相差几升"),
        "@，单圈油耗最多相差{v}。|@最高和最低的单圈耗油量相差{v}。|"
        "看@，用油最多和最少的两圈差了{v}。|@里，单圈用油量的极差{v}。|"
        "比较@，单圈用油最大相差{v}。|@的单圈油耗，高低相差{v}。|"
        "只看@，每圈耗油量最多差{v}。|@，最费油和最省油的两圈相差{v}。",
        "最近@圈的耗油记录不全，没法算最高最低相差多少。|单圈耗油极差需要连续@圈的实测值。|"
        "还没法比较近@圈用油最多和最少的两圈。")
    yield entry(
        "burn_vs_avg", "上圈对平均耗油",
        _forms("上圈|上一圈|我上圈|我上一圈|刚跑完那圈", "比最近|比近|比过去",
               f"{word}圈|{count}圈", "平均多用几升油|平均少烧多少油|平均油耗高多少|平均油耗低多少|平均省了几升油")
        + "|" + _forms("上圈油耗和|上一圈耗油跟", periods, "平均值差多少|的平均油耗相差几升|平均比多用了几升"),
        "比起@的平均油耗，上圈{v}。|和@平均每圈用油量相比，上圈{v}。|"
        "按@平均油耗算，上一圈{v}。|上圈用油跟@的单圈平均值相比，{v}。|"
        "对比@的平均耗油量，你上圈{v}。|看@的平均圈耗，上圈{v}。|"
        "以@的单圈平均油耗为准，上圈{v}。|上圈对照@的平均油耗，{v}。",
        "需要近@圈的完整油耗，才能比较上圈和平均用量。|连续@圈的耗油记录还不全，暂时没法比较。|"
        "上圈跟近@圈平均油耗的差距还算不出来。")


def _rankings(side: str, direction: str):
    car = direction + "车"
    names = f"{car}|{direction}面那辆车|{direction}面那台|{direction}面这辆|{direction}面的车|赛道上的{car}"
    for by_class, metric, label, aliases in (
        (False, "rank_diff", "总排名", "总排名|全场排名|总名次|总榜排名"),
        (True, "class_diff", "组内排名", "组内排名|组别排名|组别名次|组内名次"),
    ):
        asks = (_forms(names, "跟我|和我", aliases, "差几名|相差多少位|差几位|谁靠前")
                + "|" + _forms("我跟|我和", names, aliases, "差几位|相差几名|谁更靠前")
                + "|" + _forms(names, aliases, "比我高几位|比我低几名|跟我差几名|和我差多少位"))
        if by_class:
            asks += "|" + _forms(names, "和我组内差几位|和我组别差几名|跟我在同组差几个名次")
            missing = (f"需要确认你和{car}同组，而且都有组内排名。|"
                       f"暂时无法在同一组别里比较你和{car}的名次。|还不能确认{car}和你在组里差几位。")
        else:
            asks += "|" + _forms(names, "跟我差几个名次|跟我差几名|和我名次差几位|和我排名差几位")
            missing = (f"暂时比不了{car}和你的总排名。|需要你和赛道上{car}的全场排名。|"
                       f"还无法确认{car}和你在总榜上差几位。")
        replies = _replies(f"{car}|你{direction}面那台车",
                           "看#，@{v}。|按#，@{v}。|@的#{v}。|"
                           "比较#，@{v}。|@现在的#{v}。|从#看，@{v}。|"
                           "按现在的#，@{v}。|只看#，@{v}。").replace("#", label)
        yield Entry(f"ext_{side}_{metric}", f"{car}和我的{label}差", partial(_rank_diff, side, by_class),
                    asks, replies, missing)


def _two_neighbors():
    both = "前后车|前车和后车|前车跟后车|我前后这两辆车|我前后两台车|前后这两辆|前后那两台车|前后这两台车"
    yield Entry(
        "ext_nearer", "前后车谁的估计间隔更短", partial(_both, False),
        _forms(both, "哪辆更近|谁离我近|谁离我更近|谁跟我间隔更小|哪个离我近一点|哪辆跟我秒差更小|"
               "谁离我最近|谁跟我更近|和我时间差更小的是谁")
        + "|前车近还是后车近|前面近还是后面近|前后谁更近|我离前车近还是离后车近|前后哪边离我更近",
        _replies("估计秒差|估计的时间间隔",
                 "按@看，{v}。|比较前后车的@，{v}。|看两边的@，{v}。|按@来算，{v}。|"
                 "按目前的@，{v}。|从@看，{v}。|根据前后的@，{v}。|对比两边的@，{v}。"),
        "需要前后两边都有可靠的间隔。|暂时比不出前车和后车谁离你更近。|还没拿到前后两台车的有效秒差。")
    yield Entry(
        "ext_faster_neighbor", "前后车上圈用时对比", partial(_both, True),
        _forms(both, "上圈|上一圈|刚跑完那圈", "谁快|哪个更快|谁用时短|谁跑得快|圈速差多少|用时相差多少秒")
        + "|前车上圈比后车快多少|后车上圈比前车快多少|前车和后车谁上圈更快|上圈前后车谁更快|"
        "上圈前车快还是后车快|比一下前后车的上一圈",
        _replies("前后车|前车和后车",
                 "比较@的上圈成绩，{v}。|@各自的上一圈，{v}。|看@上圈用时，{v}。|"
                 "只比@的上一圈，{v}。|按@各自的上圈计时，{v}。|@上圈相比，{v}。|"
                 "对照@上圈的成绩，{v}。|@比上圈，{v}。"),
        "需要前后车各自的上一圈成绩。|还比不了前后两车的上圈用时。|暂时没拿到前后两台车的有效圈速。")


ENTRIES = (
    *_single(),
    *_recent(3, "三"),
    *_recent(5, "五"),
    *_rankings("ahead", "前"),
    *_rankings("behind", "后"),
    *_two_neighbors(),
)
