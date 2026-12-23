"""目录未逐字命中时解析有限的赛中口语。只识别问题，不变换或转发进站口令。"""
from __future__ import annotations

import re

from . import qa_pit_readings, qa_readings


# 仅裁掉句首呼叫和句末语气。保留主客、时间、否定、比较和单位。
_CALL = re.compile(r"^(?:呃|嗯|那个(?=我|现在|水温|油温|车速|气温|还剩)|工程师|领航员|小小?领航员|麻烦你?|请问|请|给我|帮我|我想知道|我想问|"
                   r"能不能告诉我|告诉我|读一?下|确认一?下|看(?:一?[下眼]|看)?|念一?下|说一?下|给个|播一?下|通报一?下|查一下|播报一下|报个|报一?下|看一?眼|看一?下|帮忙|问一下|算一?下){1,4}")
_END = re.compile(r"(?:来着|啊|呀|呢|呗|吧|啦|哈|嘛|哇|了哈|谢谢|给我一下|(?:给我|帮我)?(?:报|读|说|念)(?:一?下|一个|个数|给我)|告诉我)+$")
_BLOCK = re.compile(
    r"不用|不要|别(?:说|报|告诉|查|念|给|再|问|看)|没(?:有)?问|不想|不许|不是问|无需|取消|"
    r"要是|要不要|上个赛季|上赛季|上一场|以后每|每过|每次|不是想|别播|(?<![分组])别跟|不听|禁止|别让|起步时|起跑时|开赛时|发车时|上一场|事后|出站|进站前|刚开赛|应该|为啥|为什么|解释|建议|怎么调|提醒|设置成|调到|开到几档|换胎|换轮|加油|"
    r"别管|别读|不需要|不必|不查|不问|不准|别提|(?<!是)不是要|谁的(?!圈速|成绩|用时)|连同|以及|顺便|"
    r"几[辆台]|多少[辆台]|(?<!前后)(?<!前后这)(?<!身后这)(?<!前面和后面)(?<!前面和后面那)两台|超过谁|会下雨|下雨前|下雨后|开始下|雨停|多久能|"
    r"(?:再过|再跑|^过)[两一二三四五六七八九十\d]+圈|(?:圈|分钟|小时|秒)(?:以后|之后)|"
    r"如果|假如|预测|猜|会不会|多久后|什么时候|下一|下圈|(?<!报)下场|下个|上场|昨天|明天|排位时|假设|进站后|打算|这圈跑完|上场赛|起跑时|进站之前|明年|上一把|下一场|"
    r"曾经|未来|等会|几分钟后|分钟以后|再过|十秒后|跑完以后|到时候|(?:小时|分钟|秒|圈)前(?!次计时圈|面|车|方|后)|套圈|会出|会有|可能|能否|"
    r"毫升|公厘|每百公里|百公里|公里油耗|油门|油压|冷却液用量|刚超过我|咬着|千克|公斤|加仑|华氏|英里|公里每秒|米每秒|英尺|mph|psi|美制|磅|摄氏转|"
    r"安全车|领跑车|头车|队友|其他车|别人|号车|前两辆|(?<!前)后两辆|左边|右边|旁边|第一名|"
    r"第[一二两三四五六七八九十百0-9]+(?:圈|名|位)|第[二两三四五六七八九十0-9]+(?:辆|车|上|下|的车)|车手名|赛段|分段|刹车点")
_OTHER = re.compile(r"前车|后车|候车|前方|后方|前面|后面|前头|后头|那[辆台]|后视镜|紧跟我|跟着这|跟在我|眼前这|身[前后]|[前后]一[台辆]|贴我|我正?追的|"
                    r"车尾|车头|对方|对手|那位|对面|追我|跟我最近|跟着我|我正跟着|我跟着的|前边|后边|前一位|后一位|(?<!其)他|她")
_MINE = re.compile(r"^(?:场外|赛场的?|现场|外头(?=气温)|外面(?=气温)|仪表上|我(?:的|车上|车的?|这车的?|这(?!会|圈|一|场|儿|边|里)|手上|这边)?|手上|手里|咱们?(?:的|这车的?|车的?)?|现在的?|目前的?|当前的?|眼下|这会儿?|"
                   r"此时|今天|这场(?:比赛)?|本场|这个赛道|这条赛道的?|赛道这边|场地这边|这[儿里]的?|天儿?有多热|"
                   r"外面|车上|车里|刚才过线为止|到刚才过线为止|场上|赛场上|比赛中){1,5}")
_RANK = re.compile(r"第几(?:名|位)?|排名|排位|名次|排多少|多少名|排几|排在哪|排老几|排哪|几名|几位")
_ASK = r"(?:现在|当前|目前|这会儿?|的|表上|读数|数值|值|到|为|是|已经|有|还|已经到|读到|升到|到达|降到|跑到|调在|设在|设的)*"
_HOW = r"(?:多少|几|多高|多少了|几多|怎么样几|怎么样多少|怎么样|咋样|多热|到哪)"
_ENDING = r"(?:了|呀|吗|呢|啊)?"
_METRIC = (
    ("session_air", r"(?:空气|环境|室外|外界|大气|外面|外边|外头)的?温度|环境气温|气温|外温|(?:空气|外头|外边|外面|室外)(?=.*(?:度|热))", r"(?:摄氏)?度"),
    ("session_track_temp", r"(?:赛道|地表|地面|路面|赛道路面|沥青面|沥青路面|跑道|沥青)(?:表面)?(?:的?温度|(?=.*(?:度|热)))|地温|路温|赛道地温|赛道路温", r"(?:摄氏)?度"),
    ("car_water_temp", r"(?:引擎|发动机)?的?(?:水温|冷却液的?温度|冷却水的?温度|冷却水温|冷却液(?=.*度))|冷却液|(?:冷却水|水)(?=.*度)", r"(?:摄氏)?度"),
    ("car_oil_temp", r"(?:引擎|发动机)?的?(?:机油的?温度|发动机油温度|润滑油温度|机油温|油温表?|机油(?=.*(?:度|热|到))|油(?=.*度))", r"(?:摄氏)?度"),
    ("car_speed", r"时速|车速|当前速度|行驶速度|速度表|时速表|表显|(?:正?开|正?跑)到?(?=.*(?:公里每小时|码))", r"公里(?:每小时)?|千米每小时|码"),
    ("car_brake_bias", r"前轮刹车比|刹车比(?:例)?|刹车平衡|制动平衡|刹车偏置|前刹比例|前刹车比|前后刹车比|bb|制动偏置|前后(?:制动|刹车)力?分配|(?:刹车|制动)前后分配比|前刹分配占比|前(?:轮|轴)?(?:制动|刹车)力?分配(?:比|比例)?", r"百分比"),
    ("car_rpm", r"(?:发动机|引擎)?转速", r"转(?:每分钟)?"),
    ("car_voltage", r"(?:蓄电池|电瓶|电池)?电压", r"伏(?:特)?"),
    ("session_humidity", r"(?:空气)?(?:相对)?湿度", r"百分比"),
    ("car_pit_limit", r"(?:进了?|进入|进站|在|这条|这|这站的)?(?:维修区|维修通道|维修站|维修道|维修站通道|进站通道|维修巷|维修车道|坑道|进坑|进站那条道|进站|站内|pit(?:lane|道)?|p房)(?:内|里|的)?(?:限速|速度上限|最高时速|最快能跑|最高允许开?多快|最高能开多快|最高能跑|速度限制|最多能?[开跑]|[要给得]?限在?)", r"公里(?:每小时)?|千米每小时|码"),
)
_METRICS = [(k, re.compile(f"(?:{name}){_ASK}(?:{_HOW}(?:{unit})?)?{_ENDING}")) for k, name, unit in _METRIC]
_WINDOW = re.compile(r"(?:就看)?(?:倒数|最后(?:跑完)?的?|往回数|刚刚?跑完?的?|最近的?|刚?过去的?|刚才的?|近|这)?(?:这|那)?([三五35])(?:个)?圈(?:内|里|当中|中|里面)?")
_TIMING = re.compile(r"最好|最快|最慢|最差|最速|最佳|最短|最长|中位数|波动|稳定|极差|快慢差|平均|总时间|一共用时|总用时")


def trim(text: str) -> str:
    return _END.sub("", _CALL.sub("", text))


def _pace(q: str) -> str | None:
    window = _WINDOW.match(q)
    if not window:
        return None
    size = "3" if window[1] in "三3" else "5"
    body = q[window.end():].removeprefix("我").removeprefix("的")
    if re.search(r"哪|第|弯|轮胎|几次|时速|车速|速度|排名|名次|个人|全场|历史|纪录|油温|温度|转速|电压|刹车|油门|油压|"
                 r"多少圈|几圈|达到|能否|秒差|前后|差距|落后|领先|进站|快了几圈|还剩|比上|比我|替换|是否有", body):
        return None
    if re.search(r"油|烧了|几升", body):
        if re.search(r"最|差|比|增加|减少|变化|几秒|油表|机油|多少公里|油量|余油", body):
            return None
        if re.search(r"平均|圈均|每圈", body):
            return "pace_burn_average" + size
        if re.search(r"总共|加起来|合计|总|一共", body):
            return "pace_burn_total" + size
        return None
    if re.fullmatch(r"(?:最大圈速差|(?:首尾)?快慢(?:能|相)?差(?:多少|几秒|多少秒))", body):
        return "pace_spread" + size
    if not _TIMING.search(body) or re.search(r"尾速|极速|直道|公里|英里|米|胎|刹车|事故|对手|发动机|维修|位置|踏板|制动", body):
        return None
    fast = re.search(r"最快|最好|最速|最佳|最短", body)
    slow = re.search(r"最慢|最差|最长", body)
    if fast and slow:
        return "pace_spread" + size if re.search("差|隔了?几秒|[多少](?:花|用)了?多久|[快慢]了?(?:多少|几秒)", body) else None
    if re.search(r"差了|快了|慢了|相差|比|第|多少次|几辆|圈号|是谁", body):
        return None
    if (fast or slow) and re.search("平均|中位|总用时|波动|和最", body):
        return None
    if "平均" in body and not re.search("圈速|圈时|用时|成绩|几分|几秒|多少秒|每圈|^平均多少", body):
        return None
    if fast or slow:
        return ("pace_fastest" if fast else "pace_slowest") + size
    for token, key in (("中位数", "pace_median"), ("极差|波动|稳定|快慢差", "pace_spread"),
                       ("平均", "avg"), ("总用时|总时间|一共用时", "pace_total")):
        if re.search(token, body):
            return key + size
    return None


def _fuel(q: str) -> str | None:
    if re.search(r"冷却|刹车|机油|油温|油压|油门|油箱容量|速度|车速|时间|小时|分钟|温度|换挡|策略|推算名次|预算够|多少钱|添加|补几升|加几升", q):
        return None
    last = re.search(r"前一圈|上(?:一|个)?圈|刚(?:才|跑完|过线|完成|结束|过去)(?:的)?[那这]?一?圈", q)
    if last:
        if not re.search(r"前次计时圈|比|之前|上回|还有|留|过线时|过线的|冲线时|仍有|加了|减了|还要|还需|起步|快了|慢了|当时|最低|最高|平均|几圈|涨|降|省|余|剩|百分|油表|几秒|每小时|补油", q):
            if re.search(r"烧|消耗|耗了|耗几升|耗掉|用去|吃了|费了|用油量|用了|用掉|用去|油耗|耗油|花了", q):
                return "pace_burn_last"
        return None
    if re.search(r"几个?圈|多少圈|能[跑撑开]的圈数|续航圈数", q) and re.search(
            r"剩(?:余|下)?(?:几升|多少升|多少油)|还有?(?:几升油|多少油)|剩(?:余油量|油)和|剩油是?多少升|油还有多少(?!圈)|有多少油|油剩多少|还有几升|(?:箱里|油箱).{0,3}(?:几|多少)升|还有多少升油|剩油几升|油箱剩多少|油量多少|(?:剩余)?油量和", q):
        if re.search(r"够我?再?[跑开撑]|续航|能.{0,3}[跑开撑]|可以.{0,3}[跑开撑]", q):
            return "both_fuel"
    if re.search(r"百分之|百分比|几成|多少趴|几趴|多少个?点|占比|占满箱", q) and re.search("油量|油表|油箱|剩油|剩下的?油|还剩|燃油|满箱", q):
        if not re.search("消耗|省|目标|用了|完赛|终点|冲线|烧|耗油|总共|能跑", q):
            return "plan_percent"
    finish = re.search(r"收旗|收车|方格旗|比赛结束|冲线|到终点|到最后|完赛|跑到底|跑完全程|跑完比赛|到结束|剩余赛程|接下来的赛程|剩下的?赛程|余下的?赛程|余下的比赛|余下的圈跑完|剩下的圈跑完|跑完全场|跑完这些圈|剩下的比赛|这段赛程|剩下这些圈|按现在.{0,3}跑完|跑完剩下这些圈", q)
    if re.search("每一?圈|一圈|单圈|圈均", q) and re.search(r"油耗预算|燃油预算|用油预算|油耗[要得]?控制在(?:多少|几升)|最多能[用烧]", q):
        return "plan_budget"
    if not finish or re.search(r"加满|省几|省下|之前剩|补油|可不可以|还够吗|单圈差|几圈", q):
        return None
    if re.search("每圈|每一圈|圈均|一圈|单圈", q):
        if re.search(r"预算|控制|能用|能烧|能花|能耗|最多|目标|分到|上限|可以消耗", q) and re.search(r"多少|几升|预算|上限|目标", q):
            return "plan_budget"
        return None
    if not re.search(r"多少|几升|几公升", q):
        return None
    if re.search(r"能剩|能留|盈亏|余缺|富余|多出来|余油|余量|余多少|剩的油|剩几|剩下?多少|多几升|少几升|差几升|差多少|缺几升|缺多少|剩余油量", q):
        return "plan_margin"
    if re.search(r"耗|要用|还要|得用|还需|需要|烧|得花|得再用|需油|用掉", q):
        return "plan_need"
    return None


def _race(q: str) -> str | None:
    if _RANK.search(q) and not re.search(r"谁|名字|几人|差多少|能拿|提升|起步|起跑|发车|最终|冲线|最好|速度|还要|还差|进步|终点|上圈|车速|油|温|胎|旗|维修|进站|天气|时间|圈速|变化|改变|几圈|气压|事故|怎么样|最后", q):
        if re.search("算上(?:所有|其他)组|不分组|所有组|所有车|整个场|全场|总排名|总榜|总名次|总排", q):
            return "session_position"
        if re.search("组别|组的|本组|咱组|分组内|组排|组那边|^组我|组内|同组|这[个一]?组|组里|组中|小组|同一组|同级别?|咱们组|同类车", q):
            return "session_class_position"
        if re.fullmatch(r"(?:我的?|目前|现在|在|排在?|是|名次|排名|什么|到|多少|几|第|名|位|了|多少名)+", q):
            return "session_position"
    if re.search("事故点|事故分|事故数|艾克斯|几[个]?[x叉差]|多少[个]?[叉x]", q):
        if not re.search("上限|还能|最多|能吃|允许|再吃|再来|差几个|之前|刚才|上圈|这圈|几圈|扣|剩|可用|空间|余额|限额", q):
            return "session_incidents"
    if re.search("气温|地温|水温|油温|湿度|胎|暖|降温|雨|维修|限速|温度|车速|过弯|油|快修|车损|排名|名次|时间差|延迟|圈速|时速|几个弯|第几名|圈差|最快|距离我", q):
        return None
    if re.search("旗", q) and not re.search(r"才|还有|多久|多少圈|几圈|什么时候|刚才|剩|之前|以后|一共|持续|原因|为什么", q):
        if re.search(r"什么旗|啥旗|^旗号$|哪(?:个|种|面|些)旗|旗号是什么|^旗语$|旗语是什么|(?:什么|啥)颜色的?旗|有旗吗", q):
            return "session_flags"
        if re.fullmatch(r"(?:赛会|场上|赛道上|这儿|有|还|是|在|正|是不是|出|举|挥|亮|挂|显示|着|没|了|当前)*"
                        r"黄(?:旗|着)(?:来|还|在|正|挥|状态|中|吗|了|没|有|着|下|呢|是不是|挂着|解除|结束|亮|出|举|飘)*", q):
            if not re.search("局部|解除|结束", q):
                return "session_yellow"
    if re.fullmatch(r"(?:路面|赛道|跑道|地上|地面|路上|这条路|赛道表面|赛道上|这条赛道)(?:这会儿?|现在|目前|还|有|多|更|的|还是|什么|有点|潮|干地|湿地|"
                    r"是|干|湿|干燥|潮|积水|吗|了|没|到|程度|如何|怎样|怎么样|情况|很|有点|还算)+", q):
        if ("干" in q or "湿" in q or "潮" in q) and not re.search("积水|更", q):
            return "session_wetness"
    if re.search("赛道|跑道|维修|对手|差几秒|差多少秒|比|计时圈|最快|平均|分段|弯|跑完这一?圈|这一?圈跑完|下一?圈后|过线后", q.replace("比赛","")):
        return None
    if re.fullmatch(r"(?:本场|比赛|这场|计时)?的?(?:剩余时间|倒计时(?:还剩|还有|剩下)?多少了?)", q):
        return "session_time_left"
    if re.fullmatch(r"(?:正|正在)?(?:跑的)?(?:这|当前|本)圈号(?:是)?(?:几|多少)", q):
        return "session_lap"
    if q in ("圈号", "当前圈号", "现在圈号", "本圈圈号"):
        return "session_lap"
    if re.fullmatch(r"(?:我|在|是|正|跑|到|这圈|这场|这|本圈|已经|当前|正在|的|现在|比赛|这会儿?|目前|我的)*第(?:几|多少)圈(?:了|啦)?", q):
        return "session_lap"
    if re.search("跑完|跑满|完成|已跑|过线|跑了", q) and not re.search("还有|还剩|还要|还得|还需|多久|才|能|速度|几秒|有效|干净|进站|黄旗|绿旗", q):
        if re.search(r"多少圈|几圈|圈数", q):
            return "session_completed"
    if not re.search(r"进站|换|超|最快|能坚持|能跑|上圈|前次计时圈|得分|过半|第几|加时|罚", q):
        target = re.search("倒计时|方格旗|收旗|完赛|结束|到点|完了|终点|比赛|这场|跑完|收车|跑几圈|还剩|还有|剩余|剩下", q)
        if re.fullmatch(r"(?:这节|本节|这场|比赛)?(?:还|剩|还剩)?(?:多长时间|计时还剩多少|计时剩多少)", q):
            return "session_time_left"
        if target or q.startswith(("剩", "还要跑", "还几圈")):
            if re.search("几圈|多少圈|圈数", q) and re.search("还有|剩|还差|还得|还要|还需要|还跑|再跑|还几圈|才", q):
                return "session_laps_left"
            if re.search("几分|多久|多长时间|多少时间|多少分钟|几秒|多少秒|多会", q) and re.search("倒计时|剩|还有|离|到|还得跑|还要跑|还多长时间", q):
                return "session_time_left"
    return None


def _recent_comparison(q: str) -> str | None:
    """窗口比较须同时确定圈数、指标和所比较的对象。"""
    windows = list(re.finditer(r"([一二两三四五六七八九十\d]+)个?(?:单)?圈", re.sub(r"(?<![零一二两三四五六七八九十])一圈|那两圈", "单圈", q)))
    if len(windows) != 1 or windows[0][1] not in ("三", "五", "3", "5"):
        return None
    if re.search("进站|转速|胎|车速|公里|尾速|最快速度|温|油箱|油表|过弯|名次|排名|速差率|距离|赛段|以前|之前|剩余|未来|接下来|再跑|还要|还需|还得|预计|用完|还能|还剩|预测|前次计时圈", q):
        return None
    size = "3" if windows[0][1] in "三3" else "5"
    fuel = re.search(r"油|升|烧", q)
    last = re.search(r"上[一个]?圈|刚跑完[的那这]+[一]?圈|刚结束的[这那]?圈", q)
    avg = re.search("平均|均值|均速", q)
    vs = re.search(r"差|比较|对比|比|快了|慢了|多了|少了|省了|相对", q)
    fast = re.search("最快|最好|最短|最速|最佳", q)
    slow = re.search("最慢|最差|最长", q)
    if fuel:
        if re.search("气|秒|几分|时间|快|慢|哪个|哪圈|哪一圈|第几|每小时|标准差|中位|比例|百分|用量和", q):
            return None
        high = re.search("最高|最大|最多|最费|最耗", q)
        low = re.search("最低|最小|最少|最省", q)
        if last and avg and vs and not (high or low):
            return "ext_burn_vs_avg" + size
        if last or avg or re.search("总共|累计|合计|总和", q):
            return None
        if (high and low and vs) or re.search("极差|波动|最大[差相]|最多差|相差最大", q):
            return "ext_burn_spread" + size
        if bool(high) != bool(low) and not vs:
            return ("ext_burn_high" if high else "ext_burn_low") + size
    elif re.search(r"标准差", q) and not re.search("平均|最(?!近)|名次|中位|油|什么时候|为什|多少倍|和|以及", q):
        return "ext_std" + size
    elif last and vs:
        if avg and not (fast or slow) and "均速" not in q:
            return "ext_vs_avg" + size
        if fast and not (avg or slow):
            return "ext_vs_best" + size
    elif bool(fast) != bool(slow) and re.search("哪[一1]?圈|第几圈|几号圈|圈号|哪[一]?[个次]", q):
        if not re.search("几秒|多少秒|总|时速|平均|标准差|多快|多少分", q):
            return ("ext_fastest_lap" if fast else "ext_slowest_lap") + size
    return None


def _comparison(q: str) -> str | None:
    if re.search("还有几圈|跑完后|过线时|当时|结束时|之前|之后|上场|出站|超车|如果|上个弯|比昨天|入弯|出弯|加速|尾速|安全|需要减|罚|超速|提醒|预估|大概会", q):
        return None
    if re.search(r"(?:(?:前后|身前身后)(?:车|这?[两2][台辆]车?|这?俩|哪个车|哪辆|哪台车|比一下)|前车.{0,7}后车|前面.{0,10}后面)", q):
        if re.search(r"谁|哪个|哪台|哪辆|哪边|还是", q):
            if re.search("(?<!最)近|(?:间隔|差距)[更较]?小|差得[更较]?[少小]|差的?秒数[更较]?少|(?:秒|时间)差[更较]?小", q) and not re.search("上圈|上一圈|快|慢|用时|圈速|速度|远了", q):
                return "ext_nearer"
            if re.search("上[一]?圈|刚跑完那一?圈|刚才那一?圈", q) and re.search("快|慢|(?:成绩|圈速)[更较]?好|用时[更最]?[短少]", q) and not re.search("我快|我慢|比我|最快|最慢|车速|时速", q):
                return "ext_faster_neighbor"
    front = re.search("前车|前面|前头|前边|身前|前方|眼前这|跟着这", q)
    back = re.search("后车|后面|后头|后边|身后|后方|紧跟我|跟在我", q)
    if front or back:
        if (bool(front) != bool(back) and "我" in q
                and re.search("(?:差|隔)了?(?:几|多少)(?:个)?(?:名|位)|[高低]了?几(?:位|名)|(?:排名|名次|组内|组别).{0,6}差多少", q)
                and not re.search("秒|圈|用时|掉|以前|位置变化|开始|刚才|差了?几辆", q)):
            side = "ahead" if front else "behind"
            category = "class" if re.search("同组|组别|组内|组里|级别", q) else "rank"
            return f"ext_{side}_{category}_diff"
        return None
    if _OTHER.search(q):
        return None
    if re.search("温差|温度差|[高低]多少度|差了?多少度|相差|哪个高|谁[更]?高|高几度|低几度|差了?几度|差多少|更热", q):
        if re.search("机油|油温", q) and re.search("水温|冷却水|冷却液|跟水(?=.*温度差)", q) and not re.search("上圈|刚才|地温|气温|最高|最低|平均|赛道", q):
            return "ext_temp_diff"
    if re.search("维修区|进站|坑道|维修道|维修通道|站内|pit", q) and re.search("限速|速度上限", q):
        if re.search("车速|时速|速度|我现在|我还差几公里|我比|比我", q) and re.search("速度差|差多少|相差|差几|快了?多少|慢了?多少|高了?多少|低了?多少", q) and not re.search("上圈|刚才|刚进|几秒|提前|到线|进站时", q):
            return "ext_pit_speed_delta"
    if re.fullmatch(r"(?:这车|车上|我的?|现在|目前|当前|咱们的?|仪表上|有|有没有)*(?:发动机|引擎)(?:这会儿?|方面的|的|现在|还有|有|有没有|报|亮|出|在|了|没|什么|任何|着|警告|报警|警报|告警|故障灯?|警示|灯|信号|提示|信息|嘛|吗)+", q) and ("警" in q or "故障" in q):
        return "ext_engine_alert"
    if re.fullmatch(r"(?:我的?|现在|刚才|再往前一圈)?(?:前次计时圈速?|倒数第二个(?:已完成|跑完的|完整)圈|往前数第二个跑完的圈|(?:上圈|刚跑完那圈)再往前一圈速?)(?:我|跑了?|时间|计时|圈速|成绩|是多少|多少|是|用时|用|多久|多快|几分|几秒|秒|的|来着|完|了)*", q):
        return "ext_prev"
    if re.fullmatch(r"(?:从刚才?过(?:计时)?线|现在|我|目前|当前|这一?圈|花了|开了|当前圈|本圈|已经|已|到现在|从过线|开始|的|计时|到|用了?|时|间|过去|跑了?|走了|过了|多少|几|多长|多久|分|秒|是|了)+", q) and re.search("本圈|这一?圈|当前圈|从刚才?过(?:计时)?线", q) and re.search("秒|多久|计时|用时|时间", q):
        return "ext_current"
    if re.search("百分之|百分比|几成|多少比例|进度.*多少", q) and not re.search("油|刹车|温|转速|胎|湿|剩|还差|几秒|多少分钟|气压|降雨|预估|上圈|进站|下一圈|磨|配比|减|降|提高|超|标准|车速|最快|几圈|圈速", q):
        if re.search("本圈|这一?圈|当前圈", q) and not re.search("整圈|圈数|总圈", q):
            return "ext_lap_pct"
        if re.search("圈数|整圈|总圈|完整圈", q):
            return "ext_laps_pct"
        if re.search("时间|时长|计时|赛时", q) and re.search("比赛|正赛|赛程|赛节|全场|本场|这场|整场|赛时", q):
            return "ext_time_pct"
    return _recent_comparison(q)


def match(text: str) -> str | None:
    """只在规则可以保留问题的对象和计量口径时直答。"""
    if not text or len(text) > 42:
        return None
    text = trim(text)
    # “前边跟后边两台”与“前两台”先用整句区分，再应用宽泛的数量保护。
    if key := qa_readings.match(text) or qa_pit_readings.match(text):
        return key
    if _BLOCK.search(text):
        return None
    q = text.replace("跑完后面这些圈", "跑完这些圈").replace("后面这段赛程", "剩下的赛程").replace("后面跑到终点", "跑到终点")
    if re.fullmatch(r"(?:现在|目前|正在|我|这车|我车|这台车)*(?:开|跑|开得|跑得)多快了?", q):
        return "car_speed"
    if (re.search("强制维修|必修|必须修|必要维修", q) and re.search("可选|选修|选做|可以选", q)
            and re.search("还剩|多久|几秒|多长时间|多少秒|剩余时间|还差多少时间", q)
            and not re.search("总共|加起来|一共|比|相差|过去|上次|做完|结束后", q)):
        return "both_repair"
    if re.fullmatch(r"(?:我|现在|目前|当前)*还剩多少(?:修车|维修)时间", q):
        return "both_repair"
    if re.fullmatch(r"(?:我这车|我|现在|目前|当前|本车|现在还剩|车)*(?:维修|修车|维修倒计时|维修时间|修理|还得修|还要修)(?:还剩|还有|还要|还得等?|剩余|还需)?(?:多久|多长时间|多长|几秒|多少秒|多少时间|时间|多少)", q):
        return "both_repair"
    if re.fullmatch(r"(?:我|现在|这会儿|目前|还|有|剩|车里)*百分之(?:几|多少)的?(?:油|燃油)", q):
        return "plan_percent"
    if re.fullmatch(r"(?:余下|剩下|剩余)的?油(?:摊|分)到每圈(?:可以|能)?(?:烧|用|消耗)(?:多少|几)升油?", q):
        return "plan_budget"
    if re.fullmatch(r"剩下(?:的|这些)?(?:油|赛程)?每圈(?:能分到|最多能用)(?:几|多少)升油?", q):
        return "plan_budget"
    if re.fullmatch(r"(?:我的?)?上一?圈之前那(?:一)?圈(?:用时|成绩|跑了|用了)(?:多少|几分几秒|多少秒|多长时间|多久)?", q):
        return "ext_prev"
    if re.fullmatch(r"(?:我)?刚过线那一?圈的?(?:成绩|用时|圈速)(?:多少|几分几秒|多少秒)?", q):
        return "last"
    if re.fullmatch(r"(?:我|目前|现在|当前的?|本人)*圈号(?:是)?多少", q):
        return "session_lap"
    if re.fullmatch(r"(?:我|现在|还要)*多久才能修好", q):
        return "both_repair"
    if re.fullmatch(r"(?:我的?|目前|现在|这箱油)*(?:还有|还剩|剩下)?(?:几|多少)圈续航", q):
        return "fuel_range"
    if re.fullmatch(r"(?:我|现在|目前|我的|这箱油)*(?:剩油|燃油|油量)占油箱容量(?:的)?(?:多少|几成|百分之几)", q):
        return "plan_percent"
    if re.fullmatch(r"(?:我这车|现在|我|目前)*一小时(?:开|跑)多少公里", q):
        return "car_speed"
    if re.fullmatch(r"(?:前车|前面那台)(?:现在|目前)?甩我(?:多远|多少秒|几秒)", q):
        return "ahead_gap"
    if re.fullmatch(r"(?:现在|这会儿|场上)*(?:赛道|路面|跑道)(?:现在)?干湿(?:状况|情况)?(?:咋样|怎样|如何|怎么样)", q):
        return "session_wetness"
    if re.fullmatch(r"(?:比赛|这场)?倒计时(?:到|还剩|还有)?多少了?|还得跑多久才到时间", q):
        return "session_time_left"
    if key := _comparison(q):
        return key
    if re.fullmatch(r"(?:现在|当前|我)*每小时(?:开|跑了?)?(?:多少|几)公里", q):
        return "car_speed"
    if re.fullmatch(r"前(?:刹(?:车)?(?:分配)?|(?:轮|轴)制动力)(?:占了?)?百分之(?:几|多少)", q):
        return "car_brake_bias"
    if re.fullmatch(r"(?:现在|场上|这会儿?|赛道)?(?:还黄着吗|还在黄旗期间吗|出黄了没|处在黄旗吗|亮黄灯了吗)", q):
        return "session_yellow"
    if re.fullmatch(r"(?:现在|目前)?制动力(?:前面|前轮|前轴)占多少", q):
        return "car_brake_bias"
    if re.search("总排名|全场名次|总排第几", q) and re.search("组内|组别|同组", q):
        if not _OTHER.search(q) and re.search("和|还有|分别", q):
            return "both_rank"
        return None
    if re.fullmatch(r"(?:比赛|这场比赛|这场)?还剩(?:多少|几)分钟(?:还有|和|还剩)?(?:几|多少)圈", q):
        return "both_time"
    if _RANK.search(q) and re.search(r"上圈|上一圈|结束时|之前|失去|假设|如果|过线时|冲线时|刚过线|原来|曾经|起跑|发车|跑完|赛后", q):
        return None
    if re.fullmatch(r"(?:我|现在|目前|这会儿)*前后(?:两边|两辆车|车)?的?秒差(?:是|有)?多少", q):
        return "both_gap"
    if re.fullmatch(r"(?:我|现在|目前|这会儿)*前后(?:两边|两车|车|两辆车)?(?:分别|各自|各|都|离我|和我|跟我|的|秒差|相差|差|是|有)*(?:多少|几)秒", q):
        return "both_gap"
    if re.search(r"前后(?:[两2][辆台]车?|车)|(?:前车|前面|前边).*(?:后车|后面|后边)|(?:后车|后面|后边).*(?:前车|前面|前边)", q):
        if re.search("秒|间隔|离我多远|差距|时间差|领先我多少.*落后我多少", q) and not re.search("圈|快|慢|用时|之间|互相|变化|拉开|追|前车和后车差|米|预计|落后后车|领先前车|哪边|更近|谁", q):
            if ("我" in q or re.search("前后车的?秒差", q)) and not re.search("距离我还有多久", q):
                return "both_gap"
        return None
    if _OTHER.search(q):
        if _RANK.search(q) and not re.search("我排|和我|比我|跟我比|哪一|跑了|差|起步|发车|掉|刚才|几圈|下一个|多少秒|落后|谁|他们|以前|几位车|前一圈|最快|进站|油|胎|最后|能拿|变成|能到|冲线|组里我|温|速度|车速|刚跑|圈速|排第几圈|时间|车距", q):
            ahead = re.search("前车|前面|前方|前边|车头|身前|前头|前一[台辆]|我正?追的|我正跟着|我跟着的|眼前这|我跟着这", q)
            behind = re.search("后车|候车|后面|后方|后边|车尾|后视镜|身后|后一[台辆]|贴我|追我|紧跟我|跟在我|跟着我|后头", q)
            if bool(ahead) != bool(behind):
                metric = "class_rank" if re.search("组内|组别|他组里|同组|同级|组里", q) else "rank"
                return "pace_" + ("ahead" if ahead else "behind") + "_" + metric
        return None
    body = _MINE.sub("", q).replace("湿不湿", "湿吗").replace("干不干", "干吗")
    for key, pattern in _METRICS:
        if pattern.fullmatch(body):
            return key
    if re.fullmatch(r"(?:刹车|制动)(?:平衡|偏压|偏置|分配)(?:现在|当前|目前)?(?:偏前|调在|设在|是)?百分之(?:几|多少)", body):
        return "car_brake_bias"
    if re.fullmatch(r"(?:有)?百分之多少的?(?:制动力|刹车力)(?:分到|在|分配到)前(?:轮|轴)", body):
        return "car_brake_bias"
    if re.fullmatch(r"(?:还|剩下?|可用的?|能用的?|有|几|多少|个|次|回|机会|名额|快修|快速维修|快速修复|快休|了|次数|能|没有|剩余|我|可以|用)+", body):
        if re.search(r"快修|快速维修|快速修复|快休", body) and re.search("几|多少|次数|有没有|机会|名额", body):
            return "car_fast_count"
    if re.search("进站|停站|维修区|检测|站里", body) and re.search("上次|上回|上一次|刚才|测|检查|量|记录", body):
        if re.search("左|右|前轮|后轮|最热|最冷|哪条|最差|最少|实时|胎压|温差|换|上上|冷胎|内侧|外侧|前胎|后胎", body):
            return None
        if re.search("胎温|轮胎温度|胎各几度|轮胎测出来几度|胎多少度|胎几度", body):
            return "car_tyre_temp"
        if re.search("轮胎还剩百分之|胎面|磨损|胎耗|磨耗|胎皮|橡胶", body):
            return "car_tyre_wear"
    if key := _pace(body):
        return key
    if re.search("油|几升|多少升|满箱", q):
        return _fuel(q)
    return _race(body)
