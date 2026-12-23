"""完整目录、独立口语回归及旧入口的安全边界。"""
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
import time

import pytest

from src import command_match, qa_library as lib
from src.engine import _local_query
from src.telemetry import FLAG_BITS, Snapshot
from tools.catalog_bench import check, offline, read_tsv, sample


def test_whole_catalog_has_reachable_templates_and_missing_data_is_not_zero():
    assert len(lib.LABELS) >= 100 and len(lib.INDEX) >= 5000
    assert len({t for e in lib.ENTRIES for t in e.templates(True)}) >= 1000
    assert len(lib.ENTRIES) == len(lib.BY_KEY)
    counts = {}
    for k, n, raw in lib.INDEX.values():
        assert lib.lookup(raw) == (k, n)
        counts[k] = counts.get(k, 0) + 1
    assert set(counts) == lib.LABELS.keys() | lib.PAIRS.keys()
    for e in lib.ENTRIES:
        s = sample()
        assert e.read(s), e.key
        for available, frame in [(True, s), (False, Snapshot(connected=True, session_flags_known=False))]:
            texts = e.templates(available)
            assert counts[e.key] >= len(texts)
            for n, template in enumerate(texts):
                assert template and template.count("{v}") == int(available)
                r = lib.answer(e.key, frame, variant=n)
                assert r.status == ("answered" if available else "unavailable"), e.key
                assert r.text == template.format(v=e.read(frame))
                assert not any(s in r.text for s in ("None", "{v}", "nan", "inf"))
        for change in (dict(connected=False), dict(t=0), dict(in_garage=True)):
            assert lib.answer(e.key, replace(s, **change)).status == "unavailable"


def test_all_base_forms_through_voice_route_and_command_guards():
    rows = check((k, q) for k, _, q in lib.INDEX.values())
    assert len(rows) == len(lib.INDEX)
    assert all(r["ok"] and not r["executable"] for r in rows), [r for r in rows if not r["ok"]][:3]


def test_three_rounds_of_spoken_text_remain_regression_only():
    rows = check(read_tsv(Path(__file__).parent / "fixtures" / "catalog_spoken.tsv"))
    assert len(rows) >= 340
    assert all(r["ok"] for r in rows), [r for r in rows if not r["ok"]][:5]


@pytest.mark.parametrize("q", [
    "最近五圈平均油门开度", "最近三圈平均油压", "最近三圈平均转速多少", "最近三圈我直道尾速平均多少公里",
    "上圈还有几升油", "上圈过线时还有几升油", "上圈用了多少升冷却液", "他现在事故分多少",
    "前车上一圈排名第几", "上一圈结束时我的组别排名多少", "假设我现在进站还能排组别第几",
    "再跑两圈后还有几圈", "这圈跑完还剩多少圈", "明天这箱油还能跑几圈", "不必告诉我组别名次",
    "这场别管总排名第几", "最近三圈平均和最快圈速分别多少", "我还剩几个事故点",
    "刚刚那个弯还剩几圈", "跑完这一圈我还剩几圈", "前车是我的队友吗", "车速和总排名是多少",
    "接下来还有几圈会下雨", "我不是要查总排名", "我后面有几台车排第几名",
    "过两圈我总排名第几", "别管我刚跑完几圈", "这圈我烧了多少油", "上圈耗油多少毫升", "最快圈速在哪圈",
])
def test_out_of_scope_readings_do_not_fall_back_to_other_measurements(q):
    query = _local_query(q)
    if query:
        assert query.resolve(query.intent, sample()).status != "answered", q


def test_preview_and_followups_have_one_source_session_and_fresh_values():
    with offline() as a:
        s = sample()
        s.session_id = (12, 1)
        a.snapshot = lambda: s
        current = a.ask("我现在排第几")
        assert current["intent"] == "session_position"
        assert a.explain("那组里呢")["route"] == "local_info"
        assert a._previous_local.key == "session_position"
        s.class_position = 2
        assert "第2名" in a.ask("那组里呢")["text"]
        assert a.ask("前车上一圈多少")["intent"] == "ahead_last"
        assert a.ask("那后车呢")["intent"] == "behind_last"
        assert a.ask("前车呢")["local_status"] == "clarify"
        a.ask("最近三圈平均圈速多少")
        assert a.ask("那五圈呢")["intent"] == "avg5"
        a.ask("前车排第几", source="voice")
        assert a.ask("那后车呢", source="keyboard").get("intent") != "pace_behind_rank"
        for change in ("session", "epoch", "time", "operation"):
            a.ask("前车排第几")
            if change == "session":
                s.session_id = (13, 1)
            if change == "epoch":
                s.connection_epoch += 1
            if change == "time":
                a._previous_local = replace(a._previous_local, when=time.monotonic()-21)
            if change == "operation":
                assert a.ask("加十升油")["layer"] == "car_control"
            assert a.ask("那后车呢").get("intent") != "pace_behind_rank"


def test_tyre_readout_is_not_a_change_request_and_race_finish_is_not_a_lap_gap():
    with offline() as a:
        for q in ("实时胎压", "现在轮胎温度多少", "当前轮胎磨损怎么样"):
            r = a.ask(q)
            assert r["local_status"] == "unavailable" and "实时" in r["text"]
        assert a.ask("报下站里测的四条胎温")["intent"] == "car_tyre_temp"
        assert command_match.match("换四条胎")["kind"] == "tyre"
        assert command_match.match("四条胎都换")["kind"] == "tyre"
        assert a.ask("离完赛还差多少圈")["intent"] == "session_laps_left"
        for q in ("前车还差多少圈", "离前车还差几圈", "离完赛还差几圈和前车差几圈"):
            assert a.ask(q)["layer"] == "safety"
        with patch.object(a, "snapshot", return_value=sample()) as read:
            answer = a.ask("气温和地温多少")
            assert answer["intent"] == "both_temp" and "28度" in answer["text"] and "41度" in answer["text"]
            read.assert_called_once()
        with patch.object(a, "snapshot", return_value=replace(sample(), track_temp=None)):
            answer = a.ask("气温和地温多少")
            assert answer["local_status"] == "unavailable" and "28度" in answer["text"]
        capture = dict(a.capture_context(), released_at=time.monotonic()-8)
        assert a.ask("我第几名", extra={"_capture": capture})["local_status"] == "unavailable"


def test_fuel_budget_is_cautious_and_applies_same_interruption_checks():
    s = sample()
    # 8 圈减本圈 0.22 圈，油耗 1.42，剩油 18.4。需油向上、盈余与预算向下取整。
    assert "11.1 升油" in lib.answer("plan_need", s).text
    assert "剩 7.3 升油" in lib.answer("plan_margin", s).text
    assert "2.22 升" in lib.answer("plan_budget", s).text
    assert "差 1.1 升油" in lib.answer("plan_margin", replace(s, fuel_level=10)).text
    assert "余缺不到" in lib.answer("plan_margin", replace(s, fuel_level=11.04)).text
    assert "42%" in lib.answer("plan_percent", s).text
    for change in (dict(session_flags=FLAG_BITS["yellow"]), dict(session_flags_known=False),
                   dict(in_pit_stall=True), dict(fuel_level=float("nan")), dict(tow_time_s=3),
                   dict(session_state=5), dict(laps_remain=0), dict(fuel_per_lap=False)):
        for k in ("plan_margin", "plan_need", "plan_budget"):
            assert lib.answer(k, replace(s, **change)).status == "unavailable"
    timed = replace(s, total_laps=None, session_laps_unlimited=True, laps_remain=None, time_remain_s=100)
    assert "限时赛多算一圈" in lib.answer("plan_need", timed).text
    assert lib.answer("plan_budget", replace(timed, recent_race_pace_laps=())).status == "unavailable"


def test_ibt_units_and_unlimited_repair_marker():
    s = replace(sample(), fast_repairs_available=255, fuel_use_per_hour=102.667)
    for q in ("快修还有几次", "还剩几次快修", "还有几次快休"):
        query = _local_query(q)
        assert query.resolve(query.intent, s).text == "这场比赛的快修不限次数。"
    assert "每小时 102.7 公斤" in lib.answer("plan_hour", s).text
    assert "升" in lib.answer("fuel_level", s).text
    query = _local_query("油耗每小时多少升")
    assert query.resolve(query.intent, s).status == "unavailable"
