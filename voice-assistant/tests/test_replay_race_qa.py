"""复核工具不依赖私人的实车日志，期望数值由下列样本直接算出。"""
import pytest

from tools.replay_race_qa import replay, restore, snapshots


def row(seconds, lap, last=None, **changes):
    frame = dict(source="irsdk", t=100.0, session_time=seconds, connection_epoch=1,
                 session_type="race", session_state=4, lap=lap, lap_completed=lap - 1,
                 car_idx=2, lap_last=last, recent_lap_times=[[1, None]] if lap == 2 else [],
                 self=dict(car_last_laps=last, car_completed_laps=lap - 1, car_in_pits=False))
    frame.update(changes)
    return {"frame": frame, "asked_at": "1970-01-01T00:01:40.100+00:00", "n": 1,
            "question": "还剩多少油", "expected": "level", "actual": "", "layer": "",
            "status": "miss", "answer": ""}


def test_preserves_logged_fields_without_inventing_other_cars_or_race_duration():
    data = row(0, 1, gap_ahead_idx=4, ahead={"car_last_laps": 91.2},
               gap_ahead_trend=-.1, gap_ahead_s=1.5, fuel_per_lap=2.1)
    s = next(snapshots([data]))[1]
    assert s.car_last_laps == [None, None, None, None, 91.2]
    assert (s.gap_ahead_trend, s.gap_ahead_s, s.fuel_per_lap) == (-.1, 1.5, 2.1)
    assert s.time_remain_s is None and not s.session_laps_unlimited
    assert restore({"source": "irsdk", "car_idx": 2}).car_last_laps is None


@pytest.mark.parametrize("changes", [
    {"connection_epoch": 2}, {"session_time": 0},
    {"self": {"car_last_laps": 81, "car_completed_laps": 1}},
])
def test_first_lap_requires_two_consecutive_confirmations_in_same_connection(changes):
    rows = [row(0, 1), row(80, 2, 80), row(85, 2, 80, **changes)]
    assert all(s.recent_lap_times == ((1, None),) for _, s in list(snapshots(rows))[1:])
    clean = [*rows[:2], row(85, 2, 80), row(90, 2, 80, connection_epoch=2)]
    result = [s.recent_lap_times for _, s in snapshots(clean)]
    assert result == [(), ((1, None),), ((1, 80),), ((1, None),)]
    assert clean[2]["frame"]["recent_lap_times"] == [[1, None]]


@pytest.mark.parametrize("recorded,surface,expected", [(81., 3, 81.), (None, 3, None), (81., 0, None)])
def test_local_fastest_requires_both_a_clean_crossing_and_a_logged_time(recorded, surface, expected):
    # 过线时刻约为 4.5 和 85.5。五秒采样的帧间差 85 秒不能当作本圈用时。
    rows = [row(0, 1), row(5, 2, 90.), row(85, 2, 90.),
            row(90, 3, 81., recent_lap_times=[[1, None], [2, recorded]])]
    for item, distance in zip(rows, (.91, .01, .99, .09)):
        item["frame"]["self"].update(car_lap_dist=distance, car_surfaces=3)
    rows[2]["frame"]["self"]["car_surfaces"] = surface
    final = list(snapshots(rows))[-1][1]
    assert final.local_best_lap == expected
    assert final.session_time == 90 and final.recent_lap_times[-1] == (2, recorded)


def test_replay_uses_question_and_snapshot_not_saved_answer_and_preserves_staleness():
    fresh = row(10, 1, fuel_level=14.5)
    stale = dict(row(15, 1, fuel_level=15, t=90), n=2)
    result = replay([fresh, stale])
    assert result["summary"]["newly_answered"] == [1]
    assert result["summary"]["after"]["intent_hits"] == 2
    assert result["rows"][0]["after"]["answer"] == "还剩 14.5 升油。"
    assert result["rows"][1]["after"]["status"] == "unavailable"
