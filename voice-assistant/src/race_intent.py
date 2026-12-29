"""识别圈速和赛道邻车问句，保留对象、比较主语、时间范围和单位。"""
from __future__ import annotations

import re

from .phrase_match import normalize
from .segment_rules import is_corner_question, is_segment_question


LAP_LABELS = {
    "last": "上一圈", "best": "个人最佳", "vs_best": "对比个人最佳",
    "vs_prev": "对比上上圈", "avg3": "三圈平均", "avg5": "五圈平均",
    "lap_trend": "近期圈速变化",
}
SIDES = {"ahead": "前车", "behind": "后车"}
LABELS = {**LAP_LABELS, "clarify": "确认比较对象"}
for side, car in SIDES.items():
    LABELS.update({
        f"{side}_gap": f"{car}秒差", f"{side}_trend": f"{car}距离变化",
        f"{side}_last": f"{car}上一圈", f"{side}_best": f"{car}最佳圈",
        f"{side}_vs_me": f"{car}与我的圈速差", f"me_vs_{side}": f"我与{car}的圈速差",
    })

# 不将策略、其他车辆、非秒差、指定历史时段或车辆指令降级为普通比赛数据查询。
_OUTSIDE = re.compile(
    r"为什么|为啥|原因|分析|解释|建议|评价|策略|如何跑|怎么跑|该怎么|怎么开|怎么追|怎么超|怎么防|"
    r"假如|如果|要是|假设|预计|预测|多久能|还要|才能|什么时候|能不能|有机会|哪里|哪[里儿段]|"
    r"要保|应该|守[内外]|守住|防守|(?<!跑)得比|需要|出站|发车|起跑|昨天|上周|前一场|事故|处罚|"
    r"第几名|什么车|什么车型|车位|隔了?[一两\d]辆|间隔[一两\d]台|[二两三四五\d]位|没让|没要|没叫|不想|不必|"
    r"自动|提醒|到时|再叫|再报|通知|一旦|超过就|黑盒|显示|保存|回放|导出|录制|截图|切换|帮我调|"
    r"燃料|油|胎|进站|维修|快修|取消|设置|开关|刹车|转速|引擎|车损|温度|挡位|档位|"
    r"不要|(?<!差)别|不用|不许|不想|不问|不是问|禁止|没问|否认|"
    r"领跑|头车|领头|杆位|冠军|亚军|榜首|第[一二三四五六七八九十\d]|全场|全组|同组|组别|安全车|队友|车号|号车|排位|"
    r"排名|名次|几名|前一名|后一名|上一场|上场|赛道[纪记]录|记录保持|历史|生涯|世界|天气|气温|路面|"
    r"公里|千米|时速|车速|尾速|极速|速度差|直道|直线|速度快|米|英里|迈|车身|车长|km|mph|kph|"
    r"还剩[几多].?圈|剩余|套圈|落后几圈|能跑几圈|分段|分区|赛道段|sector|"
    r"这[一]?圈|本圈|当前圈|正在跑|(?<!一)下圈|下一圈|未来|目标|最佳理论|理论最佳|有效率|"
    r"(?:冲线|过线)(?:时(?!间)|的时候|那会|那一刻)|当时|那时候|当初|起点线|终点线|"
    r"前后车|前后两|车群|两台|两辆|前两|以及|顺便|同时|分别|然后|再问|还有谁|各是|各多|问题|"
    r"差几圈|多少圈|几号|是什么车|是不是要|能否|有多大概率|还能追|追得上|要几圈|"
    r"温差|还剩几秒|剩多少秒|距离结束|到终点|完赛|状态如何|哪种|是不是同|车型|损伤|多久追")
_AHEAD = re.compile(r"前车|前面(?:的)?(?:那|这)?(?:一)?(?:辆|台)?(?:车|对手)?|前方(?:的)?(?:车辆|车|对手)?|"
    r"前一[辆台]|前头|前边|前一个对手")
_BEHIND = re.compile(r"后车|后面(?:的)?(?:那|这)?(?:一)?(?:辆|台)?(?:车|对手)?|后方(?:的)?(?:车辆|车|对手)?|"
    r"后一[辆台]|后头|后边|身后|后一个对手|(?:紧跟|跟着)我(?:的|那|这)")
_BEST = re.compile(r"最佳|最快|最好|最速|最短的?(?:单圈|用时)|(?:个人|快圈|单圈|自己的?)[记纪]录|pb")
_LAST = re.compile(r"上(?:一|个|个完整|一个)?圈|刚(?:才|刚)?(?:跑完|完成|跑的|过线)?(?:的)?[那一]圈|"
                   r"刚跑完|刚(?:才)?那一圈|最后一圈|最近一圈|上一趟|(?:最近|刚).{0,3}(?:完成|跑完)的?那?一?圈|刚过线|刚才.{0,8}过线")
_TIME = re.compile(r"圈速|圈时|单圈|圈用时|跑了多久|圈成绩|计时|几分几秒|刚才?.{0,3}跑了个?多少")
_LAP_CHANGE = re.compile(r"变快|变慢|快了|慢了|快还是慢|变好|变差|提速|退步|进步|趋势|变化|越来越|在快|在慢|"
                         r"提升|下降|上升|递减|递增|加快|放慢|掉速|在降|在升|在掉|涨还是降|往下掉|缩短|走势|起色|一圈比一圈|越[开跑]越")
_CLOSING = re.compile(r"追|拉[大开近远]|扩大|缩[小短]|变[远近大小]|越[来越离]|接近|靠近|逼近|远离|"
                      r"赶[上下近]|接[近上]|收[窄缩]|甩|咬|迫近|缩减|变[化动]|趋势|在[增减]|丢[失掉]|贴近|"
                      r"更近|更远|近了|远了|小了|大了|缩吗|在掉|缩水|走向|涨了|降了|往哪边走|越紧|贴[上了]|走远|跟不上|"
                      r"往下掉|怎么变|吃掉.{0,3}优势|靠过来|掉下去")
_GAP = re.compile(r"差距|间隔|距离|车距|秒差|领先|落后|相距|相隔|多远|差|隔|离|几秒|多少秒|几多秒|"
                  r"有多近|多近|gap|多少时间|还多久|间隙|时间优势")
_COMPARE = re.compile(r"比(?!赛)|相对|谁|较|和|跟|对照|快了|慢了|差|快多少|慢多少|快过|慢过|追平|平我|快到|落后|离|赶上|距|够上|赢了|胜过")
_PACE = re.compile(r"快|慢|跑赢|赢了|胜过|节奏|圈速差|圈时差|用时差|单圈差")
_AVG = re.compile(r"平均|均值|均圈|均[时用]|平摊|摊下来")


def candidate(text: str) -> str | None:
    # 通用 normalize 会收敛重复汉字，不能把“上上圈”错当成“上圈”。
    q = normalize(re.sub(r"上\s*上(?:一)?[圈圏]", "前次计时圈", text))
    # “刚跑完的这圈”已结算。单独的“这圈”仍指正在跑的圈，不能用上圈替代。
    q = re.sub(r"刚(?:才我?|(?:才我?)?(?:(?:跑完|完成|过线)的?|跑的)我?)这一?圈", "上一圈", q)
    q = re.sub(r"这一?圈刚过线", "上一圈", q)
    q = re.sub(r"前(?:头|面)的?(?:那|一)圈", "前次计时圈", q)
    q = re.sub(r"前面(?:这|刚跑的)(?=[三五35]圈)", "最近", q).replace("仨圈", "三圈")
    if not q or len(q) > 64 or _OUTSIDE.search(q) or is_segment_question(q) or is_corner_question(q):
        return None
    if re.search(r"\d{2,}|[01246789]|[四六七八九十]圈|[三五35]圈前|均速|过去一圈的差距", q):
        return None
    # 只能在本地只读查询中使用这些转写替换。
    q = re.sub(r"帮我|给我|告诉我|替我|麻烦你|我想知道", "", q)
    q = q.replace("圈诉", "圈速").replace("圈素", "圈速").replace("前扯", "前车")
    # SenseVoice 会把“后车”转写成“候车”。仅在有计时或车距线索时纠正。
    if "候车" in q:
        if re.search(r"候车[室厅站区亭]|公交|火车|车票", q) or not re.search(r"圈|秒|快|慢|差|追|距离|多远|离我多近|拉开|接近", q):
            return None
        q = q.replace("候车", "后车")
    q = re.sub(r"([三五35])个(?:完整|单)?圈", r"\1圈", q)
    if re.search(r"[35](?!圈)", q):
        return None
    if _AHEAD.search(q) and _BEHIND.search(q):
        return None
    if not (_AHEAD.search(q) or _BEHIND.search(q) or re.search(
            r"圈|最佳|最快|最好成绩|个人[记纪]录|pb|快|慢|节奏|用时|差距|车距|差值|间隔|差.{0,2}几秒|差多少|过线|谁.{0,2}追|接近|近了|进步|退步|刚.{0,4}跑|隔多久", q)):
        return None
    return q


def _neighbor(q: str, side: str, pos: int) -> str | None:
    best, last = _BEST.search(q), _LAST.search(q)
    if (_AVG.search(q) or "前次计时圈" in q or re.search(r"[三五35两]圈|几圈|多少圈|几秒后(?!车|面|边|方|头)", q)
            or (best and (last or re.search(r"比(?!赛)|谁|差|快过|慢过|和我|(?<!紧)跟我", q)))):
        return None
    if best:
        return f"{side}_best"
    if "谁领先" in q or "谁在前" in q:
        return None
    if re.search(r"(?:甩[了开]|领先|落后).{0,8}(?:多少|几秒|多远)", q) and not last:
        return f"{side}_gap"
    # “我在追的前车”指明车辆，“前车在追我吗”才是在询问车距变化。
    movement = re.sub(r"(?:[正在紧]?追我?的|[这近那]几秒)", "", q)
    if _CLOSING.search(movement):
        if last or re.search(r"多久|哪(?!边走)|怎么(?!变)|多少秒|多少时间|几秒", movement):
            return None
        return f"{side}_trend"
    pace, compares = _PACE.search(q), _COMPARE.search(q)
    if last and re.search(r"车距|距离|领先|落后|间隔|差距", q) and not _TIME.search(q):
        return None
    compared_laps = (last or _TIME.search(q) or "一圈" in q) and re.search(
        r"比(?!赛)|谁|更[短长]|哪[个辆]|相差|多[花用]|少[花用]|差了?[几多]|跑过|赢我|胜我|"
        r"圈(?:速|时|用时)(?:落后|领先)|有.{1,10}[快慢]吗", q)
    if (pace and (compares or re.search(r"快我|慢我|有我|跑赢|我[快慢]|[快慢]后[车面]", q))) or compared_laps:
        # “前车比我”和“我比前车”使用同一对计时，但按提问主语组织回答。
        before = re.sub(r"(?:我|咱)(?:的|正)?$", "", q[:pos]) if re.search(r"我|咱", q[pos:]) else q[:pos]
        me_first = ("我" in before or "咱" in before or before.endswith("比")
                    or bool(re.match(r"(?:[跟和].{1,7}比|比起.{1,12})我", q)))
        return f"me_vs_{side}" if me_first else f"{side}_vs_me"
    if last or _TIME.search(q):
        return f"{side}_last"
    if _GAP.search(q):
        return f"{side}_gap"
    if pace and ("我" in q or "咱" in q):
        return f"me_vs_{side}" if "我" in q[:pos] else f"{side}_vs_me"
    if re.search(r"情况|怎么样|什么水平|多快|快吗|呢$|现在多少", q) or q in SIDES.values():
        return "clarify"
    return None


def match(text: str) -> str | None:
    q = candidate(text)
    if not q:
        return None
    for side, pattern in (("ahead", _AHEAD), ("behind", _BEHIND)):
        if target := pattern.search(q):
            return _neighbor(q, side, target.start())

    if re.search(r"他|她|对手|那辆|那台|那人|那位|那个[车人]|旁边|身边", q):
        return "clarify" if any(p.search(q) for p in (_TIME, _GAP, _PACE, _LAST, _CLOSING)) else None
    if re.search(r"领先|落后|跟车", q) and not _BEST.search(q):
        return None
    if _AVG.search(q):
        if _BEST.search(q) or "比" in q or "速度" in q:
            return None
        if re.search(r"[三3]圈", q):
            return "avg3"
        if re.search(r"[五5]圈", q):
            return "avg5"
        return "clarify" if _TIME.search(q) else None
    if re.search(r"前次计时圈|再上一圈|前一圈|之前那圈|往前那一?圈|上一次过线|两(?:个(?:完整|单)?)?圈", q):
        if _BEST.search(q):
            return None
        if _COMPARE.search(q) or re.search(r"变化|有进步|快慢|更快|哪个[快慢]", q):
            return "vs_prev"
        return None
    if _BEST.search(q):
        if re.search(r"哪一圈|第几圈|几个(?!十分之一秒|零点一)|谁|什么时候|几圈", q):
            return None
        if _COMPARE.search(q) or "慢" in q or _LAST.search(q):
            return "vs_best"
        if re.search(r"圈|个人|pb|我|用时|最好成绩", q):
            return "best"
        return None
    if _LAP_CHANGE.search(q) and re.search(r"最近|近几|这几|过去|连续|圈速|节奏|近[三3]圈|一圈比一圈|单圈|圈时", q):
        if re.search(r"[五5]圈", q):
            return None
        return "lap_trend"
    if _LAST.search(q) or _TIME.search(q) or "之前那一圈" in q:
        if re.search(r"几圈|[二三五235]圈|稳定|赛道|干净|有效|失误|表现|正常|怎么样|最佳段", q):
            return None
        if _COMPARE.search(q) or re.search(r"快不快|慢不慢|快吗|慢吗|有没有快|有没有慢|进步|退步|提高", q):
            return "clarify"
        return "last"
    if re.search(r"谁.{0,3}[快慢追]|(?:我|比我)?[快慢]了?[几多]|差几秒|差多少|差距|车距|更近了|越追越近|间隔|差值", q):
        return "clarify"
    return None
