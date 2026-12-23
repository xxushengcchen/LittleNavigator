"""离线问答目录。只匹配完整问句，命中后使用同一帧数据，无网络与车辆控制入口。"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import chain
import re
import time

from . import fuel_qa, qa_budget, qa_pace, qa_session, qa_spoken, qa_vehicle, race_intent, race_qa
from . import qa_extended, qa_more_phrases, qa_wheels, qa_wording
from .local_answer import Answer, snapshot_issue
from .phrase_match import normalize
from .qa_phrases import phrases
from .query_class import asks_current_bias
from .telemetry import Snapshot


ENTRIES = tuple(qa_wording.enrich(e) for e in (
    qa_session.ENTRIES + qa_vehicle.ENTRIES + qa_pace.ENTRIES + qa_budget.ENTRIES
)) + qa_wheels.ENTRIES + qa_extended.ENTRIES
BY_KEY = {e.key: e for e in ENTRIES}
# 这些是数据限制提示，不计入可直答意图和模板数。
LIMITS = {
    "live_tyre_temp": ("实时胎温", "没有实时胎温，可以问上次进站测到的胎温。"),
    "live_tyre_pressure": ("实时胎压", "没有实时胎压，可以问冷胎压。"),
    "live_tyre_wear": ("实时磨损", "没有实时磨损读数，可以问上次进站的胎面余量。"),
    "hour_litres": ("瞬时油耗单位", "瞬时油耗按公斤每小时记录，没法直接换算成升。"),
    "service_history": ("上次进站明细", "没有上次进站的服务清单，当前勾选项不能证明做过哪些服务。"),
    "damage_report": ("车损判断", "无法确认具体车损，可以查强制维修和可选维修时间。"),
}
LABELS = {**{f"fuel_{k}": v for k, v in fuel_qa.LABELS.items() if k != "clarify"},
          **{k: v for k, v in race_intent.LABELS.items() if k != "clarify"},
          **{e.key: e.label for e in ENTRIES}}

# 仅允许这几项明确的双读数请求，每个请求固定两个指标，绝不拆开一般语句执行。
PAIRS = {
    "both_repair": ("强制和可选维修时间", "car_repair_required", "car_repair_optional",
                    "维修还剩多久|维修还要多久|修车还要几秒|维修还剩几秒|维修还剩多少时间|还要修多久|"
                    "必修和选修各剩多久|强制和可选维修还剩多久|修车还要多长时间|维修倒计时"),
    "both_fuel": ("油量和续航", "fuel_level", "fuel_range",
                  "还剩多少油还能跑几圈|油量和续航|还剩几升油够跑几圈|剩油和续航一起报|剩几升还能跑几圈|还剩多少升还能开几圈|"
                  "还剩多少油可以跑几圈|还剩几升油还能跑几圈|还有多少油还能跑几圈|剩油多少还能跑几圈"),
    "both_rank": ("总排名和组内排名", "session_position", "session_class_position",
                  "我总排名和组别排名多少|全场和组内各第几|报一下总排名和组内排名|我全场第几组里第几|总排名和组排"),
    "both_gap": ("前后车秒差", "ahead_gap", "behind_gap",
                 "前后车各差几秒|前后车差距|前后车离我多远|我跟前后车各差多少|前后间隔多少秒|前后车的秒差"),
    "both_temp": ("气温和路温", "session_air", "session_track_temp",
                  "气温和赛道温度|气温和地温多少|报一下气温和路温|气温多少赛道多少度|气温地温各多少度|气温和赛道温度分别是多少|"
                  "现在气温和地温多少|赛道温度和气温|气温地温都报一下|地温和气温分别多少"),
    "both_motor": ("水温和油温", "car_water_temp", "car_oil_temp",
                   "水温油温|水温和油温多少|报下水温和油温|水温油温分别几度|油温和水温各多少度"),
    "both_time": ("剩余时间和圈数", "session_time_left", "session_laps_left",
                  "还剩多少时间和圈数|比赛还剩多久还有几圈|剩余时间和圈数|比赛还剩几圈还有多久|剩几圈还剩多少时间"),
    "both_lap": ("上圈和个人最佳", "last", "best",
                 "上一圈和最佳圈各是多少|报一下上圈和个人最佳|上圈和最佳圈速都报一下|上一圈和最快圈各多少秒"),
}

# 口头前缀不需要展开为上万条常驻字符串。只在整句没命中时去掉一次。
PREFIXES = ("请问", "帮我看看", "我想知道", "麻烦看一下", "工程师", "领航员", "问一下", "能告诉我")
_LEADS = tuple(dict.fromkeys(normalize(p) for p in PREFIXES))


def canonical(text: str) -> str:
    # normalize 会合并重复汉字。上上圈和上圈必须在规整前区分。
    q = normalize(re.sub(r"上[\s，,]*上(?:一)?[圈圏]", "前次计时圈", text))
    # 仅在独立读数的固定搭配下纠正同音转写。不要替换一般对话或操作文本。
    q = re.sub(r"^(?:玩晒|完晒|玩赛)(?=(?:需要多少油|剩多少升|还剩几升)$)", "完赛", q)
    q = re.sub(r"^进战(?=限速)", "进站", q)
    q = re.sub(r"^上次进战(?=[左右][前后](?:轮胎?|胎)(?:面|温|磨损))", "上次进站", q)
    q = re.sub(r"^(上一?圈比最近[三五35]圈平均)圈数(?=[快慢]多少$)", r"\1圈速", q)
    q = re.sub(r"^主别地几$", "组别第几", q)
    q = re.sub(r"^候车(?=排第几)", "后车", q)
    return q.replace("气温和低温", "气温和地温")


_NEEDS_NORMALIZATION = re.compile(r"([\u4e00-\u9fff])\1|[^0-9a-z\u4e00-\u9fff]|进战|候车|主别|玩晒|完晒|玩赛|气温和低温")


def _index():
    out = {}
    ordinal = Counter()
    bases = ((e.key, q) for e in ENTRIES for q in e.asks.split("|"))
    doubles = ((key, q) for key, (_, _, _, forms) in PAIRS.items() for q in forms.split("|"))
    for key, raw in chain(bases, phrases(), doubles, qa_more_phrases.phrases()):
        # 内置词条以简体编写。对普通条目省去启动时的繁简转换，线上输入仍完整规整。
        q = canonical(raw) if _NEEDS_NORMALIZATION.search(raw) else raw
        if q in out:
            if key != out[q][0]:
                raise ValueError(f"问句有两种解释 {raw}: {key}, {out[q][0]}")
            continue
        if not q or key not in LABELS and key not in PAIRS:
            raise ValueError(f"未知问句或查询 {raw}: {key}")
        out[q] = (key, ordinal[key], raw)
        ordinal[key] += 1
    return out


INDEX = _index()


def lookup(text: str) -> tuple[str, int] | None:
    if not text or len(text) > 100 or any(c in text for c in "%％"):
        return None
    q = canonical(text)
    return catalog_hit(q) or rule_hit(q)


def catalog_hit(q: str) -> tuple[str, int] | None:
    """规整后的整句或去掉呼叫词的整句，保留原有话术变体。"""
    if hit := INDEX.get(q):
        return hit[0], hit[1]
    for shift, prefix in enumerate(_LEADS, 1):
        if q.startswith(prefix) and (hit := INDEX.get(q[len(prefix):])):
            return hit[0], hit[1] + shift
    short = qa_spoken.trim(q)
    if hit := INDEX.get(short):
        return hit[0], hit[1]
    return None


def rule_hit(q: str) -> tuple[str, int] | None:
    short = qa_spoken.trim(q)
    if _NOT_A_READING.search(q):
        # “过线那圈我做了多少”询问的就是刚完成的圈。其他过线时读数不外推。
        return ("last", 0) if re.fullmatch(r"刚才?过线那一?圈我?(?:做了|跑了|用了)(?:多少|多久|几分几秒)", short) else None
    if asks_current_bias(q):
        return "car_brake_bias", 0
    if wheel_key := qa_wheels.match(short):
        return wheel_key, 0
    if re.fullmatch(r"(?:刚才|上次|刚刚|上回)进站(?:时|已经)?(?:完成|做|执行)了?(?:哪些|什么|啥)(?:服务|项目)?", short):
        return "service_history", 0
    if re.fullmatch(r"(?:这会儿?|现在|目前|当前)?的?(?:瞬时|即时|实时)?油耗(?:折成|折合)?每小时(?:多少|几)升油?", short):
        return "hour_litres", 0
    if re.fullmatch(r"(?:我|我车|车子|赛车|车|现在|目前)*(?:有没有|有|受了)(?:损伤|车损|损坏|伤)(?:吗|没|了没)?", short):
        return "damage_report", 0
    if re.fullmatch(r"(?:现在|当前|此刻)?(?:燃油|瞬时|实时)?(?:油耗)?(?:每|一)小时(?:烧|用油|耗油|用)?"
                    r"(?:多少|几)升油?|瞬时油耗多少升每小时", qa_spoken.trim(q)):
        return "hour_litres", 0
    if m := re.fullmatch(r"(?:我|我的|车上)?(?:当前|现在|实时|眼下)的?(?:四轮|四条胎的)?"
                         r"(胎温|轮胎温度|胎压|轮胎气压|轮胎磨损|胎耗)(?:是|有|还剩)?(?:多少度?|几度|怎么样|多少|呢)?",
                         qa_spoken.trim(q)):
        measure = m[1]
        metric = "temp" if "温" in measure else "pressure" if "压" in measure else "wear"
        return f"live_tyre_{metric}", 0
    if key := qa_spoken.match(q):
        return key, 0
    return None


_NOT_A_READING = re.compile(
    r"没(?:有)?在问|说的?不是|问的?不是|不是在问|不是要读|别再给|退赛|那个人|那位车手|"
    r"多少钱|块钱|电费|折合|油价|费用|上个赛季|上赛季|去年|要是|假使|倘若|以后每|每过|"
    r"往后每|每隔|到时提醒|不用再|别播|不想听|不要再|不是想|不是要问|别再报|"
    r"(?=.*(?:油量|剩油|燃油|几升|油箱|油耗))(?=.*(?:排名|名次|事故点|第几名|胎温|胎压|制动比))|"
    r"上个月|上一站|哪个弯|进站以后|转为|折算成|换算成|每公升|秒以后|"
    r"第[一二两三四五六七八九十\d]+次|(?:出|挥|举|亮|挂).?旗时|旗那会|发车那|开赛那|过线那(?!圈的?(?:成绩|用时|圈速))|刚才那次")


def unsupported_scope(text: str) -> bool:
    """不把未支持的特定时间段降级为全场最佳、最近圈耗或上圈成绩。"""
    q = canonical(text)
    return bool(_NOT_A_READING.search(q) or re.search(r"明天|昨天|假设|别管|不必告诉我|不是要查|不准报|不需要报|别再念|上场比赛|下场比赛|"
                          r"哪一?圈.*(?:最快|最佳|最慢)|(?:最快|最佳|最慢).*哪一?圈|"
                          r"放弃追|要不要追|毫升|百公里|每千米|公斤|加仑|英制|英里|美制|小时以前|分钟前|每公里|升冷却液|"
                          r"刚才过线时还有|上圈还有|上圈过线时|前次计时圈.*油|(?:上圈|上一圈).*(?:剩|还有|余油)", q)
                or re.search(r"[两二三四五六七八九十\d]+(?:个)?圈", q)
                and re.search(r"最[佳快慢好]|最速|中位|极差|耗油|油耗|烧油|总用时|总时间|波动", q)
                or re.search(r"(?:最近|过去|近|刚跑完).+圈.*(?:转速|油门|油压|刹车|电压|水温|气温|胎温)", q)
                or re.search(r"(?:多少|几)升", q) and re.search(r"上圈|上一圈|过线|刚跑完", q))


def answer(key: str, s: Snapshot, *, variant: int = 0) -> Answer:
    if issue := snapshot_issue(s):
        return issue
    if key in LIMITS:
        return Answer(LIMITS[key][1], "unavailable")
    if key.startswith("fuel_"):
        return fuel_qa.answer(key[5:], s)
    if key in race_intent.LABELS:
        return race_qa.answer(key, s)
    if key in PAIRS:
        _, first, second, _ = PAIRS[key]
        a, b = answer(first, s), answer(second, s)
        # 没有数据时分别说清缺了哪项。避免两次重复相同的断连或进站提示。
        if a == b:
            return a
        status = "answered" if a.status == b.status == "answered" else "unavailable"
        return Answer(a.text + b.text, status)
    e = BY_KEY[key]
    value = e.read(s)
    if key == "car_fast_count" and value == "不限次数":
        return Answer("这场比赛的快修不限次数。")
    templates = e.templates(value is not None)
    # 同一种问法对应稳定的措辞，预检不消耗轮次，也能复用本地语音缓存。
    text = templates[variant % len(templates)]
    return Answer(text.format(v=value)) if value is not None else Answer(text, "unavailable")


@dataclass(frozen=True)
class Previous:
    """仅保存上一次已回答的问题类型和上下文，不缓存读数。"""
    key: str
    source: str
    session: tuple | None
    epoch: int
    when: float

    def valid(self, s: Snapshot, source: str) -> bool:
        return (self.source == source and self.session == s.session_id
                and (s.session_id is not None or s.source == "sim")
                and self.epoch == s.connection_epoch and 0 <= time.monotonic() - self.when <= 20)


def follow_up(text: str, previous: str) -> str | None:
    """封闭式短追问。只替换明确的对象或窗口，不解释代词、建议或动作。"""
    q = canonical(text)
    if wheel := qa_wheels.follow_up(q, previous):
        return wheel
    if q in ("那前车呢", "那后车呢", "那前面那辆呢", "那后面那辆呢"):
        side = "ahead" if "前" in q else "behind"
        if "ahead" in previous or "behind" in previous:
            new = re.sub("ahead|behind", side, previous)
            return new if new in LABELS else None
        if previous in ("last", "best"):
            return f"{side}_{previous}"
        if previous in ("session_position", "session_class_position"):
            suffix = "rank" if previous == "session_position" else "class_rank"
            return f"pace_{side}_{suffix}"
    if re.fullmatch(r"那?(?:最近|近)?[三五35]圈呢", q) and previous.endswith(("3", "5")):
        new = previous[:-1] + ("3" if "三" in q or "3" in q else "5")
        return new if new in LABELS else None
    if q in ("那组里呢", "那组别呢", "组内呢", "那组内呢") and previous == "session_position":
        return "session_class_position"
    if q in ("那全场呢", "总排名呢") and previous == "session_class_position":
        return "session_position"
    if previous in ("session_air", "session_track_temp"):
        return {"那地温呢": "session_track_temp", "那路温呢": "session_track_temp",
                "那气温呢": "session_air"}.get(q)
    return None
