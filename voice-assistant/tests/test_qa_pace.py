"""第五阶段对手、近期计时和实测油耗的读数边界。"""
from dataclasses import replace

import pytest

from src.qa_pace import ENTRIES
from src.telemetry import Snapshot


READ = {e.key.removeprefix("pace_"): e.read for e in ENTRIES}
TIMES = ((2, 84.999), (3, 86.), (4, 85.), (5, 82.5), (6, 84.))
BURNS = tuple((*row, used) for row, used in zip(TIMES, (1.77, 1.78, 1.9, 2., 2.1)))


def frame(**changes):
    s = Snapshot(
        connected=True, session_type="race", session_state=4,
        lap=7, lap_completed=6, lap_last=84., lap_best=82.5, fuel_per_lap=1.51,
        recent_lap_times=TIMES, recent_race_pace_laps=BURNS,
        # 赛道上的前车可能排名反而在后。不要用名次数组重新选车。
        car_idx=0, field_size=7, gap_ahead_idx=2, gap_behind_idx=1,
        gap_ahead_s=1.4, gap_behind_s=2.1, gap_ahead_trend=-.07, gap_behind_trend=.1,
        car_positions=[4, 1, 7], car_class_positions=[3, 1, 2], car_classes=[0, 0, 2],
        car_completed_laps=[6, 7, 5], car_best_laps=[82.5, 81.4, 83.512],
        car_last_laps=[84., 81.4003, 84.], car_in_pits=[False] * 3, car_surfaces=[3] * 3)
    return replace(s, **changes)


def test_all_readers_use_own_units_subjects_and_window():
    expected = {
        "ahead_rank": "第 7 名", "behind_rank": "第 1 名",
        "ahead_class_rank": "第 2 名", "behind_class_rank": "第 1 名",
        "ahead_completed": "5 圈", "behind_completed": "7 圈",
        "ahead_same_class": "和你不同组", "behind_same_class": "和你同组",
        "ahead_best_delta": "慢了 1.012 秒", "behind_best_delta": "快了 1.1 秒",
        "ahead_last_vs_best": "慢了 0.488 秒", "behind_last_vs_best": "用时相同",
        "ahead_gap_rate": "每秒约缩小 0.07 秒", "behind_gap_rate": "每秒约扩大 0.1 秒",
        "fastest3": "1分22.500秒", "fastest5": "1分22.500秒",
        "slowest3": "1分25.000秒", "slowest5": "1分26.000秒",
        "spread3": "2.5 秒", "spread5": "3.5 秒",
        "median3": "1分24.000秒", "median5": "1分24.999秒",
        "total3": "4分11.500秒", "total5": "7分2.499秒",
        "burn_last": "约 2.1 升", "burn_delta": "多用了约 0.1 升",
        "burn_average3": "约 2 升", "burn_average5": "约 1.91 升",
        "burn_total3": "约 6 升", "burn_total5": "约 9.55 升",
    }
    s = frame()
    assert {key: read(s) for key, read in READ.items()} == expected
    assert all(read(Snapshot(connected=True)) is None for read in READ.values())


@pytest.mark.parametrize("changes", [
    dict(car_idx=False), dict(gap_ahead_idx=None), dict(gap_ahead_idx=0), dict(gap_ahead_idx=True),
    dict(gap_ahead_s=-1), dict(gap_ahead_s=float("nan")), dict(gap_ahead_s=61),
    dict(car_in_pits=[False, False, True]), dict(in_pit_stall=True), dict(on_pit_road=True),
    dict(car_surfaces=[3, 3, 0]), dict(car_surfaces=[3]), dict(pace_car_indices=[2]),
])
def test_unconfirmed_neighbors_are_never_used(changes):
    s = frame(**changes)
    assert all(read(s) is None for key, read in READ.items() if key.startswith("ahead_"))


def test_class_rank_and_class_id_have_distinct_zero_rules():
    s = frame(car_class_positions=[1, 0], car_classes=[0, 0, -1], car_positions=[1, 8, True])
    assert READ["ahead_rank"](s) is READ["behind_rank"](s) is None
    assert READ["behind_same_class"](s) == "和你同组"
    assert READ["ahead_same_class"](s) is None
    assert READ["behind_class_rank"](s) is None


def test_do_not_infer_completed_laps_or_official_bests_from_local_data():
    s = frame(car_completed_laps=[6, 1, 0], lap_best=None, local_best_lap=80.)
    assert READ["ahead_completed"](s) == "0 圈"
    assert READ["ahead_last_vs_best"](s) is None
    assert READ["behind_best_delta"](s) is None
    assert READ["ahead_completed"](replace(s, car_completed_laps=None)) is None
    assert READ["behind_last_vs_best"](s) == "用时相同"


def test_gap_rate_never_predicts_catch_time_and_does_not_infer_from_gap_alone():
    assert READ["ahead_gap_rate"](frame(gap_ahead_trend=None)) is None
    assert READ["behind_gap_rate"](frame(gap_behind_trend=float("inf"))) is None
    assert READ["ahead_gap_rate"](frame(gap_ahead_trend=-.019)) == "每秒变化不到 0.02 秒"
    assert READ["ahead_gap_rate"](frame(gap_ahead_trend=.02)) == "每秒约扩大 0.02 秒"


@pytest.mark.parametrize("changes", [
    dict(lap_completed=5), dict(lap=8), dict(lap_last=None), dict(lap_last=84.1),
    dict(lap_completed=True), dict(lap_last=float("nan")),
])
def test_late_timing_or_wrong_lap_does_not_reuse_old_window(changes):
    s = frame(**changes)
    assert all(read(s) is None for key, read in READ.items()
               if not key.startswith(("ahead_", "behind_")))


@pytest.mark.parametrize("broken", [(3, None), (2, 86.), (3, False), (3,), (3, float("inf"))])
def test_timing_windows_never_skip_gaps_or_pit_laps(broken):
    s = frame(recent_lap_times=(TIMES[0], broken, *TIMES[2:]))
    assert READ["fastest5"](s) is None
    assert READ["fastest3"](s) == "1分22.500秒"


@pytest.mark.parametrize("broken", [
    (5, 82.5, None), (5, 82.5, .05), (5, 82.5, 20), (5, 82.5, True),
    (5, 82.5, float("nan")), (5, None, 2.), (5, 82.5), (4, 82.5, 2.),
])
def test_missing_or_invalid_fuel_cannot_be_replaced_by_generic_burn(broken):
    s = frame(recent_race_pace_laps=(*BURNS[:3], broken, BURNS[-1]))
    assert READ["burn_last"](s) == "约 2.1 升"
    assert READ["burn_average3"](s) is READ["burn_total5"](s) is READ["burn_delta"](s) is None


def test_real_consumption_delta_and_nonqualifying_start_lap():
    s = frame(recent_race_pace_laps=((5, 82.5, 2.33), BURNS[-1]))
    assert READ["burn_delta"](s) == "少用了约 0.23 升"
    assert READ["burn_delta"](replace(s, recent_race_pace_laps=((5, 82.5, 2.101), BURNS[-1]))) == "相差不到 0.01 升"
    first = frame(lap=2, lap_completed=1, recent_race_pace_laps=((1, 84., 2.),))
    assert READ["burn_last"](first) is None
