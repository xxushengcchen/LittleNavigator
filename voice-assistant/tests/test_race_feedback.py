"""数据不足时只播报当前能核对的进度和等候原因。"""
from dataclasses import replace

import pytest

from src import race_qa
from src.telemetry import Snapshot


def frame(**fields):
    return replace(Snapshot(connected=True, session_type="race", session_state=4,
                            car_idx=0, gap_ahead_idx=1, gap_ahead_s=1.23,
                            gap_behind_idx=2, gap_behind_s=.006), **fields)


def waiting(intent, s):
    reply = race_qa.answer(intent, s)
    assert reply.status == "unavailable"
    return reply.text


@pytest.mark.parametrize("state,number,completed,stage", [
    (2, 0, -1, "还没发车"), (3, 0, -1, "编队"),
    (4, 0, -1, "首圈还没跑完"), (4, 1, 0, "首圈还没跑完"),
])
def test_green_before_player_crosses_line_is_not_formation(state, number, completed, stage):
    s = frame(session_state=state, lap=number, lap_completed=completed)
    assert stage in waiting("last", s)
    assert stage in waiting("best", s)
    assert stage in waiting("avg3", s) and "连续 3 圈" in waiting("avg3", s)


@pytest.mark.parametrize("intent,history,deficit", [
    ("vs_prev", ((0, None), (1, 100.402)), 1),
    ("avg3", ((0, None), (1, 100.402)), 2),
    ("avg3", ((1, 100.), (2, 90.)), 1),
    ("lap_trend", ((1, 100.), (2, None), (3, 90.)), 2),
    ("avg5", ((1, 100.), (2, 90.), (3, 92.), (4, 91.)), 1),
    ("avg5", ((4, 100.), (6, 90.), (7, 92.)), 3),
    ("avg5", ((5, 100.), (6, None), (7, 92.)), 4),
])
def test_deficit_only_counts_unbroken_settled_suffix(intent, history, deficit):
    lap, secs = history[-1]
    s = frame(lap_completed=lap, lap_last=secs, recent_lap_times=history)
    assert f"还差 {deficit} 圈" in waiting(intent, s)


@pytest.mark.parametrize("history", [
    (), ((1, 85.), (2, None)), ((1, 85.), (2, 80.)), ((1, 90.),),
])
def test_missing_or_unsettled_laps_do_not_invent_a_progress_count(history):
    s = frame(lap_completed=2, lap_last=90., recent_lap_times=history)
    text = waiting("avg3", s)
    assert "还差" not in text and "首圈" not in text and "越界" not in text


def test_pit_information_only_when_known_and_does_not_hide_valid_history():
    s = frame(lap_completed=2, lap_last=90., in_pit_stall=True)
    assert "进站圈不计" in waiting("avg3", s)
    assert "维修区" in waiting("ahead_gap", s)
    assert race_qa.answer("last", s).text == "你上一圈跑了1分30.000秒。"


def test_missing_best_and_missing_last_are_distinct():
    s = frame(lap_completed=2, lap_last=90.)
    assert waiting("vs_best", s) == "还没有个人最佳，需要一圈有效成绩。"
    assert "上圈成绩" in waiting("vs_best", replace(s, lap_best=89., lap_last=None))
    assert "上圈成绩" in waiting("me_vs_ahead", replace(s, lap_last=None,
                                                       car_last_laps=[0, 91.]))


def test_neighbor_waits_for_known_car_and_its_completion_before_comparison():
    s = frame(lap_completed=4, lap_last=90., car_completed_laps=[4, 0, 2])
    assert "前车还没完成首圈" in waiting("ahead_vs_me", s)
    assert "后车的最佳圈成绩" in waiting("behind_best", s)
    assert "还没发车" in waiting("ahead_last", frame(session_state=3))
    assert "首圈" not in waiting("ahead_last", frame(car_completed_laps=[2, None]))
    assert "无法确认" in waiting("ahead_last", replace(s, gap_ahead_idx=None))


def test_trend_can_report_only_a_verified_gap_without_direction():
    s = frame(gap_ahead_trend=None, gap_behind_trend=float("nan"))
    front = waiting("ahead_trend", s)
    back = waiting("behind_trend", s)
    assert "前车估计相差 1.23 秒" in front and "等几秒再判断趋势" in front
    assert "后车估计相差 不到 0.01 秒" in back
    assert "追近" not in front + back and "拉开" not in front + back
    for bad in (replace(s, gap_ahead_idx=0), replace(s, car_in_pits=[False, True]),
                replace(s, t=0), replace(s, connected=False)):
        assert "1.23" not in waiting("ahead_trend", bad)
