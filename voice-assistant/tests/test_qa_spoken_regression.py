"""第九阶段。保留首测后的样本做回归，同时检查无标点转写。"""
from pathlib import Path

import pytest

from src import command_match, qa_confidence, qa_library, qa_pit_readings, qa_readings
from tools.catalog_bench import check, offline, read_tsv, summary


FIXTURES = Path(__file__).parent / "fixtures" / "spoken"


@pytest.mark.parametrize("name,count,minimum", [
    ("contrasts", 112, 56),
    ("round_1", 244, 162),
    ("round_2", 160, 99),
    ("acceptance", 102, 62),
])
@pytest.mark.parametrize("remove_punctuation", [False, True])
def test_spoken_regression(name, count, minimum, remove_punctuation):
    cases = read_tsv(FIXTURES / f"{name}.tsv")
    if remove_punctuation:
        cases = ((k, qa_library.canonical(q)) for k, q in cases)
    rows = check(cases)
    assert len(rows) == count
    assert not [x for x in rows if x["executable"] or x["actual"] and x["actual"] != x["expected"]]
    assert summary(rows)["correct"] >= minimum


def test_grammar_only_returns_supported_intents():
    known = set(qa_library.LABELS) | set(qa_library.PAIRS)
    for key, _ in (*qa_readings._CURRENT, *qa_pit_readings._READINGS):
        assert key in known
    for pattern, _ in qa_readings._BY_SIDE:
        assert all(pattern.format(side) in known for side in ("ahead", "behind"))
    for prefix, _ in qa_readings._BY_WINDOW:
        assert all(prefix + number in known for number in ("3", "5"))


def test_original_race_misses_variants_and_silent_preview_agree():
    with offline() as a:
        for key, text in read_tsv(FIXTURES / "contrasts.tsv"):
            if key == "other":
                continue
            for prefix in ("", "领航员，", "工程师，"):
                q = prefix + text
                a._previous_local = None
                pre = a.explain(q)
                rec = a.ask(q, source="keyboard")
                assert not rec.get("cc_action") and rec.get("intent") == key, q
                assert pre["route"] == rec["layer"]
                assert pre["local_confidence"] == rec["local_confidence"] >= 55


def test_no_indirect_reading_for_another_scope():
    with offline() as a:
        for q in ("上次进站还剩多少", "上次进站还剩百分之几", "上圈转速有多高",
                  "后车手头还剩几次快修", "前后车从起跑到现在谁离我更近",
                  "从发车起的平均速度多少", "上一圈里用了几个事故点", "水温加上油温多少度",
                  "我这一棒已经跑完了几圈", "我最快理论圈能跑多少", "上圈后半段的机油温度呢"):
            r = a.ask(q, source="voice")
            assert r.get("local_status") != "answered", (q, r)
        r = a.ask("这会儿的瞬时油耗折成每小时多少升")
        assert r["local_status"] == "unavailable" and "公斤" in r["text"]


def test_wording_alone_cannot_bypass_lap_gap_protection():
    with offline() as a:
        for q in ("前车比我快几圈", "我慢后车多少圈", "前车比我快了多少个圈",
                  "后车比我少跑了几圈", "我和前车最佳圈差多少圈"):
            r = a.ask(q)
            assert r["layer"] == a.explain(q)["route"] == "safety", q
            assert not r.get("ai_eligible")
        for q, expected in (("前车比我快几秒", "ahead_vs_me"), ("前车跑完几圈了", "pace_ahead_completed"),
                            ("后车的最快圈跟我的最快圈差多少", "pace_behind_best_delta")):
            assert a.ask(q)["intent"] == expected


def test_explicit_operations_stay_operations_and_never_use_reading_grammar():
    for q in ("加十升油", "换右后", "取消快修", "撕膜", "换四条胎", "这次进站加满"):
        action = command_match.match(q)
        assert action and action["kind"] != "unsupported", q
        assert qa_pit_readings.match(qa_library.canonical(q)) is None
    assert qa_confidence.THRESHOLD == 55
