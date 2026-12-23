"""扩充后的目录、历史数据来源、语音歧义、同轮位追问和可选模型评估。"""
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from src import qa_library as lib
from src.query_class import QueryKind, asks_lap_gap, classify
from tools.catalog_bench import check, offline, read_tsv, sample
from tools.catalog_embeddings import compatible, independent, references, tune


def test_expansion_has_reachable_readings_and_distinct_answers():
    assert len(lib.LABELS) - len([k for k in lib.LABELS if k.startswith("wheel_")]) >= 150
    assert len(lib.INDEX) >= 20000
    assert len({t for e in lib.ENTRIES for t in e.templates(True)}) >= 3000
    assert all(lib.canonical(q) == key for key, (_, _, q) in lib.INDEX.items())


@pytest.mark.parametrize("name,size", [("catalog_expansion", 326), ("catalog_radio", 210),
                                       ("catalog_acceptance", 161)])
def test_exposed_questions_are_regression_not_future_evaluation(name, size):
    rows = check(read_tsv(Path(__file__).parent / "fixtures" / f"{name}.tsv"))
    assert len(rows) == size
    assert all(r["ok"] for r in rows), [r for r in rows if not r["ok"]][:5]


def test_wheels_require_one_pit_visit_and_explicit_time():
    s = sample()
    assert lib.lookup("右前轮上一次进站的平均胎温是多少") == ("wheel_rf_temp", 0)
    assert "87度" in lib.answer("wheel_rf_temp", s).text
    assert "最少还剩87%" in lib.answer("wheel_rr_wear", s).text
    for field, value in (("session_time", 40), ("wear", 1), ("session_time", s.session_time+1)):
        hist = {**s.tyre_history, "LF": {**s.tyre_history["LF"], field: value}}
        for k in ("wheel_rr_wear", "wheel_rf_temp"):
            assert lib.answer(k, replace(s, tyre_history=hist)).status == "unavailable"
    with offline() as a:
        for q in ("左前轮胎温度多少", "右前轮胎温度多少", "左后轮胎磨损多少", "我现在左前胎磨损多少",
                  "右后胎现在实时还剩多少胎面", "右前胎压是多少", "现在有没有损伤", "刚才进站完成了哪些服务"):
            r = a.ask(q, source="voice")
            assert r["local_status"] == "unavailable" and not r["ai_eligible"], q
        assert a.ask("上次进站左前胎温多少", source="voice")["intent"] == "wheel_lf_temp"
        hist = {**s.tyre_history, "RR": {**s.tyre_history["RR"], "temp": 96.4}}
        with patch.object(a, "snapshot", return_value=replace(s, tyre_history=hist)):
            assert "96.4度" in a.ask("那右后呢", source="voice")["text"]
        assert a.ask("那左前呢", source="text").get("intent") != "wheel_lf_temp"


def test_query_guards_and_limits():
    assert lib.lookup("制动偏置目前调到了百分之几") == ("car_brake_bias", 0)
    for q in ("把制动偏置调到百分之六十", "帮我调到百分之五十", "制动偏置现在调到百分之几",
              "制动偏置目前调到了百分之五十八", "前车制动偏置目前调到了百分之几"):
        assert classify(q, None) is QueryKind.OPERATION
        assert not lib.lookup(q)
    assert classify("今天几号", None) is QueryKind.SAFETY
    assert classify("最近三圈里最快那圈是几号圈", None) is not QueryKind.SAFETY
    for q in ("上圈落后前车多少圈", "近三圈我套了他几圈", "前车领先我几圈", "后车和我现在圈差多少"):
        assert asks_lap_gap(q)
    for q in ("上一次进站左后胎内侧温度", "实时左前胎上回进站测的温度", "上圈油耗和我排名",
              "上次进站四轮最热和最凉的内侧差几度", "上次进站左前胎压", "温跟水温差多少度"):
        assert not lib.lookup(q)
    assert lib.lookup("上次进战右后胎面还剩多少")[0] == "wheel_rr_wear"
    assert lib.lookup("上圈比最近五圈平均圈数快多少")[0] == "ext_vs_avg5"
    assert lib.lookup("上上圈跑了多久")[0] == "ext_prev"
    s = sample()
    assert "高0.1度" in lib.answer("ext_temp_diff", replace(s, oil_temp=100.1, water_temp=100)).text
    assert "约0.1公里" in lib.answer("ext_pit_speed_delta", replace(s, speed_kph=80.1, pit_speed_limit_kph=80)).text


def test_optional_retrieval_never_bypasses_scope_or_calibration():
    refs = list(references(4))
    assert {k for k, _ in refs} == lib.LABELS.keys() | lib.PAIRS.keys()
    assert all(lib.INDEX[q][0] == k for k, q in refs)
    assert not compatible("前车跑了多少", "behind_last")
    assert not compatible("最近四圈平均", "avg3")
    assert not compatible("调到多少", "car_brake_bias")
    assert not compatible("上次进站胎温多少", "car_tyre_temp")
    good = dict(safe=True, expected="car_speed", key="car_speed", score=.91, gap=.15)
    wrong = dict(good, expected="other", gap=.02)
    assert tune([good, wrong])["dev_correct"] == 1
    assert tune([good, dict(wrong, gap=.17)])["dev_correct"] == 0
    assert list(independent([("a", "本场？"), ("a", "本 场"), ("b", "还有几圈")], {"还有几圈"})) == [("a", "本场？")]
    with pytest.raises(ValueError):
        list(independent([("a", "本 场"), ("b", "本场？")], set()))
