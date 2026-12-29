from dataclasses import replace
from types import SimpleNamespace
import queue
import threading
import time
from unittest.mock import Mock

import pytest

from src.proactive_radio import ProactiveRadio, RadioEvent, RaceEvents, _finish_tier
from src.telemetry import FLAG_BITS, IrsdkTelemetry, Snapshot


def snap(**values):
    defaults = dict(connected=True, session_id=(14, 0, 7), session_type="race",
                    lap_completed=0, in_garage=False, session_state=4, is_on_track=True,
                    position=7, class_position=7, session_flags=FLAG_BITS["green"])
    return Snapshot(**(defaults | values))


def kinds(events):
    return [event.kind for event in events]


def test_session_metadata_is_cached_and_exactly_matches_session():
    telemetry = IrsdkTelemetry.__new__(IrsdkTelemetry)
    get = Mock(return_value={"Sessions": [{"SessionNum": 0, "SessionType": "Open Qualify",
                                         "SessionTime": "480.0 sec", "SessionLaps": "unlimited"},
                                        {"SessionNum": 1, "SessionType": "Race",
                                         "SessionTime": "unlimited", "SessionLaps": "18"}]})
    assert telemetry._session_metadata(get, (17, 0, 7)) == ("qualify", 480., None)
    assert telemetry._session_metadata(get, (17, 0, 7)) == ("qualify", 480., None)
    assert get.call_count == 1
    assert telemetry._session_metadata(get, (17, 1, 7)) == ("race", None, 18)
    assert telemetry._session_metadata(get, (17, 2, 7)) == ("unknown", None, None)


def test_ready_requires_stability_and_does_not_repeat_on_reconnect():
    detector = RaceEvents()
    practice = snap(session_type="practice")
    for t, frame in ((0, practice), (.7, replace(practice, in_garage=True)),
                     (.8, practice), (1.7, practice)):
        assert not detector.update(frame, t, False)
    assert kinds(detector.update(practice, 1.81, False)) == ["ready"]
    detector.update(Snapshot(), 2, False)
    assert not detector.update(practice, 10, False)
    assert not detector.update(practice, 11.1, False)
    qualify = replace(practice, session_id=(14, 1, 7), session_type="qualify")
    assert not detector.update(qualify, 12, False)
    assert kinds(detector.update(qualify, 13, False)) == ["ready"]


def test_trend_needs_two_laps_and_both_cooldowns():
    detector = RaceEvents()
    base = snap(is_on_track=False, gap_ahead_idx=2, gap_behind_idx=3)

    def lap(n, clock, ahead, behind, busy=False):
        return kinds(detector.update(replace(base, lap_completed=n, gap_ahead_s=ahead,
                                             gap_behind_s=behind), clock, busy))

    lap(0, 0, 1.0, 4.4)
    assert lap(1, 30, 1.4, 4.3) == []
    assert lap(2, 60, 1.75, 3.9) == []
    assert lap(3, 90, 2.1, 3.5) == ["ahead_pulling_away", "behind_closing"]
    assert lap(4, 150, 2.5, 3.1) == []
    assert lap(5, 220, 2.9, 2.7) == []
    assert lap(6, 271, 3.3, 2.3) == []
    assert lap(7, 272, 3.7, 1.9, busy=True) == []
    assert lap(8, 273, 4.1, 1.5) == ["ahead_pulling_away", "behind_closing"]
    assert lap(9, 305, 4.6, .9) == ["behind_closing"]
    assert lap(10, 306, 4.9, 1.1) == []
    assert lap(11, 307, 5.4, .8) == []


@pytest.mark.parametrize("interruption", ["pit", "change", "qualify"])
def test_pit_neighbor_change_and_non_race_break_trend(interruption):
    detector = RaceEvents()
    base = snap(is_on_track=False, gap_ahead_idx=2)
    detector.update(base, 0, False)
    detector.update(replace(base, lap_completed=1, gap_ahead_s=1), 1, False)
    detector.update(replace(base, lap_completed=2, gap_ahead_s=1.4), 2, False)
    middle = replace(base, lap_completed=2, on_pit_road=True)
    next_lap = replace(base, lap_completed=3, gap_ahead_s=1.8)
    if interruption == "pit":
        detector.update(middle, 2.1, False)
    elif interruption == "change":
        next_lap = replace(next_lap, gap_ahead_idx=4)
    else:
        next_lap = replace(next_lap, session_type="qualify")
    assert not detector.update(next_lap, 3, False)


@pytest.mark.parametrize("timer", [False, True])
def test_halfway_and_flag_both_announce_once_even_with_busy_user(timer):
    detector = RaceEvents()
    setting = dict(session_time_total_s=400, time_remain_s=201) if timer else dict(total_laps=4)
    base = snap(is_on_track=False, **setting)
    detector.update(base, 0, True)
    assert not detector.update(replace(base, lap_completed=1), 100, True)
    midway = replace(base, lap_completed=2, time_remain_s=200, class_position=4)
    assert kinds(detector.update(midway, 200, True)) == ["halfway"]
    assert not detector.update(replace(midway, lap_completed=3), 300, True)
    waiting_for_cross = replace(midway, lap_completed=3, session_flags=1)
    assert not detector.update(waiting_for_cross, 394, True)
    finish = detector.update(replace(waiting_for_cross, lap_completed=4), 400, True)
    assert kinds(finish) == ["checkered_flag"]
    assert finish[0].tier == "solid"
    assert finish[0].start_class_position == 7
    assert not detector.update(replace(waiting_for_cross, lap_completed=5), 450, True)


@pytest.mark.parametrize(("rank", "gain", "incidents", "tier"), [
    (1, 0, 20, "win"), (3, 0, 0, "podium"), (5, 1, 0, "solid"),
    (6, 3, 0, "solid"), (4, -3, 0, "encourage"), (5, 0, 13, "encourage"),
])
def test_finish_rank_prefers_class_and_checks_setbacks(rank, gain, incidents, tier):
    assert _finish_tier(snap(position=1, class_position=rank, incident_count=incidents),
                        1, rank + gain) == tier


def test_busy_ahead_skips_and_halfway_deferred_then_immediately_cancelled_by_ptt():
    assistant = SimpleNamespace(
        busy=False, sampler=Mock(), out=None, _ai_request_lock=threading.Lock(),
        player=SimpleNamespace(foreground_streaming=False, stop=Mock()))
    assistant.sampler.read.return_value = Snapshot()
    radio = ProactiveRadio(assistant)
    observed = queue.Queue()

    def broadcast(event, stop):
        observed.put((event.kind, stop))
        stop.wait(1.5)

    radio._broadcast = broadcast
    busy = radio.enter_foreground()
    try:
        with radio._condition:
            frame = snap()
            radio._queue.extend([
                (RadioEvent("ahead_pulling_away", frame), time.monotonic() + 1),
                (RadioEvent("halfway", frame), time.monotonic() + 8),
            ])
            radio._condition.notify_all()
        with pytest.raises(queue.Empty):
            observed.get(timeout=.15)
        busy()
        busy = None
        kind, cancelled = observed.get(timeout=1)
        assert kind == "halfway"
        assert not cancelled.is_set()
        ptt_done = radio.enter_foreground()
        assert cancelled.is_set()
        assistant.player.stop.assert_called_once()
        ptt_done()
    finally:
        if busy is not None:
            busy()
        radio.close()


def test_busy_halfway_expires_during_user_activity():
    assistant = SimpleNamespace(
        busy=False, sampler=Mock(), out=None, _ai_request_lock=threading.Lock(),
        player=SimpleNamespace(foreground_streaming=False, stop=Mock()))
    assistant.sampler.read.return_value = Snapshot()
    radio = ProactiveRadio(assistant)
    radio._broadcast = Mock()
    busy = radio.enter_foreground()
    try:
        with radio._condition:
            radio._queue.append((RadioEvent("halfway", snap()), time.monotonic() - .1))
            radio._condition.notify_all()
        busy()
        busy = None
        time.sleep(.15)
        radio._broadcast.assert_not_called()
    finally:
        if busy is not None:
            busy()
        radio.close()


def test_odd_lap_halfway_waits_until_at_least_half_complete():
    assert not RaceEvents._halfway(snap(total_laps=5, lap_completed=2))
    assert RaceEvents._halfway(snap(total_laps=5, lap_completed=3))


def test_ready_and_halfway_work_offline():
    frame = snap(total_laps=10, laps_remain=5, fuel_level=18.4)
    tts = SimpleNamespace(supports_streaming=True, synth_stream=Mock(return_value=iter(())),
                          warmup=Mock())
    player = SimpleNamespace(enabled=True, foreground_streaming=False, stop=Mock(),
                             play_stream=Mock())
    assistant = SimpleNamespace(busy=False, player=player, tts=tts, ai=None, out=None,
                                sampler=Mock(), _ai_request_lock=threading.Lock())
    assistant.sampler.read.return_value = frame
    radio = ProactiveRadio(assistant)
    try:
        radio._broadcast(RadioEvent("ready", frame), threading.Event())
        assert "小小领航员已就位" in tts.synth_stream.call_args.args[0]
        radio._broadcast(RadioEvent("halfway", frame), threading.Event())
        assert "18.4升" in tts.synth_stream.call_args.args[0]
        assert player.play_stream.call_count == 2
        assert player.play_stream.call_args.kwargs["background"]
    finally:
        radio.close()


@pytest.mark.parametrize("enabled, llm_first, model, expected", [
    (False, False, "deepseek-chat", 0),
    (True, True, "deepseek-chat", 0),
    (True, False, "deepseek-chat", 3),
    (True, False, "other-model", 0),
])
def test_proactive_radio_only_calls_legacy_deepseek_in_local_first_mode(enabled, llm_first, model, expected):
    radio = ProactiveRadio.__new__(ProactiveRadio)
    radio._closed = threading.Event()
    radio._warmup = Mock()
    radio._last_phrase = {}
    frame = snap()
    client = Mock(base_url="https://example.invalid", model=model)
    client.greet_ready.return_value = client.race_radio.return_value = None
    ai = SimpleNamespace(client=client, breaker=SimpleNamespace(state="closed"), rate_gate=Mock())
    tts = Mock(adapter="local", supports_streaming=True)
    tts.local_status.return_value = {"ready": True}
    radio.asst = SimpleNamespace(
        cfg={"ai": {"enabled": enabled, "llm_first": llm_first}},
        ai=ai, player=Mock(enabled=True), tts=tts, sampler=Mock())
    radio.asst.sampler.read.return_value = frame
    for event in (RadioEvent("ready", frame), RadioEvent("halfway", frame),
                  RadioEvent("checkered_flag", frame, tier="solid"),
                  RadioEvent("behind_closing", frame, gap=.9, change=.1)):
        radio._broadcast(event, threading.Event())
    assert ai.rate_gate.acquire.call_count == expected
    assert client.greet_ready.call_count + client.race_radio.call_count == expected
    assert radio.asst.player.play_stream.call_count == 4


def test_ptt_listener_holds_foreground_through_asr_callback():
    from src.listener import PttListener

    pressed = threading.Event()
    captured = threading.Event()
    processed = threading.Event()
    blocked = threading.Event()

    def on_press():
        blocked.set()
        return blocked.clear

    listener = PttListener(None, {}, Mock(), on_press=on_press, is_busy=lambda: False)
    listener._down = pressed.is_set

    def record(released):
        assert blocked.is_set()
        pressed.clear()
        assert released()
        captured.set()
        return [1]

    def process(audio, source):
        assert blocked.is_set()
        assert source == "ptt" and audio == [1]
        processed.set()

    listener._record_while = record
    listener._process = process
    listener.start()
    try:
        time.sleep(.05)
        pressed.set()
        assert captured.wait(.5)
        assert processed.wait(.5)
    finally:
        listener.stop()
    assert not blocked.is_set()
    assert listener.stats["errors"] == 0


def test_config_toggle_stops_only_background_radio():
    frame = snap()
    assistant = SimpleNamespace(
        cfg={"proactive_radio": {"enabled": False}}, busy=False, out=None,
        ai=None, tts=None, sampler=Mock(), _ai_request_lock=threading.Lock(),
        player=SimpleNamespace(foreground_streaming=False, stop=Mock()))
    assistant.sampler.read.return_value = frame
    radio = ProactiveRadio(assistant)
    try:
        radio._broadcast(RadioEvent("ready", frame), threading.Event())
        assistant.sampler.read.assert_not_called()
        assert not radio.foreground_busy()
        release = radio.enter_foreground()
        assert radio.foreground_busy()
        release()
        assert not radio.foreground_busy()

        assistant.cfg = {"proactive_radio": {"enabled": True}}
        started = queue.Queue()

        def broadcast(event, stop):
            started.put(stop)
            stop.wait(1)

        radio._broadcast = broadcast
        with radio._condition:
            radio._queue.append((RadioEvent("halfway", frame), time.monotonic() + 1))
            radio._condition.notify()
        stop = started.get(timeout=.75)
        assistant.cfg = {"proactive_radio": {"enabled": False}}
        assert stop.wait(.75)
        assistant.player.stop.assert_not_called()
    finally:
        radio.close()


def test_proactive_radio_config_defaults_true_and_validates_boolean():
    from src.config import compose

    assert compose({})["proactive_radio"]["enabled"] is True
    assert compose({"proactive_radio": {"enabled": False}})["proactive_radio"]["enabled"] is False
    with pytest.raises(ValueError, match=r"proactive_radio\.enabled"):
        compose({"proactive_radio": {"enabled": "false"}})
