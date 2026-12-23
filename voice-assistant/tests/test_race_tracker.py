"""逐帧验证离线问答读取的圈史和邻车趋势，使用真实 DerivedTracker。"""
import pytest

from src.telemetry import DerivedTracker, Snapshot


def frame(t, lap=1, last=None, **changes):
    values = dict(connected=True, source="irsdk", session_id=(1, 0, 7),
                  session_time=t, lap=lap, lap_completed=lap - 1, lap_last=last,
                  fuel_level=30. - lap, car_idx=0)
    values.update(changes)
    return Snapshot(**values)


def test_crossings_publish_only_five_laps_without_mutating_old_snapshots():
    tracker = DerivedTracker()
    tracker.update(frame(0))
    first = tracker.update(frame(80, 2, 80.1236))
    for lap in range(3, 8):
        current = tracker.update(frame(80 * (lap - 1), lap, 80.))
    assert first.recent_lap_times == ((1, 80.124),)
    assert current.recent_lap_times == tuple((i, 80.) for i in range(2, 7))
    assert len(tracker.lap_records) == 6


def test_lap_history_does_not_require_a_fuel_reading():
    tracker = DerivedTracker()
    for i in range(4):
        sample = tracker.update(frame(i * 80, i + 1, 80. if i else None, fuel_level=None))
    assert sample.recent_lap_times == ((1, 80.), (2, 80.), (3, 80.))
    assert tracker.fuel_per_lap_samples == []


def test_late_official_time_replaces_only_pending_lap_in_new_snapshot():
    tracker = DerivedTracker()
    tracker.update(frame(0))
    tracker.update(frame(80, 2, 80.))
    pending = tracker.update(frame(161, 3, 80.))
    mismatch = tracker.update(frame(161.05, 3, 91.))  # 与实测不符，继续等
    corrected = tracker.update(frame(161.1, 3, 81.032))
    assert pending.recent_lap_times == mismatch.recent_lap_times == ((1, 80.), (2, None))
    assert corrected.recent_lap_times == ((1, 80.), (2, 81.032))


@pytest.mark.parametrize("invalid", [None, -1., 0., float("nan"), float("inf")])
def test_invalid_lap_keeps_a_hole_after_settlement_window(invalid):
    tracker = DerivedTracker()
    tracker.update(frame(0))
    tracker.update(frame(80, 2, invalid))
    tracker.update(frame(83, 2, invalid))
    late = tracker.update(frame(84, 2, 80.))
    assert late.recent_lap_times == ((1, None),)
    assert tracker.update(frame(161, 3, 81.)).recent_lap_times == ((1, None), (2, 81.))


PIT_FLAGS = ({"on_pit_road": True}, {"in_pit_stall": True}, {"car_in_pits": [True, False, False]})


def test_first_crossing_in_pits_keeps_unknown_time_on_return_to_track():
    tracker = DerivedTracker()
    tracker.update(frame(0))
    tracker.update(frame(80, 2, 80., on_pit_road=True))
    back = tracker.update(frame(81, 2, 80.))
    # 原圈记录不保存维修区跨线；问答仍须知道这圈无效，不能直接采用 lap_last。
    assert tracker.lap_records == []
    assert back.recent_lap_times == ((1, None),)


@pytest.mark.parametrize("pit", PIT_FLAGS)
@pytest.mark.parametrize("at_start", [True, False])
def test_pit_lap_stays_unusable_even_after_official_time_arrives(pit, at_start):
    tracker = DerivedTracker()
    if not at_start:
        tracker.update(frame(0))
    tracker.update(frame(0 if at_start else 40, **pit))
    tracker.update(frame(80, 2))
    settled = tracker.update(frame(80.05, 2, 80.))
    assert tracker.lap_records[-1]["lap_time"] == 80.
    assert settled.recent_lap_times == ((1, None),)


@pytest.mark.parametrize("reset", [
    {"session_id": (1, 1, 7)}, {"session_time": 0.}, {"lap": 1},
    {"connected": False}, {"in_garage": True},
])
def test_reset_discards_history_and_pending_time(reset):
    tracker = DerivedTracker()
    tracker.update(frame(0))
    tracker.update(frame(80, 2, 80.))
    assert tracker.update(frame(161, 3, 80.)).recent_lap_times == ((1, 80.), (2, None))
    restart = {"lap": 3, **reset}
    assert tracker.update(frame(161.05, last=81., **restart)).recent_lap_times == ()
    assert tracker.update(frame(161.1, 3, 81.)).recent_lap_times == ()


def traffic(t, **changes):
    # 前车差距每秒缩小 0.2 秒，后车差距每秒增大 0.1 秒。
    values = dict(car_lap_dist=[.5, .55, .45], car_est_times=[40., 44. - .2 * t, 36. - .1 * t])
    values.update(changes)
    return frame(t, **values)


def tracking():
    tracker = DerivedTracker()
    for t in range(3):
        s = tracker.update(traffic(t))
        assert s.gap_ahead_trend is s.gap_behind_trend is None
    s = tracker.update(traffic(3))
    assert s.gap_ahead_trend == pytest.approx(-.2)
    assert s.gap_behind_trend == pytest.approx(.1)
    return tracker


@pytest.mark.parametrize("ahead", [True, False])
def test_replacing_neighbor_resets_only_that_side(ahead):
    tracker = tracking()
    dist = [.5, .55, .45, .52 if ahead else .48]
    times = [40., 43.2, 35.6, 42. if ahead else 38.]
    s = tracker.update(traffic(4, car_lap_dist=dist, car_est_times=times))
    if ahead:
        assert s.gap_ahead_idx == 3 and s.gap_ahead_trend is None
        assert s.gap_behind_trend == pytest.approx(.1)
    else:
        assert s.gap_behind_idx == 3 and s.gap_behind_trend is None
        assert s.gap_ahead_trend == pytest.approx(-.2)


@pytest.mark.parametrize("interruption", [
    *PIT_FLAGS, {"on_track_player": False}, {"is_on_track": False},
    {"car_est_times": None}, {"car_lap_dist": [float("nan"), .55, .45]},
    {"session_id": (2, 0, 7)}, {"connected": False}, {"in_garage": True},
])
def test_player_interruption_resets_both_trends(interruption):
    tracker = tracking()
    stopped = tracker.update(traffic(4, **interruption))
    assert stopped.gap_ahead_trend is stopped.gap_behind_trend is None
    back = tracker.update(traffic(5))
    assert back.gap_ahead_trend is back.gap_behind_trend is None


def test_missing_samples_require_another_three_seconds_of_observations():
    tracker = tracking()
    for t in (6, 7, 8):
        fresh = tracker.update(traffic(t))
        assert fresh.gap_ahead_trend is fresh.gap_behind_trend is None
    recovered = tracker.update(traffic(9))
    assert recovered.gap_ahead_trend == pytest.approx(-.2)
    assert recovered.gap_behind_trend == pytest.approx(.1)


def test_neighbor_in_pits_resets_its_trend_even_if_same_car_returns():
    tracker = tracking()
    out = tracker.update(traffic(4, car_in_pits=[False, True, False]))
    assert out.gap_ahead_idx is out.gap_ahead_trend is None
    back = tracker.update(traffic(5))
    assert back.gap_ahead_idx == 1 and back.gap_ahead_trend is None
    assert back.gap_behind_trend == pytest.approx(.1)
