"""新问法按核心句计数，检查动作边界和极易混淆的读数。"""
from collections import Counter

from src import command_match, fuel_qa, qa_budget, qa_library, qa_more_phrases
from src import qa_pace, qa_phrases, qa_session, qa_spoken, qa_vehicle, race_intent
from src.query_class import QueryKind, asks_lap_gap, classify
from src.segment_rules import is_full_split


def _core(raw: str) -> str:
    return qa_spoken.trim(qa_library.canonical(raw))


def test_new_core_questions_cover_existing_queries():
    entries = qa_session.ENTRIES + qa_vehicle.ENTRIES + qa_pace.ENTRIES + qa_budget.ENTRIES
    keys = ({e.key for e in entries}
            | {f"fuel_{k}" for k in fuel_qa.LABELS if k != "clarify"}
            | (set(race_intent.LABELS) - {"clarify"}))
    old = {_core(q): e.key for e in entries for q in e.asks.split("|")}
    old.update({_core(q): k for k, q in qa_phrases.phrases()})
    old.update({_core(q): k for k, (*_, forms) in qa_library.PAIRS.items() for q in forms.split("|")})
    more = {}
    for key, raw in qa_more_phrases.phrases():
        core = _core(raw)
        assert core and core not in more, raw
        assert old.get(core, key) == key, raw
        more[core] = key
    assert set(more.values()) == keys
    assert len(more.keys() - old.keys()) >= 13_000
    counts = Counter((old | more).values())
    for e in entries:
        assert counts[e.key] >= 30, e.key


def test_questions_never_match_an_operation_or_a_different_scope():
    for _, raw in qa_more_phrases.phrases():
        assert command_match.match(raw) is None, raw
        assert classify(raw, None) not in (QueryKind.OPERATION, QueryKind.SAFETY), raw
        assert not asks_lap_gap(raw), raw
        assert not is_full_split(raw), raw


def test_direction_units_and_time_references():
    more = {q: key for key, q in qa_more_phrases.phrases()}
    examples = {
        "我上圈比前车快了多少秒": "me_vs_ahead",
        "前车上圈比我快了多少秒": "ahead_vs_me",
        "后车的最佳圈比我的慢了几秒钟": "pace_behind_best_delta",
        "后车上圈比自己的最快圈慢了几秒钟": "pace_behind_last_vs_best",
        "我和后车之间的差距在扩大吗": "behind_trend",
        "我和后车之间的差距每秒扩大了多少": "pace_behind_gap_rate",
        "我上圈比上上圈少烧几升油": "pace_burn_delta",
        "最近三圈平均每圈用了几升油": "pace_burn_average3",
        "最近五圈我总共用了多少升油": "pace_burn_total5",
        "本场比赛总共要跑多少圈": "session_total_laps",
        "本场比赛还要再跑多少圈": "session_laps_left",
        "车上的剩油能再跑多少圈": "fuel_range",
        "现在每小时耗油多少公斤": "plan_hour",
        "完赛再留半圈油每圈最多用几升油": "plan_budget",
        "黑框里快修这项有勾吗": "car_fast_checked",
        "黑框里加油这项有勾吗": "car_fuel_checked",
        "黑框里加油量填了多少升": "car_fuel_choice",
        "黑框里哪些胎打了勾": "car_tyre_choice",
        "上次进站检测时哪条胎最热": "car_tyre_hottest",
        "前后轮的冷胎压各多少千帕": "car_cold_pressure",
    }
    for raw, expected in examples.items():
        assert more[raw] == expected
