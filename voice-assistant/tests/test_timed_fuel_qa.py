"""限时正赛完赛油量。用合成遥测验证估算条件、过线余量和降级。"""
import time

import pytest

from src import fuel_qa
from src.telemetry import DerivedTracker, IrsdkTelemetry, Snapshot


def timed_frame(**fields):
    base = dict(connected=True, source="irsdk", session_type="race", session_state=4,
                session_laps_unlimited=True, session_time_total_s=1800., time_remain_s=450.,
                lap=9, lap_completed=8, lap_last=95., recent_lap_times=((6, 90.), (7, 100.), (8, 95.)),
                fuel_level=13., fuel_per_lap=2., laps_of_fuel=999.)
    base.update(fields)
    base.setdefault("recent_race_pace_laps", tuple((lap, seconds, 2.)
                    for lap, seconds in (base["recent_lap_times"] or ())))
    return Snapshot(**base)


def test_timed_race_from_synthetic_sdk_frames():
    # 直接喂字典，跳过 SDK 实例化。实时剩余圈数的哨兵值不能当成定圈赛圈数。
    reader, tracker = object.__new__(IrsdkTelemetry), DerivedTracker()
    session = dict(SessionNum=1, SessionType="Race", SessionTime="900 sec", SessionLaps="unlimited")
    raw = dict(SessionNum=1, SessionInfo={"Sessions": [session]}, SessionFlags=4, SessionState=4,
               SessionLapsRemainEx=32767, PlayerCarIdx=0, OnPitRoad=False, IsOnTrack=True)
    for lap, elapsed, last in [(1, 0, None), (2, 100, 100.), (3, 190, 90.), (4, 285, 95.)]:
        raw.update(Lap=lap, LapCompleted=lap - 1, LapLastLapTime=last, FuelLevel=25. - 2 * lap,
                   SessionTime=elapsed, SessionTimeRemain=900. - elapsed)
        s = tracker.update(reader._read_frozen(raw))
        if lap == 3:  # 已有油耗，但除去发车圈只有一个有效圈
            assert fuel_qa.answer("finish", s).status == "unavailable"
    assert s.fuel_per_lap == 2. and s.laps_remain is None
    assert "多留一圈也够完赛" in fuel_qa.answer("finish", s).text
    del session["SessionLaps"]
    unknown = tracker.update(reader._read_frozen(raw))
    assert fuel_qa.answer("finish", unknown).status == "unavailable"


@pytest.mark.parametrize("fuel,expected", [
    (8.999, "油不够完赛"), (9., "油可能不够"), (11.999, "油可能不够"),
    (12., "余量不足半圈"), (12.999, "余量不足半圈"), (13., "多留一圈也够完赛"),
])
def test_timed_reserve_uses_raw_fuel_and_both_pace_bounds(fuel, expected):
    # 450 秒按 100 秒一圈跑 4.5 圈，按 90 秒一圈跑 5 圈，再为过线留一圈。
    s = timed_frame(fuel_level=fuel)
    finish = fuel_qa.answer("finish", s)
    save = fuel_qa.answer("save", s)
    assert finish.status == save.status == "answered"
    assert "按最近圈速估算" in finish.text and expected in finish.text
    assert "按最近圈速估算" in save.text
    if fuel >= 13:
        assert "不用额外省油" in save.text
    else:
        assert ("需要省油" if fuel < 9 else "建议省油") in save.text


def test_two_recent_laps_suffice_without_using_old_pit_or_launch_laps():
    for older in ((1, 40.), (1, None)):
        s = timed_frame(lap=4, lap_completed=3, recent_lap_times=(older, (2, 90.), (3, 95.)))
        assert "多留一圈也够完赛" in fuel_qa.answer("finish", s).text
    s = timed_frame(recent_lap_times=((5, 40.), (6, 90.), (7, 100.), (8, 95.)))
    assert "多留一圈也够完赛" in fuel_qa.answer("finish", s).text


def test_only_clean_lap_consumption_counts_after_caution():
    # 普通续航仍然受黄旗期间低油耗影响。计时赛建议必须用正常圈的油耗。
    s = timed_frame(fuel_level=10., fuel_per_lap=1.,
                    recent_race_pace_laps=((6, None, None), (7, 100., 1.8), (8, 95., 2.2)))
    assert "约 10 圈" in fuel_qa.answer("range", s).text
    assert "油可能不够" in fuel_qa.answer("finish", s).text
    assert "建议省油" in fuel_qa.answer("save", s).text


def test_brief_caution_within_current_lap_suspends_estimate():
    tracker = DerivedTracker()
    for lap, elapsed, last in [(1, 0., None), (2, 90., 90.), (3, 181., 91.), (4, 273., 92.)]:
        s = tracker.update(timed_frame(session_id=(1, 1, 0), session_time=elapsed, lap=lap,
                           lap_completed=lap - 1, lap_last=last, fuel_level=21. - lap * 2.,
                           fuel_per_lap=None, recent_lap_times=()))
    assert fuel_qa.answer("finish", s).status == "answered"
    for flags, t in [(0x4000, 280.), (4, 300.)]:
        s = tracker.update(timed_frame(session_id=(1, 1, 0), session_time=t, lap=4,
                           lap_completed=3, lap_last=92., fuel_level=13., session_flags=flags))
        assert fuel_qa.answer("finish", s).status == "unavailable"


def test_green_after_slow_caution_laps_waits_for_two_clean_laps():
    tracker = DerivedTracker()
    for lap, elapsed, last, flags, fuel in [
        (1, 0., None, 4, 14.), (2, 90., 90., 0x4000, 12.),
        (3, 241., 151., 0x4000, 11.), (4, 391., 150., 4, 10.),
        (5, 481., 90., 4, 8.), (6, 572., 91., 4, 6.),
    ]:
        s = tracker.update(timed_frame(session_id=(1, 1, 0), session_time=elapsed,
                           lap=lap, lap_completed=lap - 1, lap_last=last, session_flags=flags,
                           car_idx=0, car_surfaces=(3,), fuel_level=fuel, fuel_per_lap=None,
                           time_remain_s=841. - elapsed, recent_lap_times=()))
        if lap in (4, 5):
            assert fuel_qa.answer("save", s).status == "unavailable"
    assert "建议省油" in fuel_qa.answer("save", s).text


@pytest.mark.parametrize("fields", [
    {"session_type": "practice"}, {"session_type": None}, {"session_state": None},
    {"session_state": 3}, {"session_state": 5}, {"session_flags_known": False}, {"session_flags": None},
    {"session_flags": 1}, {"session_flags": 2}, {"session_flags": 0x4000},
    {"session_flags": 0x400}, {"session_flags": 0x80000}, {"session_flags": 0x100000},
    {"on_pit_road": True}, {"in_pit_stall": True}, {"laps_remain": 0}, {"laps_remain": 5},
    {"time_remain_s": None}, {"time_remain_s": True}, {"time_remain_s": 0},
    {"time_remain_s": -1}, {"time_remain_s": 1801.}, {"time_remain_s": float("nan")},
    {"session_time_total_s": None}, {"session_time_total_s": float("inf")},
    {"session_time_total_s": 604800.}, {"session_time_total_s": 0},
    {"lap": 8}, {"lap_completed": None}, {"lap_last": None}, {"lap_last": 94.},
    {"recent_lap_times": None}, {"recent_lap_times": ()}, {"recent_lap_times": ((7, 90.), (8, None))},
    {"recent_lap_times": ((6, 88.), (7, None), (8, 95.))},
    {"recent_lap_times": ((6, 88.), (7, 95.))},
    {"recent_lap_times": ((6, 88.), (8, 95.))},
    {"recent_lap_times": ((7, 0.), (8, 95.))},
    {"recent_lap_times": ((7, float("nan")), (8, 95.))},
    {"recent_lap_times": ((7, True), (8, 95.))},
    {"recent_race_pace_laps": None}, {"recent_race_pace_laps": ()},
    {"recent_race_pace_laps": ((7, 90., None), (8, 95., 2.))},
    {"recent_race_pace_laps": ((7, 90., 2.), (8, 95., float("nan")))},
    {"lap": 3, "lap_completed": 2, "recent_lap_times": ((0, 95.), (1, 95.), (2, 95.))},
])
def test_pending_or_unreliable_timed_data_only_gives_range(fields):
    s = timed_frame(**fields)
    assert "6.5 圈" in fuel_qa.answer("range", s).text
    for intent in ("finish", "save"):
        result = fuel_qa.answer(intent, s)
        assert result.status == "unavailable" and "6.5 圈" in result.text
        assert "够完赛" not in result.text and "不用" not in result.text


@pytest.mark.parametrize("fields", [
    {"fuel_per_lap": None}, {"fuel_level": None}, {"connected": False}, {"t": time.time() - 4},
])
def test_timed_estimate_still_requires_current_fuel_data(fields):
    result = fuel_qa.answer("finish", timed_frame(**fields))
    assert result.status == "unavailable" and "估算" not in result.text


def test_timer_does_not_imply_unlimited_laps_or_override_a_lap_count():
    unknown = timed_frame(session_laps_unlimited=False)
    result = fuel_qa.answer("finish", unknown)
    assert result.status == "unavailable" and "剩余圈数" in result.text
    finite = timed_frame(session_laps_unlimited=False, total_laps=20, laps_remain=12)
    assert "按当前油耗预计不够完赛" in fuel_qa.answer("finish", finite).text
    finite.laps_remain = None
    assert fuel_qa.answer("finish", finite).status == "unavailable"
