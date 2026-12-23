"""从发车到完整计时圈的离线回归，不依赖 SDK 或游戏进程。"""
from dataclasses import replace

import pytest

from src import race_qa
from src.telemetry import DerivedTracker, FLAG_BITS, IrsdkTelemetry, Snapshot


def frame(t, lap, last=None, **changes):
    # 本车不是数组首项，不能拿别人的圈数或成绩来交叉验证。
    values = dict(connected=True, source="irsdk", session_id=(123, 2, 1),
                  session_type="race", session_state=4, session_time=t,
                  lap=lap, lap_completed=lap - 1, lap_last=last,
                  car_idx=1, car_last_laps=[100.402, last], car_completed_laps=[1, lap - 1],
                  car_surfaces=[3, 3], incident_count=0, is_on_track=True,
                  on_track_player=True, on_pit_road=False)
    values.update(changes)
    return Snapshot(**values)


def rolling_start(**changes):
    tracker = DerivedTracker()
    tracker.update(frame(248.7, 0, session_state=3, session_flags=FLAG_BITS["green_held"]))
    green = frame(253.7, 0, session_flags=FLAG_BITS["green"])
    tracker.update(replace(green, **changes))
    tracker.update(frame(263.7, 1, session_flags=FLAG_BITS["green"]))
    return tracker


def test_start_time_uses_official_value_and_restores_consecutive_answers():
    # 绿旗至过线约 100 秒，本车两次过线仅 90 秒，游戏给出 100.402 秒。
    tracker = rolling_start()
    first = tracker.update(frame(353.7, 2, 100.4020004272461, car_surfaces=[3, 0]))
    assert first.recent_lap_times[-1] == (1, 100.402)
    assert "1分40.402秒" in race_qa.answer("last", first).text
    assert first.local_best_lap is None
    second = tracker.update(frame(449.8, 3, 96.0994))
    assert "快 4.303 秒" in race_qa.answer("vs_prev", second).text
    tracker.update(frame(455., 3, 96.0994, car_surfaces=[3, 0]))
    third = tracker.update(frame(542., 4, 92.2459))
    assert "1分36.249秒" in race_qa.answer("avg3", third).text
    assert "连续变快" in race_qa.answer("lap_trend", third).text
    assert race_qa.answer("best", third).status == "unavailable"


@pytest.mark.parametrize("change", [
    {"session_flags": 0}, {"session_flags_known": False}, {"session_state": 3},
    {"session_flags": FLAG_BITS["green"] | FLAG_BITS["green_held"]},
    {"session_type": "practice"}, {"on_pit_road": True}, {"is_on_track": False},
    {"session_id": (123, 1, 1)}, {"session_time": 248.8},
])
def test_start_needs_same_race_green_with_plausible_elapsed_time(change):
    s = rolling_start(**change).update(frame(353.7, 2, 100.402))
    assert s.recent_lap_times[-1] == (1, None)


@pytest.mark.parametrize("change", [
    {"car_last_laps": [100.402]}, {"car_last_laps": [100.402, 99.]},
    {"car_completed_laps": [1, 0]}, {"car_completed_laps": None},
    {"lap_completed": 0}, {"lap_completed": True}, {"car_idx": -1},
    {"session_type": "practice"}, {"session_state": 3}, {"in_pit_stall": True},
])
def test_green_time_is_not_enough_without_both_confirmations(change):
    s = rolling_start().update(frame(353.7, 2, 100.402, **change))
    assert s.recent_lap_times[-1] == (1, None)
    assert race_qa.answer("last", s).status == "unavailable"


@pytest.mark.parametrize("change", [
    {"car_in_pits": [False, True]}, {"in_pit_stall": True}, {"on_pit_road": True},
    {"lap_last": 100.402},
])
def test_pit_or_stale_official_blocks_start_recovery(change):
    tracker = rolling_start()
    tracker.update(frame(300., 1, **change))
    tracker.update(frame(353.7, 2))
    s = tracker.update(frame(353.8, 2, 100.402))
    assert s.recent_lap_times[-1] == (1, None)


def test_pit_between_green_and_first_line_crossing_cancels_start_timing():
    tracker = DerivedTracker()
    tracker.update(frame(253.7, 0, session_flags=FLAG_BITS["green"]))
    tracker.update(frame(254.0, 0, on_pit_road=True))
    tracker.update(frame(254.5, 0, session_flags=FLAG_BITS["green"]))
    tracker.update(frame(263.7, 1))
    assert tracker.update(frame(353.7, 2, 100.402)).recent_lap_times[-1] == (1, None)


def test_late_start_confirmation_uses_crossing_time_and_expires():
    tracker = rolling_start()
    waiting = tracker.update(frame(353.7, 2, 100.402, car_completed_laps=[1, 0]))
    arrived = tracker.update(frame(355., 2, 100.402))
    assert waiting.recent_lap_times[-1] == (1, None)
    assert arrived.recent_lap_times[-1] == (1, 100.402)
    tracker = rolling_start()
    tracker.update(frame(353.7, 2))
    assert tracker.update(frame(357., 2, 100.402)).recent_lap_times[-1] == (1, None)


def test_normal_lap_still_checks_its_own_crossings_and_waits_for_fresh_time():
    tracker = rolling_start()
    tracker.update(frame(353.7, 2, 100.402))
    wrong = tracker.update(frame(453.7, 3, 200.))
    assert wrong.recent_lap_times[-1] == (2, None)
    stale = tracker.update(frame(453.8, 3, 100.402))
    assert stale.local_best_lap is None and stale.recent_lap_times[-1] == (2, None)
    fresh = tracker.update(frame(453.9, 3, 99.124))
    assert fresh.local_best_lap == 99.124
    assert fresh.recent_lap_times[-1] == (2, 99.124)
    assert fresh.recent_race_pace_laps[-1] == (2, 99.124, None)


def test_late_completed_counter_can_confirm_the_same_crossing_without_rewriting_a_snapshot():
    tracker = DerivedTracker()
    tracker.update(frame(0, 1))
    tracker.update(frame(90, 2, 90., fuel_level=20.))
    early = tracker.update(frame(172, 3, 82., fuel_level=17.875, lap_completed=1))
    settled = tracker.update(frame(172.1, 3, 82., fuel_level=17.85))
    assert early.local_best_lap is None and early.recent_race_pace_laps[-1] == (2, None, None)
    assert settled.local_best_lap == 82.
    assert settled.recent_race_pace_laps == ((1, None, None), (2, 82., 2.125))


@pytest.mark.parametrize("last", [None, 90.])
def test_expired_or_provisional_official_cannot_set_pace_even_if_it_matches(last):
    tracker = DerivedTracker()
    tracker.update(frame(0, 1))
    tracker.update(frame(90, 2, 90.))
    early = tracker.update(frame(180, 3, last))
    late = tracker.update(frame(200, 3, 90.1))
    for s in (early, late):
        assert s.local_best_lap is None
        assert s.recent_race_pace_laps[-1] == (2, None, None)


@pytest.mark.parametrize("flag", ["yellow", "yellow_waving", "caution", "caution_waving", "red"])
def test_flag_lifted_at_crossing_does_not_make_a_slow_lap_usable_for_pace(flag):
    tracker = DerivedTracker()
    tracker.update(frame(0, 1, fuel_level=25.))
    tracker.update(frame(90, 2, 90., fuel_level=23.))
    tracker.update(frame(100, 2, 90., fuel_level=22.8, session_flags=FLAG_BITS[flag]))
    cleared = tracker.update(frame(240, 3, 150., fuel_level=22., session_flags=FLAG_BITS["green"]))
    assert cleared.local_best_lap is None
    assert cleared.recent_race_pace_laps[-1] == (2, None, None)
    assert cleared.recent_lap_times[-1] == (2, 150.)
    assert race_qa.answer("last", cleared).status == "answered"
    tracker.update(frame(330, 4, 90., fuel_level=20.))
    current = tracker.update(frame(421, 5, 91., fuel_level=17.5))
    assert current.recent_race_pace_laps[-3:] == ((2, None, None), (3, 90., 2.), (4, 91., 2.5))
    assert current.local_best_lap == 90.


def test_local_best_survives_history_limit_and_official_takes_priority():
    tracker = DerivedTracker(keep_laps=1)
    tracker.update(frame(0, 1))
    assert tracker.update(frame(80, 2, 80.)).local_best_lap is None
    first = tracker.update(frame(170, 3, 90.))
    faster = tracker.update(frame(259, 4, 89.))
    current = tracker.update(frame(352, 5, 93.))
    assert first.local_best_lap == 90. and faster.local_best_lap == current.local_best_lap == 89.
    assert current.lap_best is None and current.recent_lap_times == ((4, 93.),)
    best = race_qa.answer("best", current).text
    assert "本地记录" in best and "1分29.000秒" in best and "个人最佳" not in best
    diff = race_qa.answer("vs_best", replace(current, lap_best=-1.)).text
    assert "本地记录" in diff and "慢 4 秒" in diff
    official = replace(current, lap_best=91.)
    assert race_qa.answer("best", official).text == "你的个人最佳是1分31.000秒。"
    assert race_qa.answer("vs_best", official).text == "上一圈比个人最佳慢 2 秒。"


@pytest.mark.parametrize("change", [
    {"on_pit_road": True}, {"car_in_pits": [False, True]}, {"in_pit_stall": True},
    {"session_flags": FLAG_BITS["furled"]}, {"session_flags": FLAG_BITS["dq_scoring_invalid"]},
    {"session_state": 3}, {"incident_count": 1}, {"tow_time_s": 3.},
    {"is_on_track": False}, {"car_surfaces": [3, 0]}, {"on_track_player": False},
])
def test_unclean_lap_never_sets_a_local_best(change):
    tracker = DerivedTracker()
    tracker.update(frame(0, 1))
    tracker.update(frame(80, 2, 80.))
    tracker.update(frame(125, 2, 80., **change))
    s = tracker.update(frame(170, 3, 90.))
    assert s.local_best_lap is None
    assert s.recent_race_pace_laps[-1] == (2, None, None)


def test_partial_or_skipped_lap_is_not_local_best_even_when_time_matches():
    tracker = DerivedTracker()
    tracker.update(frame(0, 3))
    assert tracker.update(frame(80, 4, 80.)).local_best_lap is None
    tracker.update(frame(90, 6, 74.))
    assert tracker.update(frame(160, 7, 70.)).local_best_lap is None


@pytest.mark.parametrize("change", [
    {"connected": False}, {"in_garage": True}, {"session_id": (456, 2, 1)},
    {"session_time": 5}, {"lap": 1},
])
def test_reset_forgets_local_best(change):
    tracker = DerivedTracker()
    tracker.update(frame(0, 1))
    tracker.update(frame(80, 2, 80.))
    best = tracker.update(frame(170, 3, 90.))
    assert best.local_best_lap == 90.
    reset = tracker.update(replace(best, **change))
    assert reset.local_best_lap is None and reset.recent_race_pace_laps == ()
    assert tracker.update(frame(175, 3, 90.)).local_best_lap is None


@pytest.mark.parametrize("number,raw,expected", [
    (2, "unlimited", True), (2, " UNLIMITED ", True), (2, None, False),
    (2, "10", False), (2, "invalid", False), (3, "unlimited", False),
    (None, "unlimited", False),
])
def test_sdk_requires_explicit_unlimited_on_current_session(number, raw, expected):
    sdk = IrsdkTelemetry.__new__(IrsdkTelemetry)
    sdk._sector_key, sdk._sector_starts = None, ()
    rows = [{"SessionNum": 1, "SessionLaps": "unlimited"},
            {"SessionNum": number, "SessionLaps": raw, "SessionType": "Race"}]
    ir = {"SessionNum": 2, "SessionTimeRemain": 119.5, "SessionInfo": {"Sessions": rows}}
    s = sdk._read_frozen(ir)
    assert s.session_laps_unlimited is expected
    assert s.time_remain_s == 119.5
    assert s.total_laps == (10 if raw == "10" else None)
