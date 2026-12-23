"""短越界圈只能用于限时赛油量，永远不能补个人最佳。"""
from dataclasses import replace

import pytest

from src import fuel_qa, race_qa
from src.telemetry import DerivedTracker, FLAG_BITS, Snapshot


def frame(t, lap, *, surface=3, incidents=0, last=100., **fields):
    base = Snapshot(connected=True, source="irsdk", session_id=(112, 1, 0), car_idx=0,
                    lap=lap, lap_completed=lap-1, lap_last=last, session_state=4, session_type="race",
                    is_on_track=True, session_laps_unlimited=True, session_time=t, time_remain_s=450.,
                    session_time_total_s=1800., car_surfaces=[surface], incident_count=incidents,
                    speed_kph=120., fuel_level=35.-.02*t)
    return replace(base, **fields)


def run_laps(*, changes=None, omit=()):
    tracker = DerivedTracker()
    tracker.update(frame(0, 1, last=None))
    result = {}
    for t in range(100, 282):
        if t in omit:
            continue
        lap = 2 if t < 190 else 3 if t < 281 else 4
        inc = int(t >= 122) + int(t >= 211)
        s = frame(t, lap, last={2: 100., 3: 90., 4: 91.}[lap], incidents=inc)
        if t in (120, 210):
            tracker.update(replace(s, session_time=t+.4))
            result[t+.5] = tracker.update(replace(s, session_time=t+.5, car_surfaces=[0]))
            result[t+.7] = tracker.update(replace(s, session_time=t+.7))
            continue
        if changes:
            s = changes(t, s)
        result[t] = tracker.update(s)
    return result


def test_short_excursions_resume_and_are_not_personal_bests():
    history = run_laps()
    assert history[120.5].pace_lap_interrupted
    assert not history[120.7].pace_lap_interrupted
    first, end = history[190], history[281]
    assert first.fuel_only_laps == (2,) and end.fuel_only_laps == (2, 3)
    assert end.local_best_lap is None
    assert race_qa.answer("best", end).status == "unavailable"
    assert "1分31.000秒" in race_qa.answer("last", end).text
    assert "还差一圈" in fuel_qa.answer("save", first).text
    assert "按较高油耗估算" in fuel_qa.answer("finish", end).text
    assert "不用额外省油" in fuel_qa.answer("save", end).text


@pytest.mark.parametrize("t,change", [
    (110, {"session_flags": FLAG_BITS["caution"]}),
    (111, {"on_pit_road": True}), (125, {"in_pit_stall": True}),
    (121, {"speed_kph": 0.}), (132, {"tow_time_s": 3.}),
    (141, {"car_surfaces": [0]}), (141, {"car_surfaces": [2]}),
    (122, {"incident_count": 2}), (124, {"incident_count": 0}),
    (141, {"incident_count": None}), (111, {"car_surfaces": None}),
    (130, {"session_flags_known": False}), (153, {"fuel_level": 40.}),
    (119, {"incident_count": 1}), (122, {"incident_count": 0}),
])
def test_no_recovery_for_other_interruptions(t, change):
    end = run_laps(changes=lambda now,s: replace(s, **change) if now == t else s)[281]
    assert 2 not in end.fuel_only_laps
    assert end.recent_race_pace_laps[-2] == (2, None, None)
    assert fuel_qa.answer("finish", end).status == "unavailable"


def test_loss_of_samples_disqualifies_brief_exception():
    assert run_laps(omit=(127,128))[281].fuel_only_laps == (3,)


@pytest.mark.parametrize("back,valid", [(110.75, True), (110.751, False), (112., False)])
def test_duration_is_measured_between_on_track_observations(back, valid):
    tracker = DerivedTracker()
    tracker.update(frame(0, 1, last=None))
    for t in range(100,111):
        tracker.update(frame(t, 2))
    tracker.update(frame(110.45, 2, surface=0))
    resumed = tracker.update(frame(back, 2))
    assert resumed.pace_lap_interrupted is not valid


def sample(runs, fuel=20., **kw):
    n, last, _ = runs[-1]
    return replace(frame(500, n+1, last=last), recent_race_pace_laps=tuple(runs),
                   fuel_per_lap=1.5, fuel_level=fuel, **kw)


def test_high_consumption_controls_positive_advice_and_low_controls_shortfall():
    # 450 秒按最快圈推算 5 圈，另留 1 圈，第 6.5 圈为充足阈值。
    runs = [(3, 90., 2.), (4, 94., 2.1)]
    cautious = sample(runs, fuel=13.4, fuel_only_laps=(3,))
    clean = replace(cautious, fuel_only_laps=())
    assert "建议省油" in fuel_qa.answer("save", cautious).text
    assert "不用额外省油" in fuel_qa.answer("save", clean).text
    assert "油可能不够" in fuel_qa.answer("finish", replace(cautious, fuel_level=9.8)).text
    assert "油不够完赛" in fuel_qa.answer("finish", replace(cautious, fuel_level=9.)).text
    assert "不用额外省油" in fuel_qa.answer("save", replace(cautious, fuel_level=13.651)).text


@pytest.mark.parametrize("seconds,used", [(94.501, 2.), (92., 2.201), (96., 1.8)])
def test_inconsistent_samples_explain_why_the_estimate_is_missing(seconds, used):
    s = sample([(3, 90., 2.), (4, seconds, used)], fuel_only_laps=(3, 4))
    a = fuel_qa.answer("finish", s)
    assert a.status == "unavailable" and "差异大" in a.text and "还能跑" in a.text


def test_two_clean_laps_restore_normal_estimate_and_no_old_outlier():
    s = sample([(2, 65., 1.), (3, 90., 2.), (4, 94., 2.1)], fuel_only_laps=(2,))
    assert fuel_qa.answer("finish", s).text == "按最近圈速估算，多留一圈也够完赛。"


@pytest.mark.parametrize("amount,expected", [
    (9.99999, "油不够完赛"), (10., "油可能不够"),
    (13.19999, "油可能不够"), (13.2, "余量不足半圈"),
    (14.29999, "余量不足半圈"), (14.3, "也够完赛"),
])
def test_conservative_boundary_uses_unrounded_fuel_and_tolerates_roundoff(amount, expected):
    s = sample([(2, 90., 2.), (3, 90., 2.2)], fuel=amount, fuel_only_laps=(2,))
    assert expected in fuel_qa.answer("finish", s).text


@pytest.mark.parametrize("fields,why", [
    ({"session_state": 3, "fuel_per_lap": None}, "还没发车"),
    ({"in_pit_stall": True, "fuel_per_lap": None}, "出站"),
    ({"session_flags": FLAG_BITS["yellow"]}, "黄旗"),
    ({"time_remain_s": -1.}, "倒计时"),
    ({"pace_lap_interrupted": True}, "本圈节奏中断"),
    ({"session_flags_known": False}, "旗号"),
])
def test_unavailable_gives_a_specific_reason(fields, why):
    s = replace(sample([(3, 90., 2.), (4, 94., 2.1)]), **fields)
    result = fuel_qa.answer("finish", s)
    assert result.status == "unavailable" and why in result.text
