"""按对象、时间窗口和询问方式组织口语。这里只生成读数请求，不转换动作指令。"""
from __future__ import annotations

from collections.abc import Iterator
from itertools import product


def _forms(key: str, *slots: str) -> Iterator[tuple[str, str]]:
    for words in product(*(slot.split("|") for slot in slots)):
        yield key, "".join(words)


# 同一组中的谓词必须能与每个名词搭配，避免「胎温几升」等无效组合。
_NUMBER = "多少|是多少|现在多少|有多少|读数多少|报一下|报给我|帮我看一下"
_TEMPERATURE = "多少度|是多少度|有几度|几摄氏度|多少摄氏度|现在几度|大概多少度|几度了"
_RANK = "排第几|在第几位|是第几名|跑在第几|现在第几名|排在第几位|第几了|排多少名"
_LAP = "跑了多少秒|用时多少|多长时间|成绩多少|成绩是多少|用了多久|跑了多久|几分几秒"
_GAP = "隔了几秒|差多远|差了几秒|差多少秒|隔多远|相差几秒|相隔多少秒|间隔多久"
_COMP = "快几秒|慢几秒|快了多少|慢了多少|快多少秒|慢多少秒|快了几秒|慢了几秒"
_AVG = "平均圈速多少|均圈是多少|平均用时多少|平均几分几秒|平均每圈多长时间|平均跑多少秒"
_RECENT = "最近|刚跑完的|过去|近|刚才的|最近这"
_NOUNS = {
    "session_position": "我|咱们|我在总榜上|我全场|我在全场",
    "session_class_position": "我在组里|我在组别里|我在同组|我在本组|我组内|我在这个组别",
}
_READINGS = {
    "session_air": "气温|空气温度|环境温度|外界温度|室外温度|大气温度",
    "session_track_temp": "赛道温度|地面温度|路面温度|赛道地表温度|赛道表面温度|地温|赛道地温",
    "car_water_temp": "水温|发动机水温|引擎水温|冷却液温度|发动机冷却液温度",
    "car_oil_temp": "油温|机油温度|发动机油温|引擎油温|机油温",
}
_METRICS = {
    "car_speed": "车速|当前时速|我的速度|行驶速度|实时车速",
    "car_rpm": "转速|发动机转速|引擎转速|当前转速|实时转速",
    "car_voltage": "电压|电瓶电压|车上的电压|蓄电池电压|电池电压",
    "car_brake_bias": "刹车平衡|刹车比|制动平衡|前后刹车比|刹车前后比|刹车偏置",
    "car_pit_limit": "维修区限速|维修通道限速|进站限速|维修站限速|维修区的速度限制",
    "car_fast_count": "剩余快修次数|剩余快速维修次数|能用的快修次数",
    "session_humidity": "湿度|相对湿度|空气湿度|空气相对湿度|环境湿度",
    "session_wind": "风速|当前风速|场上风速|赛道风速",
    "session_incidents": "事故分|事故点数|事故分数|我的事故点|事故点|我的X数",
    "session_turns": "赛道的弯道数量|这条赛道的弯道数|弯道总数",
    "plan_percent": "剩油百分比|剩余燃油百分比|油表百分比|油量百分比|剩油占比",
    "plan_hour": "瞬时油耗|实时燃油流量|每小时油耗|实时油耗|当前每小时耗油量",
    "plan_need": "剩下赛程的预计耗油量|完赛需要的油量|跑到终点需要的油量",
    "plan_margin": "预计冲线余油|预计完赛剩油|终点预计余油",
    "plan_budget": "每圈燃油预算|完赛的每圈目标油耗|每圈可用油量预算",
    "fuel_burn": "平均圈耗|最近的单圈油耗|单圈油耗|平均每圈油耗|一圈的耗油量",
    "fuel_level": "车上油量|现在的剩油|剩余燃油量|剩余油量|油箱剩油",
    "pace_burn_last": "我上圈的耗油量|上一圈实际油耗|刚跑完那圈的耗油量",
}


def phrases() -> Iterator[tuple[str, str]]:
    for key, subjects in _NOUNS.items():
        yield from _forms(key, subjects, _RANK)
    for key, subjects in _READINGS.items():
        yield from _forms(key, subjects, _TEMPERATURE)
        yield from _forms(key, subjects, "多少|是多少|怎么样")
        yield from _forms(key, "报个|读一下|看一下", subjects)
    for key, subjects in _METRICS.items():
        yield from _forms(key, subjects, _NUMBER)
        yield from _forms(key, "报一下|查一下|告诉我", subjects)
    for key, name in (("car_abs", "ABS|防抱死|防抱死系统"),
                      ("car_tc", "TC|牵引力控制|循迹控制|牵引控制")):
        yield from _forms(key, name, "几档|现在是几档|是多少级|当前档位多少|当前几级|处于哪一档|几级了")
    yield from _forms("car_gear", "现在|车子|变速箱|我现在|当前", "挂的几档|在几档|是几档|几档了|挂几挡")
    yield from _forms("session_position", "我现在|我目前|现在我|我这场|咱现在|我总排名", "第几|排第几|是第几|排第几名|第几位")
    yield from _forms("session_class_position", "同组|我组内|我组别|我在组里|我在组别里", "第几|排第几名|第几名|第几位")
    yield from _forms("pace_burn_last", "我上圈|我上一圈|上圈|上一圈|刚跑完的这圈", "实际用了几升油|耗了几升油|烧了多少油|用掉多少油|消耗了几升油")
    yield from _forms("car_tyre_temp", "胎温多少|轮胎温度多少|报胎温|查一下胎温|四轮胎温多少|胎温怎么样|轮胎温度怎么样")
    yield from _forms("car_tyre_wear", "轮胎磨损怎么样|我的胎磨损怎么样|查一下胎耗|胎耗多少|轮胎磨损多少|轮胎磨耗多少|四条胎还剩多少胎面")
    yield from _forms("car_cold_pressure", "胎压多少|轮胎压力是多少|查一下胎压|胎压读数|四轮胎压多少")
    yield from _forms("session_laps_left", "这场比赛|这场正赛|比赛|离终点|到收旗|本场比赛", "还有几圈|剩几圈|还剩下多少圈|剩下几圈|还要跑几圈")
    yield from _forms("session_time_left", "这场比赛|比赛|到结束|到收旗|本场|这场正赛", "还有几分钟|还剩多长时间|还有多久|剩多少时间|还剩几分几秒")
    yield from _forms("session_completed", "我|我们|我这场|这场我|我已经", "完成了几圈|跑完几圈了|跑了多少个完整圈|过了几个完整圈")
    yield from _forms("session_lap", "我现在|我|现在|目前|我目前|我们", "在跑第几圈|跑到第几圈了|是第几圈|第几圈了")
    yield from _forms("session_total_laps", "这场比赛|正赛|比赛|本场|这场", "总共几圈|全程多少圈|一共跑几圈|总圈数多少")
    yield from _forms("session_flags", "场上|我现在|赛道上|目前|现在", "什么旗|有什么旗号|出的什么旗|是什么旗|亮了什么旗")
    for code, flag in (("yellow","黄旗"), ("blue","蓝旗"), ("green","绿旗"), ("white","白旗"),
                       ("red","红旗"), ("checkered","方格旗"), ("caution","全场黄旗"), ("debris","碎片旗")):
        yield from _forms("session_" + code, "场上有|现在有|出现|正在出|现在是|有", flag, "吗|了吗|了没有")
    yield from _forms("fuel_level", "我车里|现在车上|油箱里|这台车|我们车上", "还有几升油|剩多少升油|有多少油|还有多少燃油|还剩几升")
    yield from _forms("fuel_range", "按这个油耗|这点油|这箱油|剩下的油|现在这些油|就这些油",
                      "能撑多少圈|可以再开几圈|还能坚持几圈|能跑多少个圈|还够跑几圈|够我跑多少圈")
    yield from _forms("fuel_finish", "这一箱油|现在的油量|目前这点油|我车上的油|剩下这些油",
                      "够跑完全程吗|能撑到收旗吗|跑完比赛够不够|能让我跑到终点吗|能完赛吗|能坚持到方格旗吗")
    yield from _forms("fuel_save", "我|接下来|现在|后面这段|我现在|剩下的比赛", "得省油吗|要开始省油吗|需不需要节油|有必要省着油跑吗|用省油吗")
    yield from _forms("last", "我上圈|我上一圈|刚跑完的那圈|我刚结束的这圈|我上个计时圈", _LAP)
    yield from _forms("best", "我最快一圈|我的最佳圈|我个人最快那圈|我这场最快的圈", _LAP)
    for tag, ref in (("vs_best","个人最佳|我的最快圈|我的最好成绩|我的PB"),
                     ("vs_prev","上上圈|上上一圈|再上一圈|之前那一圈")):
        yield from _forms(tag, "上一圈比|我上圈比|刚才那圈比", ref, _COMP)
    for number, word in ((3,"三"), (5,"五")):
        for label, ask in (("fastest", "最快圈用时多少|最快那圈跑了多久|最快圈速多少"),
                           ("slowest", "最慢的一圈多少秒|最慢圈速多少|最慢一圈用时"),
                           ("median", "圈速中位数多少|用时中位数多少|单圈时间的中位数"),
                           ("spread", "最快和最慢差多少|圈速的极差|圈速波动有多大|圈速稳不稳|圈速稳定吗"),
                           ("total", "合计跑了多久|总用时多少|一共多少秒"),
                           ("burn_average", "平均每圈烧几升|平均圈耗多少|平均每圈用了多少油"),
                           ("burn_total", "总共用了几升油|合计烧了多少油|总油耗多少升")):
            yield from _forms(f"pace_{label}{number}", _RECENT, f"{word}圈|{number}圈", ask)
        for label, degree in (("fastest", "最快"), ("slowest", "最慢")):
            yield from _forms(f"pace_{label}{number}", _RECENT, f"{word}圈|{number}圈", "|里|里我", degree,
                              "多少秒|跑了几秒|是几分几秒|跑了多少|的一圈是多少")
        yield from _forms(f"avg{number}", _RECENT, f"{word}圈|{number}圈", _AVG)
    yield from _forms("lap_trend", _RECENT, "三圈|3圈", "在变快吗|是一圈比一圈慢吗|圈速走势如何|圈速怎么变化的")
    for side, name in (("ahead","前车|前面那辆车|我前面那台|前面这辆车|前头那台车|我前面的车"),
                       ("behind","后车|后面那辆车|我后面那台|后面这辆车|后头那台车|我后面的车")):
        yield from _forms(f"{side}_last", name, "上一圈|上圈|刚跑完那一圈", _LAP)
        yield from _forms(f"{side}_best", name, "最好那圈|最快一圈|最佳圈", _LAP)
        yield from _forms(f"{side}_gap", name, "和我|跟我", _GAP)
        yield from _forms(f"{side}_trend", name, "和我的差距在变小吗|离我越来越远了吗|跟我越来越近了吗|跟我距离在拉大吗")
        yield from _forms(f"{side}_vs_me", name, "上圈比我|上一圈比我|比我", _COMP)
        yield from _forms(f"me_vs_{side}", "我比|我上一圈比|上圈我比", name, _COMP)
        yield from _forms(f"pace_{side}_rank", name, _RANK)
        yield from _forms(f"pace_{side}_class_rank", name, "在组内|在他组里|在组别里", _RANK)
        yield from _forms(f"pace_{side}_same_class", name, "和我同组吗|跟我是一个组别吗|和我组别一样吗|跟我是不是同组")
        yield from _forms(f"pace_{side}_completed", name, "完成了几圈|已经跑完几圈了|跑完多少圈了|完成多少圈了")
        yield from _forms(f"pace_{side}_last_vs_best", name, "上一圈比他自己的最佳|上圈比他自己的最快圈", _COMP)
        yield from _forms(f"pace_{side}_best_delta", name, "的最佳圈跟我的最佳圈用时差多少|的最快圈和我最快圈差多少秒")
