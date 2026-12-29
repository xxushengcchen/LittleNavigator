"""对只读问题打分。分数用于排序和分流，不是语音识别概率或遥测可靠度。"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
import re

from . import fuel_qa, qa_library as lib, qa_spoken, race_intent

# 由 tools.routing_bench 在开发集上选择。相等时允许本地回答。
THRESHOLD = 55


@dataclass(frozen=True)
class Proposal:
    key: str | None = None
    score: int = 0
    method: str = "unknown"
    variant: int = 0

    @property
    def accepted(self):
        return self.key is not None and self.score >= THRESHOLD

    def trace(self):
        return {"local_confidence": self.score, "local_threshold": THRESHOLD,
                "local_match": self.method, "local_candidate": self.key}


# 任一限定都可能改变问题。即使几个字与库内说法相同，也不能删掉后套用本车当前读数。
_OUTSIDE = re.compile(
    r"假设|假如|如果|要是|倘若|假定|预测|将来|下(?:一)?圈|之[前后]会|以后会|"
    r"上一场|上场比赛|上局|昨天|明天|去年|上周|刚开赛|发车时|发车那|起跑时|起步时|"
    r"以[后前]的|那时候|那会儿的|当时|过线时|出站时|刚进站时|雨停后|曾经|历史最高|"
    r"[一二三四五六七八九十\d]+号[车选]|车号|车手名|别人的|他[的那]|她的|队友|对手的|"
    r"头车|领跑者|领跑的|旁边的|隔壁|退赛|安全车|其他车手|那个人|第[一二三四五六七八九十\d]+名的|"
    r"别报|别读|别说|别念|别查|别再|不想|(?<!需)不需要|没在问|不必|不要报|不要告诉|并非|不是问|不是要|"
    r"为什么|怎么办|怎么调|应不应该|建议|原因|下个弯|[一二三四五六七八九十\d]+号弯|直道末|"
    r"每加仑|美制|英里|英尺|mph|华氏|毫升|每公里|百公里|换算成|多少钱|块钱|油价")
# 事故点读数只表示已累计数量，不能用作剩余额度。
_INCIDENTS = re.compile(r"事故点|事故分|事故数|艾克斯|(?:几|多少)个?[x叉差]")
_ALLOWANCE = re.compile(r"剩|额度|余量|余额|还能|还可以|可用|能用|允许|容许|上限|限额|最多|再拿|再吃|再得|被罚|罚时|取消资格")


def scope_conflict(q: str, key: str | None = None) -> bool:
    """相似字串不能代替缺失的统计范围、测量对象和参照值。"""
    return bool((_INCIDENTS.search(q) and _ALLOWANCE.search(q))
                or re.search("无事故|零事故|有效圈数|有效单圈|干净圈|理论|比平时|平常相比|这(?:一)?棒|这段长距离", q)
                or (key != "session_elapsed" and re.search("从起跑|从发车", q))
                or (_INCIDENTS.search(q) and re.search("上一?圈|这一?圈|每圈|单圈|新[增添得]|增加|涨了|添了|多了|第几圈", q))
                or re.search(r"上一?圈.*(?:转速|电压|风速|湿度|车速|挡位|档位)|(?:转速|电压|风速|湿度|车速|挡位|档位).*上一?圈", q)
                or re.search(r"(?:气温|水温|油温|路温|地温).*加(?:上|起来)", q)
                or re.search("(?:赛道|地面|路面)的?湿度", q) and "百分" in q)


# 在未识别整句时，仅放行有明确主题的量。相似度不能决定车辆、窗口、指令、测量单位。
_ANCHORS = {
    "session_position": r"总排|全场|所有组|总榜|总名次",
    "session_class_position": r"组内|组别|组里|我组|同组|同级|组排|组中",
    "session_incidents": r"事故点|事故分|[几少]个?[x叉]",
    "session_track_temp": r"地温|路温|(?:赛道|地面|路面|沥青).*温度",
    "session_air": r"气温|(?:空气|环境|室外).*温度",
    "session_wetness": r"(?:赛道|路面|地面).*[湿干潮]",
    "session_yellow": r"黄旗", "session_flags": r"(?:什么|啥|哪种|哪面)旗|旗号|旗语",
    "session_lap": r"第几圈|当前圈号", "session_completed": r"(?:完成|跑完|已跑).*(?:几圈|多少圈)",
    "session_time_left": r"(?:还剩|还有|离结束|倒计时).*(?:多久|时间|分钟|几分|几秒)",
    "session_laps_left": r"(?:还剩|还要|还有|剩下).*(?:几圈|多少圈)",
    "car_speed": r"时速|车速", "car_rpm": r"转速",
    "car_pit_limit": r"(?:进站|维修区|站内|pit).*限速",
    "car_water_temp": r"水温|冷却液温度", "car_oil_temp": r"油温|机油温度",
    "car_fast_count": r"(?:快修|快速维修).*(?:有几|剩|次数)|(?:还剩|还有).*快修",
    "car_brake_bias": r"(?:刹车|制动)(?:平衡|偏压|偏置|分配|前后分配)",
    "plan_percent": r"(?:油箱|油表|油量|剩油).*(?:几成|百分之|百分比)",
    "fuel_level": r"剩余油量|还剩几升|剩多少油|还剩多少升",
    "fuel_range": r"(?:油|续航).*(?:还能跑|还够跑|能撑|够开).*(?:几圈|多少圈)",
    "pace_burn_last": r"(?:上一?圈|刚跑完那圈).*(?:烧|用了|耗油|油耗)",
    "ext_engine_alert": r"(?:发动机|引擎).*(?:报警|警报|告警|警告)",
}
_ANCHORS = {k: re.compile(v) for k, v in _ANCHORS.items()}
_UNCERTAIN = re.compile(
    r"要不要|能不能|可不可以|怎么|是否应该|该不该|能否|会不会|不够|够不够|什么情况下|多久后|"
    r"刚才|此前|之前|之后|以后|过去|最近|下一|上一场|上次|下次|下一次|起跑|起步|发车|现在比|"
    r"快了|慢了|差距|变化|增加|下降|上涨|相比|相差|对比|最高|最低|平均|最快|最慢|几次进站|"
    r"内侧|外侧|换|补油|勾选|取消|调整|调到|打开|关闭|设置|清空|加油|加满|清除|快修一下|"
    r"两个|分段|几个弯|[一二两三四五六七八九十\d]+(?:辆车|台车|分钟|个?圈|秒前)|"
    r"第[一二两三四五六七八九十\d]+|领跑|领先|落后|旁边|左边|右边|胎|预估|预计|预测|"
    r"会有|估计|明天|今天早|昨天|小时前|公里数|多少米|每秒|油压|油门|额度|上限|规则|要罚|多少钱|油价|负担|"
    r"最好|最坏|最差|限制|少了|多了|够吗|时的|时候|时我|条件|和|以及|还有没有问题|顺便|连同|但是|还是|外加|或者|"
    r"超过|还差|差几|差多|多出|改过|维修倒计时|修车|几倍|多大|几次进|适合|适宜|合适|危险|低了|高了|"
    r"挂多久|什么时候|如何|怎么|应该|是否|过高|过低|警戒|朋友|这节奏|没说|不问|不是|不要|不用|别想|开赛|比赛开始|"
    r"过了|没有了|之前|进站后|开始那|快修后|目标|价格|赛事|英制|百分之[一二三四五六七八九十\d]")

_QUALIFIER = re.compile(
    r"重启|重开|刚出来|刚结束时|刚开始时|刚起跑|当时|复赛|练习赛|排位赛|暖胎圈|编队圈|比赛前|"
    r"该守|该攻|守住|挡住|值得|能追|有机会|建议|合适|最佳时机|前半段|后半段|第[一二三四五六七八九十0-9]+段|"
    r"直线段|隧道|路肩|弯|计时段|计时点|中间段|扇区|发车区|(?<!冲线)那会儿|那一刻|当年|那时候|先前|"
    r"刚才.*(?:时候|的那台|当时)|上次出站|上一次出站|出站的?时候|进站以前|赛前|当初|最开始|"
    r"隔[一二两三四五六七八九十\d]+[台辆位]|再[前后]|他[前后]|跟他|他跟|她跟|跟她|第二[辆台]|"
    r"领跑|领先者|领头|对手|队友|同队|那[个名]车手|旁边|其他车|[左右]边那|谁的车|"
    r"不包括|排除|去掉|扣除|不计|不看|不含|不考虑|除去|算上停|只算黄|平均掉|每拿|倒推|"
    r"我能追|追上|车身|分之一圈|开尔文|摄氏转|英制|平方秒|毫秒|折合|折算|消耗率|每升油|每烧|"
    r"直道|弯道|弯心|出弯|进弯|刹车段|第几段|下坡|上坡|加速段|赛段|分段|撞墙|擦墙|碰撞|撞车|出事|车舱|驾驶舱|车内温度|变速箱|差速器|刹车油|怠速|空挡|换台车|换车|"
    r"夺冠|拿奖|领奖|晋级|刷圈|冲刺|天黑|天亮|结冰|开锅|峰值|初始|出厂|亮灯|额外|"
    r"(?:黄旗|绿旗|蓝旗|红旗|方格旗|事故|刚开赛|开赛|启动|冷车|热车|熄火|起步)(?:时|前|那会)|"
    r"上[一]?圈.*(?:旗|警报|告警|水温|机油温|发动机|气温|车速)|(?:发动机|引擎|旗号|水温|气温|车速).*上[一]?圈|"
    r"(?<!这)(?<!赛)会(?:亮|有|出|过|变|进|跑|被|让|给|触发|受|开|停|报警)|该(?:怎|咋|开始|提速|进站|换|冲)|"
    r"(?:秒|分钟|小时|个弯|几圈)[以之过]?后(?!车|面|方|边)|[一二三四五六七八九十\d]+圈(?:之|以)?后|"
    r"赛后|最后能|最终能|按这节奏|按我这节奏|刷新|预测|可能会|"
    r"几倍|倍数|高几个点|比值|百分比比|变化率|涨了|降了|平均时速|"
    r"换算|公制|英制|按克|多少克|毫升|每百|每千|每秒钟|磅|美元|块钱|"
    r"当时|那一刻|曾经|之前还|刚出站|以往|过去一小时|到底要不要|不必|不要报|别管|不用管|别告诉|没说要|"
    r"朋友|其他人|对方的|(?<![级组])别的车|同队|同伴|队里|起步那|对面那|刚才那位|那名|新纪录")

# 固定搭配中的同音转写。只重试只读目录，不将改写后的句子交给命令或模型。
_ASR = (
    (re.compile(r"^(?:现在|场上|当前)?是?(?:什么|啥)[七棋]$"), "现在什么旗"),
    (re.compile(r"^(?:快收|快休)(?=勾上了吗$|还剩几次$|还有几次$)"), "快修"),
    (re.compile(r"^(?:现在)?(?:赛到|晒到|再到)(?=温度是?多少度?$)"), "赛道"),
    (re.compile(r"^(?:现在)?(?:赛到|晒到|再到)湿度是?多少$"), "赛道干湿情况"),
    (re.compile(r"^(最近|近|过去)([三五35])[权泉川]的?平均圈[速数]$"), r"\1\2圈平均圈速"),
    (re.compile(r"^(?:我)?(?:现在的?|目前的?)?(?:制动|刹车)偏[制至指](?=多少|是|$)"), "刹车偏置"),
    (re.compile(r"^(?:赛场这边|场上|现在)?汽温(?=有?几度|多少度)"), "气温"),
    (re.compile(r"^(?:现在)?(?:我)?(?:现在)?有多少是固点$"), "我现在有多少事故点"),
    (re.compile(r"^(?:赛到|晒到)(?=现在是干的还是湿的$)"), "赛道"),
    (re.compile(r"^(?:刹车编置|刹车偏指)现在掉到多少了$"), "刹车偏置现在是多少"),
    (re.compile(r"^(?:照这样跑|按现在油耗)?到终点能胜几生油$"), "到终点能剩几升油"),
    (re.compile(r"^(刚才那一?圈|上一?圈)油号(?=多少|几升|$)"), r"\1油耗"),
    (re.compile(r"^((?:上一?次|上回)进站[左右][前后]轮?(?:平均)?)台温(?=多少|几度|$)"), r"\1胎温"),
    (re.compile(r"^(?:现在)?打的(?:啥|什么)棋子$"), "现在什么旗"),
    (re.compile(r"^(?:我的?)?总明次(?=多少|是|$)"), "总名次"),
    (re.compile(r"^(?:现在|场上)?(?:是|有|出)?黄棋(?=了?吗|没有|没|$)"), "黄旗"),
    (re.compile(r"^皮特(?=限速)"), "维修区"),
    (re.compile(r"^(上一?次进站(?:测的)?[左右][前后](?:平均)?)胎问(?=多少度?|几度|$)"), r"\1胎温"),
    (re.compile(r"^(?:主别|组别|组内)(?:地几|第几|排地几)(名|位)?$"), r"组别第几\1"),
    (re.compile(r"^(?:候车|后车)(?=排第几|总排名|上圈|上一圈|离我|差几秒)"), "后车"),
    (re.compile(r"^进(?:战|展|栈)(?=限速|通道限速)"), "进站"),
    (re.compile(r"^(?:上|上一)圈(?:油号|油好|邮耗)(?=多少|几升|$)"), "上一圈油耗"),
    (re.compile(r"^(?:油箱|邮箱|油表)(还剩|剩下|还有)(几|多少)生油?$"), r"油箱\1\2升油"),
    (re.compile(r"^((?:现在|目前|我)?(?:是|排)?)(?:全厂|全场)(?:地几|第几|排地几)(名|位)?$"), r"\1全场第几\2"),
    (re.compile(r"^水文(?=多少度|几度|到几度)"), "水温"),
    (re.compile(r"^油文(?=多少度|几度|到几度)"), "油温"),
)


def _grams(s):
    return set(zip(s, s[1:]))


@lru_cache(maxsize=1)
def _index():
    # 只为弱匹配建立倒排表。常见整句、指令和追问不付检索成本。
    docs, by_gram = [], defaultdict(list)
    for q, (key, _, _) in lib.INDEX.items():
        if key not in _ANCHORS:
            continue
        grams = _grams(q)
        for token in grams:
            by_gram[token].append(len(docs))
        docs.append((key, len(grams)))
    return docs, by_gram


def _nearest(q):
    docs, postings = _index()
    grams = _grams(q)
    counts = Counter(i for token in grams for i in postings.get(token, ()))
    ranked = {}
    for i, count in counts.items():
        key, n = docs[i]
        dice = 2 * count / (n + len(grams))
        if dice > ranked.get(key, 0):
            ranked[key] = dice
    return sorted(ranked.items(), key=lambda it: (-it[1], it[0]))


def _weak(q):
    if not 4 <= len(q) <= 32 or qa_spoken._BLOCK.search(q) or qa_spoken._OTHER.search(q) or _UNCERTAIN.search(q):
        return Proposal(method="out_of_scope")
    anchors = [key for key, pattern in _ANCHORS.items() if pattern.search(q)]
    if len(anchors) != 1:
        return Proposal(method="ambiguous" if anchors else "unknown")
    ranking = _nearest(q)
    if not ranking or anchors[0] != ranking[0][0]:
        return Proposal(method="disagreement")
    key, first = ranking[0]
    second = ranking[1][1] if len(ranking) > 1 else 0
    # 用最高二元字组 Dice 分，若第二意图很接近则扣掉未达到的分差。
    gap = first - second
    if gap <= 0:
        return Proposal(method="tie")
    score = min(89, round(100 * max(0, first - max(0, .15-gap))))
    return Proposal(key, score, "similarity")


@lru_cache(maxsize=1)
def _rule_grams():
    by_key = defaultdict(set)
    for text, (key, _, _) in lib.INDEX.items():
        by_key[key].update(_grams(text))
    return by_key


def _rule_score(key, q):
    # 完整语法本身占 80 分，目录中可核实的连续双字占其余 19 分。
    grams = _grams(q)
    overlap = len(grams & _rule_grams().get(key, set())) / max(1, len(grams))
    # 识别到范围冲突，撤销语法分，仅保留弱相似度证据。
    # 整句查询弯道数量和当前挡位的名词本身也包含“弯”“变速箱”。
    qualified = (q.replace("变速箱", "") if key == "car_gear" else
                 q.replace("弯", "") if key == "session_turns" else q)
    if (_QUALIFIER.search(qualified)
            or ("前次计时圈" in q and key not in ("ext_prev", "vs_prev", "pace_burn_delta"))
            or (key.startswith("vs_") and re.search(r"[三五35]圈", q))
            or (key in ("last", "best", "avg3", "avg5") and
                (qa_spoken._OTHER.search(q) or re.search("前后|旗|本圈|这圈|机油|油量|发动机|排第", q)))
            or (key == "session_time_left" and re.search("必修|选修|修理|维修|拖车|停站", q))
            or (key == "session_incidents" and re.search("排位|名次|几名|排名|车速|油量|快修", q))
            or ("里程" in q and key != "ext_lap_pct")
            or ("进站时" in q and not key.startswith(("car_tyre_", "wheel_")))
            or (key != "plan_hour" and re.search("公斤|千克", q))
            or (not key.startswith(("fuel_", "plan_")) and re.search("预计|推算|到最后", q))):
        return round(45 * overlap)
    return 80 + round(19 * overlap)


def propose(text: str, previous: str = "") -> Proposal:
    """必须在安全、操作和圈差判定之后调用。始终保留用户原句。"""
    if not text or len(text) > 100:
        return Proposal()
    if previous and (key := lib.follow_up(text, previous)):
        return Proposal(key, 100, "follow_up")
    q = lib.canonical(text)
    short = qa_spoken.trim(q)
    hit = None
    if "%" not in text and "％" not in text:
        if direct := lib.catalog_hit(q):
            return Proposal(direct[0], 100, "catalog", direct[1])
        # 这一类先于泛化的“上一圈”规则，否则会把油耗答成圈速。
        if re.fullmatch(r"上一?圈(?:油号|油好|邮耗|游耗|友耗|友号)(?:多少|几升)?", short):
            return Proposal("pace_burn_last", 90, "homophone")
        hit = lib.rule_hit(q)
        if hit and hit[0] in lib.LIMITS:
            return Proposal(hit[0], 100, "limit", hit[1])
    if _OUTSIDE.search(q) or re.search(r"[一二两三四五六七八九十\d]{2,}个?圈.*(?:最|平均|标准差|中位|耗油)", q):
        return Proposal(method="out_of_scope")
    if scope_conflict(q, hit[0] if hit else None):
        return Proposal(method="out_of_scope")
    if hit:
        key, variant = hit
    elif lib.unsupported_scope(text):
        return Proposal(method="out_of_scope")
    elif intent := fuel_qa.match(text):
        key, variant = "fuel_" + intent, 0
    elif intent := race_intent.match(text):
        key, variant = intent, 0
    else:
        if "%" in text or "％" in text or _QUALIFIER.search(short):
            return Proposal(method="out_of_scope")
        for pattern, replacement in _ASR:
            fixed = pattern.sub(replacement, short)
            if fixed != short and (choice := lib.lookup(fixed)):
                return Proposal(choice[0], 90, "homophone", choice[1])
        return _weak(short)
    if key in ("clarify", "fuel_clarify"):
        return Proposal(key, 0, "clarify")
    return Proposal(key, _rule_score(key, short), "rule", variant)
