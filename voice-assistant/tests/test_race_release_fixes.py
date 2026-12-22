"""离线回归。游戏、音频硬件和外部服务只使用替身。"""
import copy
import io
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest

from src.ai_pipeline import AiPipeline, RateGate
from src.car_control import CarControlError
from src.command_match import match
from src.engine import Assistant
from src.listener import PttListener
from src.llm_engine import AdaptiveBreaker
from src.proactive_radio import ProactiveRadio, RadioEvent
from src.query_class import QueryKind
from src.race_context import _derived_layer
from src.telemetry import Snapshot
from tests.test_engine_ai import make_cfg as ai_cfg
from tests.test_engine_car import FakeSdk, make_cfg, sdk_assistant


@pytest.fixture
def race(tmp_path):
    assistant = sdk_assistant(make_cfg(tmp_path, True, verify=False), FakeSdk())
    frame = Snapshot(connected=True, source="irsdk", session_id=(123, 1, 7))
    assistant.snapshot = lambda: frame
    try:
        yield assistant, frame, assistant.car.sdk
    finally:
        assistant.close()


@pytest.mark.parametrize("force_sim", [True, False])
def test_sim_never_constructs_or_sends_to_control_sdk(tmp_path, force_sim):
    cfg = make_cfg(tmp_path, True)
    if force_sim:
        cfg["telemetry"]["provider"] = "irsdk"
    module = Mock()
    with patch.dict("sys.modules", {"irsdk": module}):
        a = Assistant(cfg, force_sim=force_sim, no_play=True, out=io.StringIO())
        try:
            for verify in (True, False):
                update = copy.deepcopy(cfg)
                update["car_control"]["verify"] = verify
                a.reload_switchables(update)
                assert a.car.sdk is None
                assert not a.explain("换左前胎")["can_execute"]
                assert not a.ask("加10升油")["ok"]
                # 即使外部绕过构造器塞入已连接 SDK，发送层仍阻止调用。
                sdk = a.car.sdk = FakeSdk()
                with pytest.raises(CarControlError, match="模拟"):
                    a.car._send(2, 10)
                assert sdk.calls == []
                a.car.sdk = None
            module.IRSDK.assert_not_called()
        finally:
            a.close()


def test_blocked_queue_cannot_modify_next_race(race):
    a, frame, sdk = race
    pressed, idle, waiting, release, done = [threading.Event() for _ in range(5)]
    responses = []
    asr = Mock()
    asr.transcribe.side_effect = [SimpleNamespace(text="还有多少油"),
                                  SimpleNamespace(text="清空进站")]

    def on_result(text, meta):
        if text == "还有多少油":
            waiting.set()
            release.wait(5)
        else:
            responses.append(a.ask(text, source="voice", extra=meta))
            done.set()

    def record(_released):
        pressed.clear()
        return np.full(8000, .1, np.float32)

    listener = PttListener(asr, a.cfg, on_result, capture_context=a.capture_context,
                           out=io.StringIO())
    listener._down = pressed.is_set
    listener._analysis_down = lambda: idle.set() or False
    listener._record_while = record
    listener.start()
    try:
        assert idle.wait(2)
        pressed.set()
        assert waiting.wait(2)
        pressed.set()
        deadline = time.monotonic() + 2
        while listener._work_q.empty() and time.monotonic() < deadline:
            time.sleep(.005)
        assert listener._work_q.qsize() == 1
        frame.session_id = (123, 2, 7)
        release.set()
        assert done.wait(2)
        assert not responses[0]["ok"] and "场次" in responses[0]["reason"]
        assert "_capture" not in responses[0]
        assert not sdk.calls
    finally:
        release.set()
        listener.stop()


@pytest.mark.parametrize("cause", ["expired", "authorization", "disabled", "reconnect", "lost"])
def test_revalidate_voice_command_on_dispatch(race, cause):
    a, frame, sdk = race
    cap = a.capture_context()
    if cause == "expired":
        cap["released_at"] = time.monotonic() - 6
    elif cause == "authorization":
        a._pit_epoch += 1
    elif cause == "disabled":
        cap["authorized"] = False
    elif cause == "reconnect":
        frame.connection_epoch += 1
    else:
        frame.connected = False
    result = a.ask("清空进站", source="voice", extra={"_capture": cap})
    assert not result["ok"] and not sdk.calls


def test_revalidate_every_sdk_write(race):
    a, frame, sdk = race
    send = sdk.pit_command

    def change_session(*args):
        send(*args)
        frame.session_id = (123, 2, 7)

    sdk.pit_command = change_session
    result = a.ask("只换左侧轮胎")
    assert not result["ok"] and sdk.calls == [(7, 0)]


def test_same_flags_after_switch_do_not_confirm_old_command(race):
    a, frame, sdk = race
    a.car.verify = True
    frame.pit_sv_flags = 0
    send = sdk.pit_command

    def change_session(*args):
        send(*args)
        frame.session_id = (123, 2, 7)

    sdk.pit_command = change_session
    result = a.ask("清空进站")
    assert not result["ok"] and "场次" in result["reason"]
    assert sdk.calls == [(0, 0)]


def test_preview_checks_actual_capability_and_permission(race):
    a, frame, sdk = race
    assert a.explain("只换左侧轮胎")["can_execute"]
    for phrase in ("加油", "换软胎"):
        preview = a.explain(phrase)
        assert not preview["can_execute"] and preview["precheck"]["state"] == "miss"
        assert not a.ask(phrase)["ok"]
    frame.connected = False
    assert not a.explain("换胎")["can_execute"]
    frame.connected = True
    a.car.enabled = False
    preview = a.explain("只换左侧轮胎")
    assert not preview["can_execute"] and "未启用" in preview["precheck"]["detail"]
    assert not a.ask("只换左侧轮胎")["ok"] and not sdk.calls


def test_local_microphone_test_never_executes_or_starts_listener(tmp_path):
    asr, callback = Mock(), Mock()
    asr.transcribe.return_value.text = "取消换胎"
    listener = PttListener(asr, make_cfg(tmp_path, True), callback, on_press=Mock(), out=io.StringIO())
    last = listener.last
    listener._record_while = Mock(return_value=np.full(8000, .125, np.float32))
    assert listener.test_input(2, level_only=True) == {"text": "", "level": 12}
    asr.transcribe.assert_not_called()
    assert listener.test_input(2)["text"] == "取消换胎"
    assert not listener.running and listener.last is last
    callback.assert_not_called()
    listener.on_press.assert_not_called()
    with listener._capture_lock:
        assert "error" in listener.test_input(2)
    listener.state = "thinking"
    assert "error" in listener.test_input(2)
    assert listener._record_while.call_count == 2


def test_asr_recovery_preserves_error_count_and_permanent_device_error(tmp_path):
    asr, callback = Mock(), Mock()
    asr.transcribe.side_effect = [RuntimeError("临时错误"), SimpleNamespace(text="油量多少"),
                                   SimpleNamespace(text="还剩几圈")]
    listener = PttListener(asr, make_cfg(tmp_path, True), callback, out=io.StringIO())

    def process():
        listener._work_q.put((np.full(8000, .1, np.float32), "ptt"))
        listener._work_q.put(None)
        listener._work_loop(0)

    process()
    assert listener.error == "临时错误"
    process()
    assert not listener.error and listener.stats["errors"] == 1
    assert callback.call_args.args[0] == "油量多少"
    listener.wheel = SimpleNamespace(error="方向盘断开")
    listener.error = listener.wheel.error
    process()
    assert listener.error == "方向盘断开"


def test_circuit_allows_exactly_one_probe_after_cooldown():
    now = Mock(return_value=0.)
    breaker, gate = AdaptiveBreaker(clock=now), RateGate(2)
    for _ in range(3):
        breaker.record(0, True)
    now.return_value = 29.
    assert breaker.should_skip() and not breaker.acquire(gate)
    now.return_value = 30.
    assert not breaker.should_skip() and not breaker.acquire(RateGate(0))
    assert breaker.acquire(gate) and not breaker.acquire(gate)
    breaker.record(0, False)
    assert breaker.state == "closed" and breaker.acquire(gate)
    assert not gate.acquire()


def test_save_unrelated_settings_preserves_quota_and_breaker(tmp_path):
    cfg = ai_cfg(tmp_path, rate_limit_per_min=1)
    a = Assistant(cfg, no_play=True, out=io.StringIO())
    try:
        assert a.ai.rate_gate.acquire()
        for _ in range(3):
            a.ai.breaker.record(0, True)
        for section, key, value in (("car_control", "verify", False), ("ai", "max_tokens", 330)):
            update = copy.deepcopy(a.cfg)
            update[section][key] = value
            a.reload_switchables(update)
            assert not a.ai.rate_gate.acquire() and a.ai.breaker.should_skip()
    finally:
        a.close()


@pytest.mark.parametrize("enabled,streaming,limit,expected", [
    (False, True, 3, 0), (True, False, 3, 0), (True, True, 0, 0), (True, True, 1, 1)])
def test_proactive_requests_require_playback_and_shared_quota(enabled, streaming, limit, expected):
    radio = ProactiveRadio.__new__(ProactiveRadio)
    radio._closed = threading.Event()
    radio._warmup = Mock()
    radio._local_text = Mock(return_value="继续保持")
    frame = Snapshot(connected=True, session_id=(1, 0, 1))
    client = Mock(base_url="https://api.deepseek.com", model="deepseek-chat")
    client.greet_ready.return_value = client.race_radio.return_value = None
    ai = SimpleNamespace(client=client, breaker=AdaptiveBreaker(), rate_gate=RateGate(limit))
    tts = Mock(adapter="local", supports_streaming=streaming)
    tts.local_status.return_value = {"ready": True}
    radio.asst = SimpleNamespace(ai=ai, player=Mock(enabled=enabled), tts=tts, sampler=Mock())
    radio.asst.sampler.read.return_value = frame
    for kind in ("ready", "halfway", "checkered_flag"):
        radio._broadcast(RadioEvent(kind, frame), threading.Event())
    assert client.greet_ready.call_count + client.race_radio.call_count == expected
    if not expected and limit:
        assert ai.rate_gate.acquire()


def test_disconnected_question_does_not_call_model_or_consume_quota(tmp_path):
    pipeline = AiPipeline(ai_cfg(tmp_path, rate_limit_per_min=1), out=io.StringIO())
    pipeline.client = Mock()
    result = pipeline.handle("还有多少油", Snapshot(connected=False), QueryKind.UNKNOWN, [])
    assert not result.ok and "断开" in result.reason
    pipeline.client.ask.assert_not_called()
    assert pipeline.rate_gate.acquire()


@pytest.mark.parametrize("adapter", ["doubao", "openai"])
def test_cloud_tts_status_matches_preview_validation(tmp_path, adapter):
    cfg = ai_cfg(tmp_path, tts={"adapter": adapter})
    a = Assistant(cfg, no_play=True, out=io.StringIO())
    try:
        status = a.tts_status()
        assert not status["ready"] and status["error"]
        check = a.explain("还剩几圈")["tts_check"]
        assert check["state"] == "miss" and check["detail"] == status["error"]
    finally:
        a.close()


def test_trend_uses_only_clean_laps_and_avg3_requires_three_samples():
    laps = [{"lap_time": t, "in_pit": t == 120} for t in (90, 90, 120)]
    derived = _derived_layer(Snapshot(), laps)
    assert derived["clean_lap_count"] == 2 and derived["trend_per_lap"] == 0
    assert "avg3" not in derived
    assert "avg3" not in _derived_layer(Snapshot(), laps[:1])
    assert _derived_layer(Snapshot(), laps + [{"lap_time": 93}])["avg3"] == 91


@pytest.mark.parametrize("code,label", [(None, None), (0, None), (1, "干地"),
                                       (2, "干地"), (3, "微湿"), (4, "湿地")])
def test_track_wetness_label_shared_by_preview_and_dashboard(code, label):
    snap = Snapshot(track_wetness=code)
    assert Assistant.snapshot_fields(snap)["track_wetness_label"] == label
    snap.declared_wet = True
    assert Assistant.snapshot_fields(snap)["track_wetness_label"] == "湿地"


@pytest.mark.parametrize("phrase", [
    "帮我换胎", "只换左侧轮胎", "换四个轮胎", "取消换胎", "帮我加10升油", "加满",
    "取消加油", "勾上快修", "取消快修", "清洁挡风", "关闭挡风清洁", "清空进站服务"])
def test_documented_commands(phrase):
    assert match(phrase)["kind"] != "unsupported"


# 20 句、双音色的本地 SenseVoice 实际输出。只收录合成测试数据，保留否定词。
@pytest.mark.parametrize("original,naidou,naiwa", [
    ("还剩多少时间", "还剩多少时间", "还剩多少时间"),
    ("帮我加10升油", "帮我加实生油", "帮我加十生油"),
    ("前车差距1.8秒，后车差距1.2秒", "前车差距一点八秒后车差距一点二秒", "前车差距一点八秒后车差距一点二秒"),
    ("只换左侧轮胎", "只换左侧轮胎", "只换左侧轮胎"),
    ("不加油", "不加油", "不加油"), ("别加油", "别加油", "别加油"),
    ("不要加油", "不要加油", "不要加油"), ("取消加油", "取消加油", "取消加油"),
    ("不换胎", "不换胎", "不换胎"), ("不要换胎", "不要换胎", "不要换胎"),
    ("取消快修", "取消快休", "取消快休"), ("不要撕膜", "不要私磨", "不要撕磨"),
    ("要不要换胎", "要不要换胎", "要不要换胎"),
    ("我是否需要快修", "我是否需要快休", "我是否需要快休"),
    ("不要快修", "不要快羞", "不要快羞"), ("别撕膜", "别撕磨", "别是摸"),
    ("取消换胎", "取消换胎", "取消换胎"), ("别换胎", "别换胎", "别换胎"),
    ("不加十升油", "不加时生油", "不加时生油"),
    ("不要换左前胎", "不要换左前胎", "不要换左前胎"),
])
def test_sensevoice_synthetic_samples(original, naidou, naiwa):
    for decoded in (naidou, naiwa):
        if decoded in ("帮我加实生油", "别是摸"):
            assert match(decoded)["kind"] == "unsupported" and "重说" in match(decoded)["reason"]
        else:
            assert match(decoded) == match(original)
