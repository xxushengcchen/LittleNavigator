"""离线 PTT 回归。只构造波形和 SDK 替身，不打开真实设备。"""
from contextlib import contextmanager
import io
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from src import command_match, listener, qa_confidence
from src.telemetry import Snapshot
from tests.test_engine_car import FakeSdk, make_cfg, sdk_assistant
from tools.audio_io import microphone_mono, resample


def tone(hz, sr=16000):
    return np.sin(2 * np.pi * hz * np.arange(sr) / sr).astype(np.float32)


@pytest.mark.parametrize("sr", [44100, 48000, 96000])
def test_only_in_band_audio_survives_downsampling(sr):
    signal = tone(900, sr) * .1 + tone(13000, sr) * .4
    audio = resample(signal, sr, 16000)
    assert audio.dtype == np.float32 and len(audio) == 16000
    assert np.max(np.abs(audio[50:-50] - tone(900)[50:-50] * .1)) < .003
    for n in (0, 1, 2, 19, 1023):
        assert len(resample(signal[:n], sr, 16000)) == round(n * 16000 / sr)


def test_channel_selection_is_stable_over_the_whole_capture():
    x = tone(440)
    for other in (-x, np.zeros_like(x), x):
        assert np.allclose(microphone_mono(np.column_stack((x, other))), x)
    y = tone(620)
    assert np.allclose(microphone_mono(np.column_stack((x, y))), .5 * (x + y))
    with pytest.raises(ValueError):
        microphone_mono(np.zeros((512, 3)))


def test_ptt_keeps_raw_stereo_until_release_and_never_reuses_callback_memory(monkeypatch):
    mic = listener.PttListener(None, {}, Mock())
    x = tone(700, 48000)
    data = np.column_stack((x, -x))
    expected = resample(x, 48000, 16000)

    @contextmanager
    def stream(**kwargs):
        assert kwargs["channels"] == 2 and kwargs["latency"] == "low"
        for block in np.array_split(data, 10):
            kwargs["callback"](block, len(block), None, None)
            block[:] = 0
        yield

    monkeypatch.setattr(listener, "input_format", lambda _: (48000, 2))
    monkeypatch.setattr(listener, "sd", SimpleNamespace(InputStream=stream, sleep=lambda _: None))
    assert np.allclose(mic._record_while(lambda: True), expected)
    data[0, 1] = np.nan
    with pytest.raises(ValueError, match="无效音频"):
        mic._record_while(lambda: True)


def test_click_does_not_trim_soft_speech_or_change_meter():
    x = np.zeros(32000, dtype=np.float32)
    x[800:960] = .42
    x[8000:24000] = tone(540) * .001
    before = x.copy()
    audio, clipped = listener.prepare_input(x)
    assert not clipped and np.array_equal(x, before)
    assert np.count_nonzero(np.abs(audio) > .01) > 13000
    asr = Mock()
    asr.transcribe.return_value.text = "油量"
    mic = listener.PttListener(asr, {}, Mock(), out=io.StringIO())
    mic._record_while = lambda released: x
    assert mic.test_input(2) == {"text": "油量", "level": 42}
    mic._process(x)
    for call in asr.transcribe.call_args_list:
        assert np.array_equal(call.args[0], audio)
    assert asr.transcribe.call_count == 2


def test_silent_input_cannot_turn_into_an_engineer_request():
    from tools.asr_models import SenseVoiceAsr
    asr = object.__new__(SenseVoiceAsr)
    asr._decode = Mock(side_effect=AssertionError("不应调用识别器"))
    click = np.zeros(16000, np.float32)
    click[160:320] = .5
    for x in (click, np.zeros_like(click), np.full_like(click, .1),
              np.random.default_rng(55).normal(0, .005, 16000).astype(np.float32)):
        assert asr.transcribe(listener.prepare_input(x)[0]).text == ""


@pytest.mark.parametrize("edge", ["start", "end", "neither"])
def test_ptt_cutoff_blocks_commands_without_rewriting_the_transcript(tmp_path, edge):
    sdk = FakeSdk()
    a = sdk_assistant(make_cfg(tmp_path, True, verify=False), sdk)
    a.snapshot = lambda: Snapshot(connected=True, source="irsdk", session_id=(15, 1, 4))
    results = []
    try:
        asr = Mock()
        asr.transcribe.return_value.text = "换右前胎"
        mic = listener.PttListener(asr, a.cfg, lambda q, meta: results.append(
            a.ask(q, source="voice", extra=meta)), out=io.StringIO())
        x = np.pad(tone(510) * .08, (0 if edge == "start" else 4800,
                                    0 if edge == "end" else 4800))
        mic._process(x, capture=a.capture_context())
        rec, = results
        assert rec["q"] == "换右前胎" and "_capture" not in rec
        if edge != "neither":
            assert not rec["ok"] and not sdk.calls and "截断" in rec["reason"]
        else:
            assert rec["ok"] and sdk.calls
    finally:
        a.close()


@pytest.mark.parametrize(("first", "second"), [
    ("不要加油", "要不要加油"), ("换右前胎", "别换右前胎"),
    ("加二十升油", "加十二升油"), ("换右前胎", "换左前胎"),
])
def test_command_disagreement_stops_before_sdk(tmp_path, first, second):
    sdk = FakeSdk()
    a = sdk_assistant(make_cfg(tmp_path, True, verify=False), sdk)
    a.snapshot = lambda: Snapshot(connected=True, source="irsdk", session_id=(15, 1, 4))
    responses = []
    try:
        asr = Mock()
        asr.transcribe.side_effect = [SimpleNamespace(text=t) for t in (first, second)]
        mic = listener.PttListener(asr, a.cfg, lambda q, meta: responses.append(
            a.ask(q, source="voice", extra=meta)), out=io.StringIO())
        mic._process(np.pad(tone(410) * .1, 4000), capture=a.capture_context())
        result, = responses
        assert not sdk.calls and "不一致" in result["reason"]
        assert not result.get("ai_eligible") and result["q"] == first
        assert asr.transcribe.call_count == 2
    finally:
        a.close()


@pytest.mark.parametrize(("authorized", "text"), [(False, "换左前胎"), (True, "胎压多少")])
def test_readings_and_disabled_control_only_decode_once(authorized, text):
    asr = Mock()
    asr.transcribe.return_value.text = text
    mic = listener.PttListener(asr, {}, Mock(), out=io.StringIO())
    mic._process(np.pad(tone(650), 4000), capture={"authorized": authorized})
    assert asr.transcribe.call_count == 1


@pytest.mark.parametrize(("q", "key"), [
    ("邮箱里还有几升", "fuel_level"), ("邮箱里还有几声", "fuel_level"),
    ("候车离我多近", "behind_gap"), ("现在是什么七", "session_flags"),
    ("快收勾上了吗", "car_fast_checked"), ("快收还剩几次", "car_fast_count"),
    ("最近五权的平均圈数", "avg5"), ("晒到温度是多少", "session_track_temp"),
    ("上圈友耗", "pace_burn_last"),
])
def test_homophones_recover_only_complete_read_only_questions(q, key):
    assert not command_match.match(q)
    answer = qa_confidence.propose(q)
    assert answer.accepted and answer.key == key


@pytest.mark.parametrize("q", [
    "前车邮箱里还有几升", "邮箱里还有几封信", "候车室离我多近", "流量还有多少",
    "现在是什么", "别说最近五权的平均圈数", "进战清空服务", "帮我打开快收", "私母",
])
def test_no_homophone_guess_for_commands_or_ambiguous_phrases(q):
    assert (command_match.match(q) or {"kind": "unsupported"})["kind"] == "unsupported"
    assert not qa_confidence.propose(q).accepted
