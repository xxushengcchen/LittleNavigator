"""扩展读数独立校验。近几圈只比较同一份已结算的连续后缀。"""
from dataclasses import replace

import pytest

from src.qa_extended import ENTRIES
from src.telemetry import Snapshot


READ = {e.key.removeprefix("ext_"): e.read for e in ENTRIES}
TIMES = ((2, 84.), (3, 88.), (4, 82.), (5, 81.), (6, 83.))
BURNS = tuple((*row, used) for row, used in zip(TIMES, (1.35, 2.4, 1.6, 2., 1.5)))


def frame(**changes):
    # 赛道前车实际排得更靠后。故意让三种进度不同，SessionTime 包括赛前阶段。
    s = Snapshot(
        connected=True, session_type="race", session_state=4, session_time=525,
        session_time_total_s=1000, time_remain_s=775, total_laps=20, laps_remain=11,
        lap=7, lap_completed=6, lap_last=83., lap_current=66.7, lap_best=79.,
        recent_lap_times=TIMES, recent_race_pace_laps=BURNS, fuel_per_lap=1.9,
        speed_kph=52.3, pit_speed_limit_kph=60., oil_temp=101., water_temp=104., engine_warnings=0x10,
        car_idx=0, car_lap_dist=[.75, .70, .78], field_size=8, position=4, class_position=3,
        car_positions=[4, 1, 7], car_class_positions=[3, 1, 5], car_classes=[0, 0, 0],
        gap_ahead_idx=2, gap_behind_idx=1, gap_ahead_s=1.2, gap_behind_s=1.8,
        car_completed_laps=[6, 7, 5], car_last_laps=[83., 81.4003, 84.1])
    return replace(s, **changes)


def test_all_values_are_grounded_in_their_own_measurements():
    expected = {
        "time_pct": "22.5%", "laps_pct": "30%", "lap_pct": "75%", "current": "1分6.7秒",
        "prev": "1分21.000秒", "temp_diff": "水温高3度", "pit_speed_delta": "车速低了约7.7公里每小时",
        "engine_alert": "未见发动机警报",
        "fastest_lap3": "第5圈", "slowest_lap3": "第6圈", "vs_avg3": "慢了1秒",
        "std3": "0.816秒", "vs_best3": "慢了2秒",
        "burn_low3": "约1.5升", "burn_high3": "约2升", "burn_spread3": "约0.5升",
        "burn_vs_avg3": "少用了约0.2升",
        "fastest_lap5": "第5圈", "slowest_lap5": "第3圈", "vs_avg5": "快了0.6秒",
        "std5": "2.417秒", "vs_best5": "慢了2秒",
        "burn_low5": "约1.35升", "burn_high5": "约2.4升", "burn_spread5": "约1.05升",
        "burn_vs_avg5": "少用了约0.27升",
        "ahead_rank_diff": "比你靠后3位", "behind_rank_diff": "比你靠前3位",
        "ahead_class_diff": "比你靠后2位", "behind_class_diff": "比你靠前2位",
        "nearer": "前车更近", "faster_neighbor": "后车快2.7秒",
    }
    assert {key: read(frame()) for key, read in READ.items()} == expected
    assert all(read(Snapshot(connected=True)) is None for read in READ.values())


def test_phrases_keep_subjects_and_do_not_match_commands_or_protected_topics():
    from src import command_match, qa_library
    from src.query_class import QueryKind, asks_lap_gap, classify
    from src.segment_rules import is_full_split

    for e in ENTRIES:
        assert len(set(e.templates(True))) >= 16
        assert len(set(e.templates(False))) >= 3
        forms = e.asks.split("|")
        assert len({qa_library.canonical(q) for q in forms}) >= 60
        for q in forms:
            assert qa_library.lookup(q)[0] == e.key, q
            assert command_match.match(q) is None, q
            assert classify(q, None) not in (QueryKind.SAFETY, QueryKind.OPERATION), q
            assert not (asks_lap_gap(q) or is_full_split(q)), q


def test_no_completed_percentage_from_unlimited_or_unstarted_races():
    assert READ["time_pct"](frame(session_state=3)) is None
    assert READ["time_pct"](frame(time_remain_s=1001)) is None
    assert READ["time_pct"](frame(session_time_total_s=None)) is None
    assert READ["laps_pct"](frame(session_laps_unlimited=True)) is None
    assert READ["laps_pct"](frame(session_state=5)) is None
    assert READ["laps_pct"](frame(total_laps=5)) is None
    assert READ["laps_pct"](frame(lap_completed=False)) is None
    assert READ["time_pct"](frame(time_remain_s=999.99)) == "不到0.1%"
    assert READ["time_pct"](frame(time_remain_s=.001)) == "超过99.9%"
    assert READ["time_pct"](frame(time_remain_s=0)) == "100%"
    assert READ["laps_pct"](frame(total_laps=6)) == "100%"
    assert READ["laps_pct"](frame(lap_completed=0)) == "0%"


@pytest.mark.parametrize("changes", [
    dict(lap=None), dict(lap_completed=5), dict(lap=True), dict(in_garage=True),
    dict(in_pit_stall=True), dict(tow_time_s=2.3), dict(on_track_player=False), dict(is_on_track=False),
])
def test_not_on_live_lap(changes):
    s = frame(**changes)
    assert READ["current"](s) is READ["lap_pct"](s) is None


def test_clock_and_distance_are_independent_and_ignore_invalid_values():
    assert READ["current"](frame(lap_current=float("nan"))) is None
    assert READ["current"](frame(lap_current=.002)) == "不到0.1秒"
    assert READ["lap_pct"](frame(lap_current=None, car_lap_dist=[.99999])) == "超过99.9%"
    assert READ["lap_pct"](frame(car_lap_dist=[0.])) == "0%"
    for change in (dict(car_idx=False), dict(car_idx=-1), dict(car_idx=8), dict(car_lap_dist=[]),
                   dict(car_lap_dist=[True]), dict(car_lap_dist=[1.01]), dict(car_lap_dist=[-.1])):
        assert READ["lap_pct"](frame(**change)) is None
        assert READ["current"](frame(**change)) == "1分6.7秒"


def test_limiter_and_repair_bits_are_not_engine_warnings():
    assert READ["engine_alert"](frame(engine_warnings=0x1B0)) == "未见发动机警报"
    assert READ["engine_alert"](frame(engine_warnings=0x1FF)) == "有水温、燃油压力、机油压力、熄火、油温警报"
    for invalid in (True, 1., -1, 512, None):
        assert READ["engine_alert"](frame(engine_warnings=invalid)) is None


def test_compare_speed_and_temperatures_only_when_both_are_valid():
    assert READ["temp_diff"](frame(oil_temp=110.)) == "油温高6度"
    assert READ["temp_diff"](frame(oil_temp=103.99)) == "相差不到0.1度"
    assert READ["temp_diff"](frame(water_temp=101.)) == "两者一样高"
    assert READ["temp_diff"](frame(water_temp=0.)) is None
    assert READ["temp_diff"](frame(oil_temp=251.)) is None
    assert READ["pit_speed_delta"](frame(speed_kph=60.)) == "车速正好等于限速"
    assert READ["pit_speed_delta"](frame(speed_kph=60.001)) == "车速高了不到0.1公里每小时"
    assert READ["pit_speed_delta"](frame(pit_speed_limit_kph=True)) is None
    assert READ["pit_speed_delta"](frame(speed_kph=float("inf"))) is None


@pytest.mark.parametrize("changes", [
    dict(lap=8), dict(lap_completed=5), dict(lap_completed=True), dict(lap_last=None),
    dict(lap_last=83.01), dict(lap_last=float("inf")),
])
def test_crossing_before_settlement_does_not_reuse_stale_values(changes):
    s = frame(**changes)
    assert all(read(s) is None for key, read in READ.items() if key.endswith(("3", "5")) or key == "prev")


def test_timing_ties_and_fuel_only_records():
    tied = frame(recent_lap_times=(*TIMES[:2], (4, 83.0001), (5, 83.), (6, 83.)))
    assert READ["fastest_lap3"](tied) == "第4圈、第5圈和第6圈"
    assert READ["slowest_lap3"](tied) == READ["fastest_lap3"](tied)
    assert READ["vs_best3"](tied) == READ["vs_avg3"](tied) == "用时相同"
    assert READ["std3"](tied) == "0秒"
    assert READ["std3"](replace(tied, recent_lap_times=((4, 83.001), (5, 83.), (6, 83.)))) == "不到0.001秒"
    for s in (frame(fuel_only_laps=(5,)), frame(recent_lap_times=(*TIMES[:3], (5, None), TIMES[-1]))):
        assert READ["fastest_lap3"](s) is READ["vs_best5"](s) is READ["prev"](s) is None
        assert READ["burn_high3"](s) == "约2升"
    assert READ["slowest_lap3"](frame(fuel_only_laps=(3,))) == "第6圈"
    assert READ["slowest_lap5"](frame(fuel_only_laps=(3,))) is None


@pytest.mark.parametrize("broken", [
    (3, 88., False), (3, 88., float("nan")), (3, 88., 20), (3, None, 2.), (3, 88.), (4, 88., 2.),
])
def test_missing_consumption_is_never_replaced_with_overall_average(broken):
    s = frame(recent_race_pace_laps=(BURNS[0], broken, *BURNS[2:]))
    for key in ("burn_low", "burn_high", "burn_spread", "burn_vs_avg"):
        assert READ[key + "5"](s) is None
        assert READ[key + "3"](s) == READ[key + "3"](frame())


def test_first_lap_and_tiny_differences_in_fuel_readings():
    first = frame(lap=4, lap_completed=3, recent_race_pace_laps=((1, 79., 2.), (2, 82., 2.), (3, 83., 2.)))
    assert READ["burn_high3"](first) is None
    tiny = frame(recent_race_pace_laps=((4, 79., 2.), (5, 82., 1.999), (6, 83., 2.001)))
    assert READ["burn_spread3"](tiny) == "不到0.01升"
    assert READ["burn_vs_avg3"](tiny) == "相差不到0.01升"


@pytest.mark.parametrize("changes", [
    dict(car_idx=False), dict(gap_ahead_idx=0), dict(gap_ahead_idx=None), dict(gap_ahead_s=-1),
    dict(gap_ahead_s=61), dict(gap_ahead_s=float("nan")), dict(pace_car_indices=[2]),
    dict(on_pit_road=True), dict(car_surfaces=[3, 3, 0]), dict(car_in_pits=[False, False, True]),
])
def test_neighbors_must_be_confirmed_before_comparison(changes):
    s = frame(**changes)
    for key in ("nearer", "faster_neighbor", "ahead_rank_diff", "ahead_class_diff"):
        assert READ[key](s) is None


def test_same_class_and_valid_positions_are_required():
    assert READ["ahead_class_diff"](frame(car_classes=[0, 0, 2])) is None
    assert READ["ahead_class_diff"](frame(car_classes=[0, 0, False])) is None
    assert READ["ahead_class_diff"](frame(car_class_positions=[3, 1, 3])) is None
    assert READ["ahead_class_diff"](frame(car_class_positions=[3, 1, 8])) is None
    assert READ["ahead_rank_diff"](frame(car_positions=[4, 1, 9])) is None
    assert READ["ahead_rank_diff"](frame(position=0)) is None
    assert READ["behind_rank_diff"](frame(field_size=True)) is None


def test_two_distinct_cars_are_needed_and_ties_remain_ties():
    identical = frame(gap_behind_idx=2)
    assert READ["nearer"](identical) is READ["faster_neighbor"](identical) is None
    assert READ["nearer"](frame(gap_ahead_s=1.801)) == "前后间隔差不多"
    assert READ["faster_neighbor"](frame(car_last_laps=[83., 88., 88.0004])) == "两车用时一样"
    assert READ["faster_neighbor"](frame(car_completed_laps=[6, 7, 0])) is None
    assert READ["faster_neighbor"](frame(car_last_laps=[83., 0., 88.])) is None
