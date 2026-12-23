"""赛况、天气和旗号的只读查询。仅报当前快照，赛会宣告与实测量分别处理。"""
from __future__ import annotations

from .qa_spec import Entry
from .telemetry import FLAG_BITS, Snapshot


def _number(value, low, high):
    # 范围比较同时排除 NaN 和无穷。SDK 布尔值不能充当零、一。
    return type(value) in (int, float) and low <= value <= high


def _count(value, low=0, high=9999):
    return type(value) is int and low <= value <= high


def _rank(s, *, in_class=False):
    rank = s.class_position if in_class else s.position
    if not _count(rank, 1, 999):
        return None
    if in_class and _count(s.position, 1, 999) and rank > s.position:
        return None
    return f"第{rank}名"


def _field(s):
    if not _count(s.field_size, 1, 999):
        return None
    if any(_count(pos, 1, 999) and pos > s.field_size for pos in (s.position, s.class_position)):
        return None
    return f"{s.field_size}辆"


def _laps_left(s):
    # 限时赛可能只给哨兵值或未开始的零值。不得以油箱续航或本人圈数替代。
    if not _count(s.laps_remain) or s.session_laps_unlimited:
        return None
    if s.total_laps is not None and not _count(s.total_laps, max(1, s.laps_remain)):
        return None
    if s.source == "irsdk" and s.total_laps is None:
        return None
    if s.session_type == "race":
        if s.session_state in (1, 2, 3) and not s.laps_remain:
            return None
        if s.session_state in (5, 6) and s.laps_remain:
            return None
    return f"{s.laps_remain}圈"


def _total_laps(s):
    if s.session_laps_unlimited is True:
        return "不限圈数" if s.total_laps is None else None
    if _count(s.total_laps, 1):
        return f"{s.total_laps}圈"
    return None


def _duration(value):
    if not _number(value, 0, 604799):
        return None
    if 0 < value < 1:
        return "不到1秒"
    hours, seconds = divmod(round(value), 3600)
    minutes, seconds = divmod(seconds, 60)
    return "".join(f"{n}{unit}" for n, unit in (
        (hours, "小时"), (minutes, "分钟"), (seconds, "秒")) if n) or "0秒"


def _time_left(s):
    total = s.session_time_total_s
    if total is not None and (not _number(total, 1, 604799) or not _number(s.time_remain_s, 0, total)):
        return None
    # 正赛倒计时尚未开始或收旗后，读数可能属于热身 / 冷却阶段。
    if s.session_type == "race" and s.session_state != 4:
        return None
    return _duration(s.time_remain_s)


def _elapsed(s):
    if (s.session_type == "race" and s.session_state == 4
            and _number(s.session_time_total_s, 1, 604799)
            and _number(s.time_remain_s, 0, s.session_time_total_s)):
        # SessionTime 可能包括热身和编队，不能直接当作正赛已用时。
        return s.session_time_total_s - s.time_remain_s
    return None


def _halfway(s):
    if s.session_type != "race" or s.session_state != 4:
        return None
    if _count(s.total_laps, 1) and not s.session_laps_unlimited and _count(s.lap_completed, 0, s.total_laps):
        return ("按你完成的圈数，已到一半" if 2 * s.lap_completed >= s.total_laps
                else "按你完成的圈数，还没到一半")
    elapsed = _elapsed(s)
    if s.session_laps_unlimited is True and s.total_laps is None and elapsed is not None:
        return "按正赛计时，已到一半" if elapsed * 2 >= s.session_time_total_s else "按正赛计时，还没到一半"
    return None


def _track(s):
    name = s.track_name
    if (type(name) is str and 0 < len(name.strip()) <= 90 and name.isprintable()
            and any(ch.isalpha() for ch in name)
            and all(ch.isalnum() or ch in " .,_'’()/&+-–®™" for ch in name)):
        return name.strip()
    return None


_KIND = {"race": "正赛", "practice": "练习赛", "qualify": "排位赛", "warmup": "热身赛"}
_PHASE = {1: "入车准备阶段", 2: "热身阶段", 3: "编队阶段", 4: "正式比赛阶段", 5: "收旗阶段", 6: "冷却阶段"}


def _phase(s):
    return _PHASE.get(s.session_state) if s.session_type == "race" and type(s.session_state) is int else None


_RACE = (
    Entry("session_position", "全场排名", _rank,
          "我第几|我排第几|现在第几名|我现在排在第几位|我的总排名|排名多少|我目前第几名|全场第几|"
          "我在全场排第几|我跑到第几了|我的名次是多少|总榜我在什么位置|我的排名|现在第几位|排在第几|我在第几名",
          "你现在排在全场{v}。|全场排名，你是{v}。|你目前是总榜{v}。|你的总排名是{v}。|"
          "你在全场排{v}。|按全场名次，你是{v}。|总榜上你排{v}。|你在总排名里是{v}。|"
          "目前全场{v}。|你在全场的名次是{v}。",
          "还没拿到你的全场排名。|总排名暂时没出来。|暂时查不到你的全场名次。"),
    Entry("session_class_position", "组别排名", lambda s: _rank(s, in_class=True),
          "组别第几|我组内第几|同组排第几|我在本组排第几名|我组别第几名|我在同组是什么名次|我在组里排第几|"
          "组别排名多少|我在自己组别第几位|本组我的名次|我的组别排名|同级别第几|我的组内排名|本组第几|按组别算我排第几",
          "你在组内排{v}。|组别排名，你是{v}。|你现在是本组{v}。|你在同组车手里排{v}。|"
          "你的组别名次是{v}。|按组别算，你排{v}。|组内{v}。|同组排名是{v}。|"
          "你现在排在本组{v}。|本组的成绩表上，你排{v}。",
          "组别排名还没确认。|暂时读不到你在组内的名次。|目前查不到组别排名。"),
    Entry("session_field", "全场有排名的车辆数", _field,
          "这场有多少辆车|场上一共几台车|有多少辆车参赛|这场有几台车在跑|全场多少台车|有多少辆车有排名|"
          "现在有名次的车有多少|总榜有几台车|有成绩的车有多少|本场一共多少台车|这场比赛多少辆车|参赛车辆有多少",
          "目前有{v}车有排名。|总榜上有{v}车。|已列入排名的有{v}车。|目前能查到{v}车的名次。|"
          "名次表上共有{v}车。|现在有名次的车共{v}。|全场有{v}车列在排名里。|"
          "已排出名次的车辆有{v}。|计入排名的车有{v}。|全场排名里有{v}车。",
          "参赛车辆的排名还不完整。|暂时数不清有排名的车辆。"),
    Entry("session_kind", "当前赛节类型", lambda s: _KIND.get(s.session_type) if type(s.session_type) is str else None,
          "现在是什么赛节|这是什么场次|现在是练习还是排位|这是正赛吗|现在是排位吗|这是练习赛吗|"
          "这节是什么比赛|目前是哪个赛节|这节是热身吗|这是排位赛还是正赛|我现在跑的是什么赛节|这场是练习吗",
          "本赛节是{v}。|现在是{v}。|你在跑的是{v}。|这一节是{v}。|比赛类型是{v}。|"
          "本场属于{v}。|你目前在{v}里。|当前赛节，{v}。|这是{v}。|这一场是{v}。",
          "暂时没读到赛节类型。|等比赛信息更新后再确认场次。"),
    Entry("session_phase", "正赛阶段", _phase,
          "比赛现在到哪个阶段了|比赛开始了吗|现在是编队圈吗|正赛进行到哪个阶段了|已经发车了吗|我们还在编队吗|"
          "现在是不是热身阶段|正赛开始没|比赛到什么阶段了|正赛收旗了吗|现在是冷却阶段吗|正赛状态|当前比赛阶段",
          "目前的比赛状态是{v}。|正赛状态，{v}。|当前阶段，{v}。|现在是{v}。|赛况显示，{v}。|"
          "比赛状态显示，{v}。|本场状态，{v}。|目前处于{v}。|查到的比赛状态是{v}。|现在的赛况是{v}。",
          "还没读到明确的正赛阶段。|当前无法确认正赛进度。"),
    Entry("session_lap", "本人当前圈号", lambda s: f"第{s.lap}圈" if _count(s.lap, 1) else None,
          "现在第几圈|我到第几圈了|这是第几圈|我现在跑到第几圈了|第几圈了|我在跑第几圈|这圈是第几圈|"
          "我的圈号|当前圈号多少|我第几圈|我这第几圈了|我们到第几圈了|跑到第几圈了|第几圈",
          "你现在在跑{v}。|当前是{v}。|你跑到{v}了。|这是你的{v}。|这圈是{v}。|"
          "你目前在{v}。|你的圈号是{v}。|你正在跑的是{v}。|现在跑到{v}。|计圈显示，你在{v}。",
          "还没确认你当前的圈号。|等计圈开始后再查当前圈。"),
    Entry("session_completed", "本人已完成圈数", lambda s: f"{s.lap_completed}圈" if _count(s.lap_completed) else None,
          "我跑完了几圈|已经跑了多少圈|我一共跑完多少圈了|到现在完成了几圈|我跑了几圈了|我已完成的圈数|"
          "我现在跑完几圈了|我完成了多少圈|已跑完多少圈|我跑了多少圈|已完成几圈|我一共过了几圈|我跑完几圈了",
          "你已经跑完{v}。|你完成了{v}。|已完成的圈数是{v}。|你一共跑完了{v}。|"
          "你跑完的圈数是{v}。|这场你已完成{v}。|本场已跑完{v}。|目前你一共完成{v}。|"
          "计圈显示，你完成了{v}。|算上已跑完的，一共{v}。",
          "暂时没有已完成的圈数。|已完成圈数还没更新。"),
    Entry("session_laps_left", "赛节剩余圈数", _laps_left,
          "比赛还剩几圈|比赛还有多少圈|这场还剩多少圈|剩余圈数|还剩几圈|还有几圈|这场还有几圈结束|"
          "还要跑几圈才结束|还剩下多少圈|到终点还剩几圈|距离结束还有几圈|我还得跑几圈|咱还有几圈才收车|还要几圈完赛",
          "比赛还剩{v}。|赛程还剩{v}。|本场剩余{v}。|目前还剩{v}比赛。|"
          "比赛显示还剩{v}。|剩余圈数是{v}。|本赛节还剩{v}。|计圈显示还剩{v}。|"
          "按比赛读数，还剩{v}。|剩下的赛程是{v}。",
          "暂时没有可靠的剩余圈数，可以查剩余时间。|比赛没给出确定的剩余圈数。|还不能确认比赛剩几圈。"),
    Entry("session_total_laps", "赛节总圈数", _total_laps,
          "这场总共多少圈|这场有圈数限制吗|本场总圈数|整场比赛多少圈|比赛一共跑几圈|这场是不限圈数吗|"
          "这场比赛一共多少圈|这个赛节一共几圈|总共要跑多少圈|全程要跑几圈|这场定了多少圈|这场是限圈的吗",
          "本场赛制是{v}。|比赛圈数设为{v}。|本场圈数是{v}。|这场的圈数设置是{v}。|"
          "赛程显示，{v}。|这场比赛，{v}。|赛节圈数设定为{v}。|本场的圈数安排是{v}。|"
          "比赛设定，{v}。|全程圈数设置为{v}。",
          "还没读到本场的圈数设置。|总圈数暂时无法确认。"),
    Entry("session_time_left", "赛节剩余时间", _time_left,
          "比赛还剩多久|比赛还剩多少时间|还剩多长时间|还剩几分钟|还有几分钟结束|还剩多少时间|现在还剩多久|"
          "剩余时间|倒计时还剩多久|这场还有多长时间|距离结束还有多久|比赛还有多久结束|比赛时间还剩多少|离结束还有几分钟|还剩多久",
          "比赛时间还剩{v}。|倒计时还剩{v}。|剩余时间是{v}。|本赛节还剩{v}。|"
          "计时还剩{v}。|本场还剩{v}。|目前倒计时显示{v}。|剩下的比赛时间是{v}。|"
          "按比赛计时，还剩{v}。|赛节剩余时间，{v}。",
          "暂时没有可靠的赛节倒计时。|当前读不到比赛剩余时间。"),
    Entry("session_duration", "赛节规定时长",
          lambda s: _duration(s.session_time_total_s) if _number(s.session_time_total_s, 1, 604799) else None,
          "这场比赛一共多长时间|这场总共几分钟|比赛总时长|这场是几分钟的比赛|本场规定时长|这节一共多长时间|"
          "赛节时长|这场限时多少分钟|这场比赛限时多久|这场时间上限是多少|本节规定时间多长|比赛一共多少分钟",
          "本赛节规定时长是{v}。|这场限时{v}。|总时长设为{v}。|这一节的时长是{v}。|"
          "赛节时长设定为{v}。|本场规定时间是{v}。|这场的时间上限是{v}。|比赛限时{v}。|"
          "按赛节安排，一共{v}。|本场的时间设置是{v}。",
          "没读到本节的时间上限。|暂时查不到规定时长。"),
    Entry("session_elapsed", "正赛已用时间", lambda s: _duration(_elapsed(s)),
          "正赛已经开始多久了|比赛过去几分钟了|正赛已经跑了多久|开赛多久了|比赛已用时间|比赛已经进行了多久|"
          "这场比赛过去多长时间了|正赛过了几分钟|比赛开了多久|正赛到现在多长时间|计时已经走了多久|开赛到现在几分钟了",
          "正赛计时已过{v}。|比赛计时走了{v}。|正赛已进行{v}。|这场已经跑了{v}。|"
          "从正赛计时开始，过了{v}。|正赛已用时{v}。|按倒计时算，已过{v}。|"
          "比赛用时已到{v}。|正赛开始到现在过了{v}。|按比赛时钟算，已跑了{v}。",
          "正赛起始时间还不能确认。|还缺正赛计时数据，算不出已用时间。"),
    Entry("session_halfway", "赛程是否过半", _halfway,
          "比赛过半了吗|我们到一半了吗|这场跑了一半了吗|赛程过半了没|现在到半程了吗|比赛已经过半了没|"
          "我已经跑过一半了吗|这场比赛到半程没|正赛到中点了吗|我跑完一半了吗|现在赛程过半了吗|比赛到一半了吗",
          "{v}。|当前进度，{v}。|这场比赛，{v}。|本场赛程，{v}。|正赛进度，{v}。|"
          "目前的赛况是，{v}。|这一场，{v}。|赛程进度，{v}。",
          "还不能确认赛程是否过半。|缺少赛程进度，暂时判断不了半程。"),
    Entry("session_track", "赛道名称", _track,
          "这是什么赛道|我在哪条赛道|现在跑的赛道叫什么|赛道名|这里是哪条赛道|这场跑哪个赛道|这条赛道叫什么名字|"
          "场地名字是什么|比赛在哪个赛道|赛道名称|今天跑的是哪个赛道|这条赛道叫啥",
          "本场赛道是{v}。|你在{v}。|这条赛道叫{v}。|场地名称，{v}。|本场在{v}。|"
          "赛道名是{v}。|目前跑的是{v}。|比赛场地是{v}。|你现在跑的赛道是{v}。|这里是{v}。",
          "没读到赛道名称。|这条赛道的名字暂时查不到。"),
    Entry("session_turns", "赛道弯道数", lambda s: f"{s.track_num_turns}个弯" if _count(s.track_num_turns, 1, 499) else None,
          "这条赛道多少个弯|一圈有几个弯|赛道一共有多少个弯道|这赛道几个弯|全程有几个弯道|这里一圈多少个弯|"
          "赛道弯道数|弯道总数|这条赛道的弯道数量|整圈几个弯|这条赛道有多少弯|跑一圈要过几个弯",
          "这条赛道有{v}。|一圈共有{v}。|这里一圈有{v}。|赛道共有{v}。|跑一圈要过{v}。|"
          "整圈算下来是{v}。|弯道数量，{v}。|赛道资料里标了{v}。|这里总共有{v}。|这条赛道一圈是{v}。",
          "赛道资料里缺少弯道总数。|暂时没查到这里有几个弯。"),
    Entry("session_incidents", "本人本场事故点", lambda s: f"{s.incident_count}点" if _count(s.incident_count) else None,
          "我有几个事故点|我的事故点是多少|我这场几叉了|现在几叉|我有几x|我几个叉了|我累计多少事故点|"
          "个人事故点|我多少x了|我这场事故分多少|我现在几叉了|事故点多少|我现在几X|我累计了几个叉|我现在几差了",
          "你本场的事故分累计{v}。|你本人的事故点是{v}。|个人事故点，{v}。|"
          "你的事故点累计到{v}。|目前你的事故分是{v}。|你这场的事故点是{v}。|"
          "按个人记录，事故点共{v}。|本场个人事故点合计{v}。|你现在的事故点是{v}。|"
          "你在这一场的事故分是{v}。",
          "没拿到你的个人事故点。|你的事故点记录暂时读不到。"),
)

_SKIES = {0: "晴朗", 1: "局部多云", 2: "大部分多云", 3: "阴天"}
_RUBBER = {
    "clean": "很少", "low usage": "较少", "moderately low usage": "偏少",
    "moderate usage": "适中", "moderately high usage": "偏多",
    "high usage": "较多", "extensive usage": "很多",
}


def _rounded(value):
    return f"{round(value, 1) or 0:g}"


def _temperature(value):
    return f"{_rounded(value)}度" if _number(value, -60, 100) else None


def _difference(s):
    if _temperature(s.air_temp) and _temperature(s.track_temp):
        diff = round(s.track_temp - s.air_temp, 1)
        if not diff:
            return "基本相同"
        return f"{'高' if diff > 0 else '低'}{abs(diff):g}度"
    return None


def _percentage(value):
    if not _number(value, 0, 1):
        return None
    if 0 < value < .001:
        return "不到0.1%"
    return f"{_rounded(value * 100)}%"


def _wetness(s):
    # 与 Snapshot 口径一致。赛会宣告湿地优先，宣告为否则仍要检查路面读数。
    if s.declared_wet is True:
        return "赛会已宣告湿地"
    if type(s.track_wetness) is int:
        return s.wetness_label()
    return None


def _weather(s):
    air, track = _temperature(s.air_temp), _temperature(s.track_temp)
    if not (air and track):
        return None
    summary = [f"气温{air}", f"赛道温度{track}"]
    if level := _percentage(s.precip):
        summary.append(f"降水强度{level}")
    if surface := _wetness(s):
        summary.append(surface)
    return "，".join(summary)


def _metric(key, name, read, asks, alias):
    return Entry(
        f"session_{key}", name, read, asks,
        f"{name}是{{v}}。|当前{alias}{{v}}。|{name}读数是{{v}}。|目前{alias}是{{v}}。|"
        f"最新的{name}是{{v}}。|{alias}，{{v}}。|现在的{name}是{{v}}。|"
        f"这边看到的{alias}是{{v}}。|遥测显示，{name}{{v}}。|{alias}目前为{{v}}。",
        f"还没读到{name}。|暂时无法确认{alias}。|当前没有可靠的{name}读数。")


_WEATHER = (
    _metric("air", "气温", lambda s: _temperature(s.air_temp),
            "气温多少|现在气温几度|环境温度|外面多少度|气温|空气温度多少|今天气温多少度|现在外面几度|"
            "天气多少度|环境温度是多少|场外气温|气温多少度|外面温度有多高|空气多少度|气温怎么样", "空气温度"),
    _metric("track_temp", "赛道温度", lambda s: _temperature(s.track_temp),
            "赛道温度多少|地温多少|赛道几度|路面多少度|现在赛道温度|地表温度|路面温度几度|赛道温度是多少|"
            "地温多少度|赛道表面多少度|地面几度|现在地温|路温多少|赛道有多热|路面温度|赛道温度", "地温"),
    Entry("session_temp_diff", "赛道与气温之差", _difference,
          "地温比气温高多少|气温和地温差几度|赛道和空气温差|赛道温度和气温差多远|地温气温差多少|地温和气温一样吗|"
          "赛道比空气热几度|地温比气温低多少|赛道温度比气温高几度|路面和空气差多少度|哪个高气温还是地温|路面比空气热多少",
          "与气温相比，地温{v}。|赛道温度和气温相比，{v}。|跟气温相比，路面温度{v}。|和气温相比，地温{v}。|"
          "比起空气温度，赛道温度{v}。|地温跟气温比，{v}。|跟气温比，赛道温度{v}。|"
          "与空气温度相比，路面温度{v}。|和气温比起来，赛道表面温度{v}。|地温和气温相比，{v}。",
          "地温和气温没读全，暂时算不出温差。|要等两项温度都更新再比。"),
    Entry("session_weather", "天气概况", _weather,
          "天气怎么样|现在天气如何|今天天气怎么样|报个天气|天气情况|现在是什么天气|当地天气怎么样|现场天气|天气|"
          "这场天气如何|这边天气好吗|天气概况|现在的天气情况|赛道这边天气如何|这场天气情况",
          "目前{v}。|现场天气，{v}。|天气读数，{v}。|天气情况是，{v}。|本场天气，{v}。|"
          "现在的天气，{v}。|最新读数，{v}。|赛道这边，{v}。|目前测到的情况是，{v}。|{v}。",
          "气温和赛道温度还没读全。|天气数据不完整，稍后再查。"),
    _metric("wind", "风速",
            lambda s: f"每秒{_rounded(s.wind_vel)}米" if _number(s.wind_vel, 0, 100) else None,
            "风速多少|风有多大|风速|现在风大吗|风速每秒几米|赛道风速多少|外面有风吗|风速多快|"
            "现在的风速|现在刮多大风|起终点风速|这场风大不大|现在风速是多少|风速怎么样", "起终点风速"),
    _metric("humidity", "相对湿度", lambda s: _percentage(s.relative_humidity),
            "湿度多少|空气湿度|湿度是多少|现在空气湿度有多高|相对湿度几成|空气潮湿吗|相对湿度是多少|"
            "空气湿度多少|湿度高吗|环境湿度|空气里湿度有多少|天气湿度|湿度百分之多少", "空气湿度"),
    _metric("skies", "天空状况", lambda s: _SKIES.get(s.skies) if type(s.skies) is int else None,
            "天上云多吗|现在晴天吗|现在是晴天还是阴天|云量如何|天空状况|今天阴天吗|现在是不是多云|"
            "天上有没有云|天晴吗|天阴了吗|天空现在怎么样|云多不多|今天的云量", "天况"),
    _metric("rain", "降水强度", lambda s: _percentage(s.precip),
            "现在下雨吗|下雨了吗|雨有多大|现在雨大吗|降水强度|降雨强度多少|雨还在下吗|现在有没有下雨|"
            "这会儿下雨没|目前降水情况|降雨强度怎么样|现在有雨吗|还下雨吗|降水强度多少|雨大不大", "降雨强度"),
    Entry("session_wetness", "赛道干湿", _wetness,
          "路面干了吗|赛道湿不湿|赛道是干地还是湿地|现在干地还是湿地|赛道干湿|路面湿吗|现在是湿地吗|"
          "这条赛道干不干|赛道干湿情况|赛道还是湿的吗|现在路面干不干|地面是不是湿的|路面是干的还是湿的|赛道湿度|干地吗",
          "当前赛道状况，{v}。|路况信息，{v}。|目前赛道干湿情况，{v}。|赛道状态，{v}。|"
          "现在的路面信息，{v}。|干湿情况，{v}。|最新赛道状态，{v}。|路况显示，{v}。|"
          "目前的赛道信息，{v}。|赛道干湿读数，{v}。",
          "暂时无法确认赛道干湿。|路面干湿数据还没出来。"),
    Entry("session_declared_wet", "赛会湿地宣告",
          lambda s: ("已宣布湿地" if s.declared_wet else "未宣布湿地") if type(s.declared_wet) is bool else None,
          "赛会宣布湿地了吗|有湿地宣告吗|官方宣布湿地了没|湿地宣告|现在宣布湿地了吗|比赛方宣布湿地了吗|"
          "赛会有没有判定湿地|湿地公告出了没|赛会发布湿地声明了吗|赛会宣告湿地了吗|官方宣布湿地了吗|有湿地公告吗",
          "赛会{v}。|官方{v}。|目前赛会{v}。|按最新赛会信息，{v}。|湿地宣告状态，{v}。|"
          "当前官方{v}。|赛会信息显示，{v}。|这场比赛，赛会{v}。|按官方记录，{v}。|赛会通报，{v}。",
          "暂时没读到湿地宣告状态。|还不能确认赛会是否宣布湿地。"),
    _metric("rubber", "路面橡胶量",
            lambda s: _RUBBER.get(s.track_rubber.strip().casefold()) if type(s.track_rubber) is str else None,
            "路面橡胶多吗|赛道上胶情况|路面橡胶状态|赛道铺胶程度|赛道积胶多不多|赛道橡胶量|现在路面上胶多吗|"
            "赛道上橡胶多不多|赛道有多少橡胶|路面橡胶多不多|目前赛道积胶情况|赛道有多少积胶", "赛道积胶量"),
)

# 只有明示的旗号位可用于查询。黄旗与全场黄旗分开，旗号不推断圈数、事故原因或驾驶指令。
_FLAG_NAMES = (
    ("red", "红旗"), ("checkered", "方格旗"), ("caution", "全场黄旗"), ("caution_waving", "全场黄旗"),
    ("yellow", "黄旗"), ("yellow_waving", "黄旗挥动"), ("debris", "碎片旗"), ("blue", "蓝旗"),
    ("white", "白旗"), ("black", "黑旗"), ("repair", "维修旗"), ("furled", "卷起的黑旗"),
    ("disqualify", "取消资格标志"), ("one_lap_to_green", "绿旗前一圈提示"),
    ("green_held", "绿旗暂缓"), ("green", "绿旗"),
)


def _flags_known(s):
    return s.session_flags_known is True and _count(s.session_flags, 0, 0xFFFFFFFF)


def _flags(s):
    if not _flags_known(s):
        return None
    # SDK 还把发车灯和可维修状态放在同一个位域。它们本身不是赛道旗号。
    if not s.session_flags & ~0xF0040000:
        return "未显示旗号"
    active = dict.fromkeys(name for key, name in _FLAG_NAMES if s.session_flags & FLAG_BITS[key])
    return "、".join(active) if active else None


def _flag(key, label, bits, other_asks):
    mask = 0
    for bit in bits.split():
        mask |= FLAG_BITS[bit]

    def read(s):
        if not _flags_known(s):
            return None
        return "已显示" if s.session_flags & mask else "未显示"

    return Entry(
        f"session_{key}", f"{label}信号", read,
        f"现在是{label}吗|有{label}吗|出{label}了吗|现在有没有{label}|{label}亮了吗|"
        f"现在有{label}没|{label}还在吗|目前是{label}吗|{label}状态|{label}出了没|"
        f"当前有{label}吗|{label}呢|{other_asks}",
        f"目前{{v}}{label}。|现在{{v}}{label}信号。|{label}，{{v}}。|当前{label}{{v}}。|"
        f"赛会{{v}}{label}。|{label}信号{{v}}。|最新旗号里，{{v}}{label}。|"
        f"按比赛读数，{{v}}{label}。|当前{{v}}{label}提示。|赛会信息里，{{v}}{label}。",
        f"还没收到旗号数据，不能确认{label}。|目前无法确认{label}信号。|暂时读不到{label}状态。")


_FLAGS = (
    Entry("session_flags", "当前旗号", _flags,
          "现在是什么旗|现在什么旗|目前赛道上是什么旗|现在有旗吗|赛会旗号|场上出什么旗了|旗号是什么|"
          "现在举的什么旗|现在是什么旗帜|出了什么旗|旗语是什么|现在有什么旗号|赛道旗号|现在什么棋|现在旗号",
          "当前旗号，{v}。|赛道旗号显示，{v}。|现在的旗号是，{v}。|赛会旗号，{v}。|"
          "旗号信息，{v}。|目前看到的是，{v}。|当前旗号状态，{v}。|旗号读数，{v}。|"
          "现在的旗号信息，{v}。|场上旗号，{v}。",
          "暂时无法确认当前旗号。|没读到可识别的旗号信息。"),
    _flag("yellow", "黄旗", "yellow yellow_waving caution caution_waving",
          "有黄旗警示吗|现在黄旗吗|现在有黄旗吗|黄旗还亮着吗|黄旗了吗"),
    _flag("caution", "全场黄旗", "caution caution_waving", "现在是不是全场黄旗|全场黄了吗|现在是全黄吗"),
    _flag("blue", "蓝旗", "blue", "我收到蓝旗了吗|有给我蓝旗吗|我有蓝旗吗|我吃蓝旗了吗"),
    _flag("green", "绿旗", "green", "绿旗挥了没|赛道绿旗了吗|绿旗了吗|现在绿旗吗"),
    _flag("red", "红旗", "red", "红旗了吗|比赛是红旗状态吗|现在红旗吗"),
    _flag("white", "白旗", "white", "白旗挥了没|比赛白旗了吗|现在白旗了吗"),
    _flag("checkered", "方格旗", "checkered", "有格子旗吗|出方格旗了没|黑白格旗出来了吗|挥格子旗了吗"),
    _flag("debris", "碎片旗", "debris", "有碎片警告吗|赛道有碎片警示吗|有赛道杂物旗吗"),
)

ENTRIES = _RACE + _WEATHER + _FLAGS
