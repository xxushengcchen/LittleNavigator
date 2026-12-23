"""口语问法补全。按读数口径分别列出可互换的主语、参照、时间和谓语。

仅在完整句命中时使用。同一组内的每种搭配都必须能用同一条答案回答。
"""
from __future__ import annotations

from collections.abc import Iterator

from .qa_phrases import _forms

_Questions = Iterator[tuple[str, str]]
_TIME = "成绩几分几秒|耗时多少秒|跑了几分几秒|用了多长时间|成绩是多少秒|用时几分几秒|跑了多长时间|计时多少秒"
_DIFF = "快了多少秒|慢了多少秒|快了几秒钟|慢了几秒钟|用时相差几秒|用时多了几秒|用时少了几秒|跑得快了多少"
_MY_LAST = "我上圈|我上一圈|我刚才那圈|我刚过线的那圈|我刚跑完那圈|我刚结束的计时圈"
_THEIR_LAST = "上圈|上一圈|刚结束那圈|刚过线的那圈|上一个计时圈|刚跑完的那圈"
_BEST = "的最快圈|的最佳单圈|的最快单圈|的最佳圈|这场的最快圈"
_RANK = "目前是第几名|排到了第几位|现在第几位|排在多少名|排第几位|名次是多少"


def _neighbours() -> _Questions:
    # 对象是赛道上的邻车，不能用名次相邻、同组、领跑等条件代替方向。
    for side, pos in (("ahead", "前"), ("behind", "后")):
        car = (f"{pos}车|我{pos}面那辆车|我{pos}方那台车|{pos}边那台|{pos}头那辆|"
               f"我{pos}面这台车|我{pos}边这辆|{pos}方那辆车|"
               f"离我最近的{pos}车|{pos}面那台车")
        together = "我和|我跟"
        yield from _forms(f"{side}_last", car, _THEIR_LAST, _TIME)
        yield from _forms(f"{side}_best", car, _BEST, _TIME)
        # 比较的主语决定回答中“快、慢”的方向。最佳圈和上一圈分开。
        yield from _forms(f"{side}_vs_me", car, _THEIR_LAST, "比我", _DIFF)
        yield from _forms(f"me_vs_{side}", _MY_LAST, "比", car, _DIFF)
        yield from _forms(f"{side}_vs_me", car, "上圈用时|上圈的圈速|上一圈的成绩",
                          "跟我比差几秒|跟我的相差多少秒|比我的快多少|比我的慢多少")
        yield from _forms(f"me_vs_{side}", "我上圈用时|我上一圈的成绩|我上圈的圈速",
                          "跟|和", car, "差几秒|相差多少秒|比谁快")
        yield from _forms(f"{side}_gap", together, car,
                          "间隔几秒钟|时间差有多少|现在隔了多少秒|还差几秒钟|秒差是多少|差距有几秒")
        yield from _forms(f"{side}_gap", car, "离我|距我", "有几秒|还有多少秒|有多少秒钟|大概几秒")
        yield from _forms(f"{side}_trend", together, car, "的秒差|之间的差距",
                          "在收窄吗|有拉大吗|变小了没|在扩大吗|在增大还是减小")
        yield from _forms(f"pace_{side}_gap_rate", together, car, "的秒差|之间的差距",
                          "每秒变动多少|每秒少了多少|每秒扩大了多少|一秒钟变化多少|每秒缩小多少秒")
        yield from _forms(f"pace_{side}_rank", car, "在总榜|在全场|在全场排名里", _RANK)
        yield from _forms(f"pace_{side}_class_rank", car, "在自己的组别里|在同级别里|在它那组", _RANK)
        yield from _forms(f"pace_{side}_same_class", car,
                          "和我是同一组吗|跟我一个级别吗|也在我们组吗|和咱们同组吗|属于我这个组别吗|跟我同级别吗")
        yield from _forms(f"pace_{side}_completed", car,
                          "累计跑完几圈|现在完成了多少圈|跑完了多少个整圈|完成的圈数是多少|已经跑完多少个整圈")
        yield from _forms(f"pace_{side}_best_delta", car, _BEST, "比我的", _DIFF)
        yield from _forms(f"pace_{side}_best_delta", together, car,
                          "的最快圈|的个人最佳|的最佳圈速", "相差多少秒|用时差几秒|谁更快|相差几秒钟")
        yield from _forms(f"pace_{side}_last_vs_best", car, _THEIR_LAST,
                          "比自己的最快圈|比自己的最佳成绩", _DIFF)


def _windows() -> _Questions:
    yield from _forms("last", _MY_LAST, _TIME)
    yield from _forms("best", "我这场的最快圈|我的最佳单圈|这节我跑得最快那圈|我本场最快的一圈", _TIME)
    yield from _forms("vs_best", _MY_LAST, "比我的最佳圈|比我最快那圈|比自己的最佳成绩|比我这场的最佳圈速", _DIFF)
    yield from _forms("vs_prev", _MY_LAST, "比上上圈|比再往前那圈|比再上一圈", _DIFF)
    yield from _forms("pace_burn_last", _MY_LAST,
                      "烧掉多少升油|用掉了几升油|用油几升|消耗了多少升燃油|油耗多少升|烧了几升油|耗油量是多少")
    yield from _forms("pace_burn_delta", _MY_LAST, "比上上圈|比再往前那圈",
                      "多烧了多少油|少烧几升油|耗油多了多少|省了多少升油|多用几升油|耗油多还是少")
    yield from _forms("pace_burn_delta", "最近两圈|我刚跑完的两圈|上圈和上上圈|我过去两圈",
                      "耗油量差几升|油耗差了多少升|用油相差多少|哪圈用的油少|哪圈更费油")
    for count, word in ((3, "三"), (5, "五")):
        span = (f"最近{word}圈|刚跑完的{word}圈|最近{word}个计时圈|过去{word}圈|"
                f"近{word}圈|刚过去的{word}圈|最近这{word}圈|刚才那{word}圈")
        for label, quality in (("fastest", "快"), ("slowest", "慢")):
            yield from _forms(f"pace_{label}{count}", span,
                              f"里最{quality}那圈|中最{quality}的一圈|我跑得最{quality}那圈", _TIME)
        yield from _forms(f"avg{count}", span, "平均下来每圈|我平均一圈|平均一个计时圈|平均一圈", _TIME)
        yield from _forms(f"pace_spread{count}", span, "最快跟最慢|用时最长和最短的两圈|最快圈和最慢圈|最快和最慢那圈",
                          "相差几秒|相差了多少秒|之间相差多少|能差多少秒|有几秒的差距")
        yield from _forms(f"pace_median{count}", span,
                          "单圈用时的中位数|圈速的中位数|单圈成绩的中位数|按圈速排在中间的成绩",
                          "是几分几秒|是多少秒|有多少|是多少|几秒钟")
        yield from _forms(f"pace_total{count}", span, "我一共|加在一起|我总共|加起来",
                          "用了多长时间|跑了几分几秒|花了多久|用时多少秒|跑了多少秒|用了多少时间")
        yield from _forms(f"pace_burn_average{count}", span, "我平均一圈|算下来每圈|平均一个计时圈|平均每圈",
                          "烧了多少升油|用了几升油|耗油多少升|用掉了多少油|用掉多少升燃油|消耗多少燃油")
        yield from _forms(f"pace_burn_total{count}", span, "我一共|我总共|合起来",
                          "用了多少升油|耗了几升油|用掉多少油|消耗多少燃油|烧了多少升油|油耗是多少升")
        if count == 3:
            yield from _forms("lap_trend", span,
                              "我的圈速|我的单圈成绩",
                              "在变快吗|是一圈比一圈慢吗|有变快吗|怎么变的|有变慢的趋势吗")


def _session() -> _Questions:
    yield from _forms("session_position", "我在全场|我在总榜|我在总排名里|我在所有车里", _RANK)
    yield from _forms("session_class_position", "我在自己组里|我在这个级别|我在同组车里|我在组别榜上", _RANK)
    yield from _forms("session_field", "总榜上|全场排名里|本场的排名表里|总排名里|现在的名次表上",
                      "有几台车|列了多少辆车|能看到几辆车|有多少辆赛车|总共有多少台车|一共几辆")
    yield from _forms("session_kind", "我们现在跑的|眼下跑的|当前这个赛节|这会儿跑的|这节比赛",
                      "是什么类型|是练习吗|是排位吗|是正赛吗|是练习还是排位|是排位还是正赛")
    yield from _forms("session_phase", "正赛现在|这场比赛|这场正赛|本场正赛|比赛目前",
                      "处在哪个阶段|到编队阶段了吗|还在热身吗|已经正式发车了吗|进入收旗阶段了吗|到冷却阶段了吗")
    race = "这场比赛|本场比赛|这节比赛|这场正赛|本场正赛|本赛节"
    yield from _forms("session_lap", "我这场|我这节|我眼下|我这会儿", "正在跑第几圈|已经到第几圈了|当前是第几圈|圈号是多少")
    yield from _forms("session_completed", "我这场|我这节|我到现在|到目前为止我",
                      "跑完了多少圈|跑了几个整圈|完成的圈数是多少|一共完成了几个整圈")
    yield from _forms("session_laps_left", race,
                      "距离结束还剩几圈|到收旗还有几圈|剩余圈数是多少|还要再跑多少圈|还有多少圈结束")
    yield from _forms("session_total_laps", race,
                      "赛程一共多少圈|规定跑多少圈|总共安排了几圈|赛程是几圈|总共要跑多少圈")
    yield from _forms("session_time_left", race,
                      "倒计时还剩多久|还有几分钟结束|剩余时间是多少|倒计时还剩多少秒|离结束还有多长时间")
    yield from _forms("session_duration", race,
                      "规定时长是多少|总时长是几分钟|安排了多长时间|全程定了多久|限时多少分钟|一共规定跑多久")
    yield from _forms("session_elapsed", "从正赛开始|从比赛开始|从正式发车|从开赛|从正赛开始计时",
                      "到现在有几分钟|到现在过了多久|算起过了多少秒|到现在已经跑了多久|算起过去几分几秒")
    yield from _forms("session_halfway", race,
                      "过半程了吗|已经过半了吗|到一半了没有|到半程了没|进度过半了吗|跑完一半了吗")
    yield from _forms("session_track", "这场|本赛节|这站|我们现在|我这场|这次比赛",
                      "在哪条赛道|在哪个赛车场|跑的是哪条赛道|跑的赛道叫什么|跑的赛道名称是什么")
    yield from _forms("session_turns", "这条赛道|目前这条赛道|这站的赛道|这场跑的赛道",
                      "一圈多少个弯|有几处弯道|总共有几个弯|要过多少个弯|一共有几道弯")
    yield from _forms("session_incidents", "我这场|我这节|我到现在|本赛节我|这场比赛我",
                      "累计多少事故点|已经吃了多少个X|一共多少X了|事故分累计多少|拿了多少事故分")
    yield from _forms("session_flags", "赛道上|我这里|这会儿|比赛画面上|目前场上",
                      "亮的什么旗|显示什么旗号|挂了什么旗|出的是哪种旗|现在显示哪面旗")
    for key, flag in (("yellow", "黄旗"), ("blue", "蓝旗"), ("green", "绿旗"),
                      ("white", "白旗"), ("checkered", "方格旗"), ("red", "红旗"),
                      ("caution", "全场黄旗"), ("debris", "碎片旗")):
        yield from _forms(f"session_{key}", "目前|场上|赛道上|我这里|这会儿",
                          "有没有出|有没有显示|有没有亮", flag)
        yield from _forms(f"session_{key}", flag, "信号亮了吗|还在显示吗|图标亮了没|信号还在吗")


def _weather() -> _Questions:
    where = "赛道这边|比赛现场|赛车场这边|场上|这边|赛道上"
    yield from _forms("session_air", where, "的气温|的空气温度|的环境温度", "几度|有多少度|多少摄氏度")
    yield from _forms("session_track_temp", where, "的地温|的路面温度|的地表温度", "几度|有多少度|多少摄氏度")
    yield from _forms("session_temp_diff", "赛道温度|路温|地温|路面温度|赛道表面温度",
                      "比气温高了几度|比空气温度低几度|和气温相差多少度|跟气温差几度|比气温热多少度|跟空气温度的差值是多少")
    yield from _forms("session_weather", where, "天气什么情况|天气怎么样|现在天气如何|天气读数怎么样|气象情况如何")
    yield from _forms("session_wind", where, "风速每秒几米|风有多大|风速多少米每秒|测的风速是多少")
    yield from _forms("session_humidity", where, "空气湿度百分之几|相对湿度多少|空气湿度有多高|空气相对湿度是多少")
    yield from _forms("session_skies", where,
                      "云多不多|是阴天还是晴天|多云吗|天空有多少云|现在是晴天吗|天阴不阴")
    yield from _forms("session_rain", where,
                      "雨下得大吗|还在下雨吗|降水强度百分之几|降雨强度有多大|现在有降水吗|下雨没有")
    yield from _forms("session_wetness", "这条赛道|赛道表面|赛道的路面|地面|赛道路面",
                      "还是干地吗|现在湿不湿|干湿状况如何|干了没|是干的还是湿的|现在有多湿")
    yield from _forms("session_declared_wet", "赛会|官方|赛事官方|赛事方|主办方",
                      "已经宣布湿地了吗|发布湿地通告了吗|有没有宣布湿地|认定湿地了吗|发湿地公告了吗|有湿地声明吗")
    yield from _forms("session_rubber", "赛道上|地面上|路面上|当前这条赛道上|这条赛道上",
                      "积的橡胶多不多|橡胶量怎么样|铺的胶多吗|橡胶量大吗|积了多少橡胶|有多少轮胎留下的橡胶")


def _car() -> _Questions:
    yield from _forms("car_speed", "我这会儿|我现在|这辆车|咱们现在|我的车",
                      "每小时几公里|时速多少公里|速度是多少公里每小时|跑到多少公里每小时了|时速多少")
    yield from _forms("car_rpm", "发动机|这台引擎|我的发动机|引擎",
                      "每分钟几转|每分钟多少转|现在转到多少了|转速表上多少转|现在多少转")
    yield from _forms("car_gear", "我的车|我这会儿|我现在|变速箱|车子现在",
                      "挂的是哪一档|挂在几档|用的第几档|在什么档位|挂的什么档")
    yield from _forms("car_voltage", "电瓶|车上的电池|蓄电池|车载电源",
                      "有几伏|多少伏特|现在电压多少伏|电压显示多少|目前有多少伏")
    for key, label in (("water_temp", "冷却水温|冷却液的温度|引擎冷却液温度|发动机的水温"),
                       ("oil_temp", "引擎机油温度|润滑油温度|发动机的油温|机油的温度")):
        yield from _forms("car_" + key, label, "有多高|多少摄氏度|现在有几度|显示几度|读数多少度")
    yield from _forms("car_brake_bias", "刹车平衡|制动偏置|刹车偏置|制动平衡|前后制动比",
                      "百分之几|数值是百分之多少|显示的比例是多少|这项的数值是多少|目前是百分之几")
    for key, label in (("abs", "ABS|刹车防抱死|防抱死系统"), ("tc", "TC|循迹控制|牵引力控制")):
        yield from _forms("car_" + key, label,
                          "当前在哪一档|显示第几级|等级设的是多少|现在是多少档|现在用的什么档|档位读数多少")
    yield from _forms("car_setup_modified", "我这套调校|当前这份调校|车上的调校|这套赛车调校|这台车的调校文件",
                      "有变动吗|有过修改吗|标记为已修改了吗|被改过没有|有没有动过")
    yield from _forms("car_wing", "调校单里的|这套调校的|车辆调校里的|车上的", "后翼|尾翼",
                      "设定是多少|显示多少|这一项是多少|设的数值是多少")
    yield from _forms("car_antiroll", "调校单里的|这套调校的|车辆调校里的|车上的", "前后防倾杆|前后防滚杆",
                      "设定分别是多少|各设了多少|设定如何|数值分别多少")


def _pit() -> _Questions:
    yield from _forms("car_pit_limit", "维修区|维修通道|进站通道|维修区通道|维修站",
                      "限速多少公里|最高时速是多少|限速每小时几公里|时速上限是多少|限速多少公里每小时")
    yield from _forms("car_pits_open", "这条赛道的维修区|场上的维修区|维修区|维修站|维修区通道",
                      "是开放状态吗|目前开放了没|还开放吗|处于关闭状态吗|已经开放了吗")
    yield from _forms("car_pit_road", "我现在|本车|我的车|我这台车|咱们现在",
                      "在维修区通道里吗|在维修通道上吗|是否在维修区内|还在维修区里吗|已经进了维修通道吗")
    yield from _forms("car_pit_stall", "我现在|本车|我的车|我这台车|咱们现在",
                      "在维修位上吗|在自己的维修格里吗|进维修位了没|还在维修格内吗|是否在自己的维修位")
    yield from _forms("car_service_active", "我这次的进站服务|维修位作业|本车的进站作业|这次进站作业|进站服务",
                      "还在继续吗|目前在进行吗|正在进行中吗|是否还在进行|当前状态是什么")
    for key, job in (("repair_required", "强制维修|强制修理|必要维修|必修|强修"),
                     ("repair_optional", "可选维修|可选修理|非必要维修|非强制维修|选修"),
                     ("tow", "拖车|拖回维修区|拖车服务|拖回维修站|拖车回站")):
        yield from _forms("car_" + key, job,
                          "还要等几秒|还有多久结束|剩余时间是多少|还有多少秒钟|还得等多长时间|倒计时还有多久")
    yield from _forms("car_fast_count", "我这场|我现在|这次比赛|本场比赛", "还有多少次|还剩几次|还能用几次",
                      "快修|快速维修")
    # 全部询问已存在的设置，既不接受数值参数，也不组合“帮我加油”之类动词。
    source = "进站菜单里|黑框里|进站服务里|维修选项里|进站设置里|进站面板上"
    for key, option in (("fuel", "加油"), ("fast", "快修"), ("tearoff", "撕膜")):
        yield from _forms(f"car_{key}_checked", source, option,
                          "这项有勾吗|选项已经勾上了吗|这一栏有没有打勾|选项是否选中|这项还勾着吗|有没有被选上")
    yield from _forms("car_fuel_choice", source,
                      "加油量填了多少升|预选的加油量是多少|加油那栏写的多少升|加油量显示多少|预设加油量是多少升")
    yield from _forms("car_tyre_choice", source,
                      "选了哪些轮胎|哪些胎打了勾|换胎预选了哪些轮子|换胎勾了几条胎|哪些轮子的换胎选项有勾")
    yield from _forms("car_cold_pressure", "前后轮|四个车轮|四条胎|四个轮子|前后轴",
                      "的冷胎压|的冷态胎压|冷态下的气压", "各多少千帕|分别是多少|读数是多少")
    # 测温与磨损没有实时读数，明确指定进站检测。
    inspection = "上次进站检测时|上一次进站时|最近一次进站检查时|上回进站检测时|上次进站记录里"
    yield from _forms("car_tyre_wear", inspection,
                      "各轮胎面还剩多少|每条胎剩余百分之几|各轮的胎面余量是多少|四条胎磨损如何|各轮最低胎面余量有多少")
    yield from _forms("car_tyre_temp", inspection,
                      "四轮胎温各多少度|各轮平均胎温是多少|每条胎的平均温度多少度|四条胎分别多少度|各轮胎温是多少")
    yield from _forms("car_tyre_hottest", inspection,
                      "哪条胎最热|平均胎温最高的是哪条|哪个轮子胎温最高|哪条轮胎温度最高|哪条胎的平均温度最高")
    yield from _forms("car_tyre_worst", inspection,
                      "哪条胎磨损最大|胎面余量最少的是哪条|哪个轮子磨得最厉害|哪条胎的胎面剩得最少|哪条轮胎磨耗最大")
    yield from _forms("car_tyre_spread", inspection,
                      "最热和最冷的胎差几度|各轮平均胎温最大差值是多少|最大胎温差几度|四轮胎温最多差几度|最高和最低胎温差多少")


def _fuel() -> _Questions:
    level = "我的油箱里|车上的油箱里|我这车里|咱们车上|现在油箱里|我车上|我油箱里"
    yield from _forms("fuel_level", level,
                      "还剩几升汽油|还有多少升燃油|油量剩多少升|油量有几升|剩下多少油|还剩多少升油")
    yield from _forms("plan_percent", level,
                      "剩油还有百分之几|剩下百分之多少的油|油量比例是多少|剩油占百分之几|油量还有百分之多少")
    burn = "按现在的油耗|照这个油耗|按最近的圈耗|按目前的消耗|照我现在的耗油量"
    yield from _forms("fuel_burn", "我这车|我现在|我目前|我最近|这台车",
                      "通常跑一圈|一般每圈|跑一圈大概|一圈下来大概",
                      "烧几升油|要用多少油|耗油多少升|能用掉多少油|消耗几升燃油")
    yield from _forms("plan_hour", "现在|目前|眼下|按瞬时油耗|按当前读数|按瞬时流量",
                      "每小时|一小时", "耗油多少公斤|用几公斤油|消耗多少千克燃油|要烧几公斤油")
    tank = "油箱里剩的油|我车里这点油|车上的剩油|油箱里的余油|现有油量|现在的存油"
    yield from _forms("fuel_range", tank,
                      "能再跑多少圈|够开多少圈|还够跑几个圈|能让我再跑几圈|折合还能跑几圈|够我再跑多少圈")
    yield from _forms("fuel_range", burn,
                      "我还能跑多少圈|油还够几圈|剩油能开几圈|车上的油够我跑多少圈|油量还能维持几圈")
    yield from _forms("fuel_finish", tank,
                      "够不够到终点|还够跑到收旗吗|够我冲线吗|能撑完整场吗|够跑完剩下的比赛吗|够完赛吗")
    yield from _forms("fuel_finish", burn,
                      "油够我完赛吗|油量能坚持到终点吗|油够不够跑到终点|油能坚持到收旗吗|能靠现有的油完赛吗")
    yield from _forms("fuel_save", "为了跑完全程|为了能完赛|为了撑到终点|接下来这段比赛|后面这些圈",
                      "我需要节油吗|还得省着油跑吗|有必要开始省油吗|我得省点油吗|有必要控制油耗吗")
    finish = "跑完剩下的比赛|跑到终点|坚持到收旗|跑完剩余圈数|跑到比赛结束|完赛"
    yield from _forms("plan_need", finish,
                      "预计还要用几升油|还得烧多少油|还需要多少升油|还要耗油多少升|预计还要消耗多少油")
    yield from _forms("plan_margin", "完赛时|最终冲线时|跑到终点时|收旗时|比赛结束时",
                      "预计剩几升油|油量预计富余多少|按现在油耗差多少油|估计还剩几升油|预计燃油余量是多少")
    yield from _forms("plan_budget", "完赛再留半圈油|跑到终点再留半圈油|算上半圈余量|预留半圈的油|留出半圈油完赛",
                      "每圈最多用几升油|每圈的油耗预算是多少|每圈能烧多少升|一圈最多能用多少油|每圈油量预算多少升")


def phrases() -> _Questions:
    yield from _neighbours()
    yield from _windows()
    yield from _session()
    yield from _weather()
    yield from _car()
    yield from _pit()
    yield from _fuel()
