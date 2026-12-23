"""车辆查询验证只读字段、同次进站约束和与进站指令的边界。"""
from dataclasses import replace

import pytest

from src import command_match
from src.phrase_match import normalize
from src.qa_vehicle import ENTRIES
from src.query_class import QueryKind, asks_lap_gap, classify
from src.telemetry import DerivedTracker, SimTelemetry, Snapshot


READ = {e.key.removeprefix("car_"): e.read for e in ENTRIES}


def _history():
    return {w: dict(wear=.90 - i * .01, temp=86. + i, session_time=600.)
            for i, w in enumerate(("LF", "RF", "LR", "RR"))}


def test_vehicle_entries_require_data_and_render_without_guessing():
    live = SimTelemetry(rpm=7310., gear=4, voltage=13.7, pit_sv_flags=0x7f, pit_sv_fuel=24.,
                        session_time=605., tyre_history=_history()).read()
    expected = {
        "speed": "187.2公里每小时", "gear": "4档", "rpm": "7310转每分钟",
        "water_temp": "86度", "oil_temp": "102度", "voltage": "13.7伏",
        "brake_bias": "54.2%", "abs": "3档", "tc": "4档", "setup_modified": "未修改",
        "wing": "12", "antiroll": "前轴1，后轴6", "pits_open": "开放",
        "pit_road": "不在维修区通道内", "pit_stall": "不在维修位上",
        "service_active": "当前未进行", "repair_required": "0秒", "repair_optional": "0秒",
        "fast_count": "2次", "pit_limit": "60公里每小时", "tow": "0秒",
        "fuel_checked": "已勾选", "fuel_choice": "勾选了加油，预选24升",
        "tyre_choice": "四条胎都已勾选", "fast_checked": "已勾选", "tearoff_checked": "已勾选",
        "cold_pressure": "前轮145千帕，后轮148千帕",
        "tyre_wear": "左前90%，右前89%，左后88%，右后87%",
        "tyre_temp": "左前86度，右前87度，左后88度，右后89度",
        "tyre_hottest": "右后胎，89度", "tyre_worst": "右后胎，87%", "tyre_spread": "3度",
    }
    assert {key: read(live) for key, read in READ.items()} == expected
    for e in ENTRIES:
        assert e.read(Snapshot(connected=True)) is None
        for template in e.templates(True):
            assert template.count("{v}") == 1
            assert e.read(live) in template.format(v=e.read(live))
        for template in e.templates(False):
            assert "{" not in template


def test_no_query_can_be_executed_as_a_pit_command():
    seen = set()
    for e in ENTRIES:
        for question in e.asks.split("|"):
            assert normalize(question) not in seen, question
            seen.add(normalize(question))
            assert command_match.match(question) is None, question
            assert classify(question, None) not in (QueryKind.SAFETY, QueryKind.OPERATION), question
            assert not asks_lap_gap(question), question


@pytest.mark.parametrize("invalid", [False, True, "1", -2, float("nan"), float("inf"), 1e9])
def test_malformed_readings_are_not_cast_to_valid_numbers_or_states(invalid):
    s = Snapshot(rpm=invalid, water_temp=invalid, oil_temp=invalid, speed_kph=invalid,
                 gear=invalid, voltage=invalid, abs_level=invalid, tc_level=invalid,
                 pit_sv_flags=invalid, repair_required_s=invalid, repair_optional_s=invalid,
                 tow_time_s=invalid, fast_repairs_available=invalid, pit_speed_limit_kph=invalid,
                 brake_bias=invalid)
    assert all(read(s) is None for read in READ.values())


def test_differentiate_neutral_reverse_zero_levels_and_missing():
    assert READ["gear"](Snapshot(gear=0)) == "空档"
    assert READ["gear"](Snapshot(gear=-1)) == "倒档"
    assert READ["gear"](Snapshot(gear=1.5)) is None
    assert READ["abs"](Snapshot(abs_level=0.)) == "0档"
    assert READ["tc"](Snapshot(tc_level=2.2)) is None
    assert READ["fast_count"](Snapshot(fast_repairs_available=0)) == "0次"
    for v in (0, 1, None, "False"):
        assert READ["pits_open"](Snapshot(pits_open=v)) is None
    assert READ["pits_open"](Snapshot(pits_open=False)) == "关闭"


def test_keep_pit_flags_distinct_from_available_services_and_previous_settings():
    s = Snapshot(pit_sv_flags=0, pit_sv_fuel=20., fast_repairs_available=1)
    assert READ["fuel_choice"](s) == "未勾选加油"
    assert READ["fast_checked"](s) == "未勾选"
    assert READ["fast_count"](s) == "1次"
    assert READ["tyre_choice"](s) == "没有勾选换胎"
    partial = replace(s, pit_sv_flags=0x10 | 0x20 | 0x01 | 0x08)
    assert READ["tyre_choice"](partial) == "勾选了左前、右后胎"
    assert READ["tearoff_checked"](partial) == "已勾选"
    assert READ["fast_checked"](partial) == "未勾选"
    assert READ["fuel_choice"](partial) == "勾选了加油，预选20升"
    assert READ["fuel_choice"](replace(partial, pit_sv_fuel=None, pit_fuel_add=35)) is None
    assert READ["fuel_checked"](replace(s, pit_sv_flags=255)) is None


def test_timers_and_setup_cannot_imply_a_clearance_or_unit():
    s = Snapshot(repair_required_s=.02, repair_optional_s=65.5, tow_time_s=0)
    assert READ["repair_required"](s) == "1秒"
    assert READ["repair_optional"](s) == "1分6秒"
    assert READ["tow"](s) == "0秒"
    assert READ["wing"](Snapshot(car_setup={"Chassis.Rear.WingAngle": "8.5 deg"})) == "8.5度"
    assert READ["wing"](Snapshot(car_setup={"Other.WingAngle": "7"})) is None
    assert READ["wing"](Snapshot(car_setup={"Chassis.Rear.WingAngle": "6\n修改"})) is None
    assert READ["antiroll"](Snapshot(car_setup={"Chassis.Front.ArbSetting": "3"})) is None


def test_cold_pressure_is_separate_from_in_pit_history():
    s = Snapshot(tyre_cold_pressure={"LF": 151., "RF": 152., "LR": 155., "RR": 155.})
    assert READ["cold_pressure"](s) == "左前151千帕，右前152千帕，左后155千帕，右后155千帕"
    s.tyre_cold_pressure["RR"] = float("nan")
    assert READ["cold_pressure"](s) is None


@pytest.mark.parametrize("bad", [{"session_time": 601}, {"wear": 1}, {"wear": -1}, {"wear": None}])
def test_no_mixed_pit_visits_or_default_wear(bad):
    s = Snapshot(session_time=602, tyre_history=_history())
    s.tyre_history["RF"].update(bad)
    for key in ("tyre_wear", "tyre_temp", "tyre_spread", "tyre_hottest", "tyre_worst"):
        assert READ[key](s) is None


def test_only_use_validated_history_never_raw_current_tyres():
    t = DerivedTracker()
    s = Snapshot(connected=True, lap_completed=3, session_id=(1, 1),
                 session_time=600., in_pit_stall=False, tyre_raw=_history())
    assert READ["tyre_temp"](t.update(s)) is None
    captured = t.update(replace(s, in_pit_stall=True))
    assert READ["tyre_hottest"](captured) == "右后胎，89度"
    later = t.update(replace(s, session_time=615., tyre_raw={}))
    assert READ["tyre_hottest"](later) == "右后胎，89度"
    assert READ["tyre_hottest"](replace(later, session_time=599.)) is None
    later.tyre_history["LF"]["temp"] = None
    assert READ["tyre_temp"](later) is None
    assert READ["tyre_worst"](later) == "右后胎，87%"
    assert READ["tyre_temp"](t.update(replace(s, session_id=(2, 0)))) is None
