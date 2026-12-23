"""仅替换模型推理，验证 WAV、真实语音问答入口、同帧回放和写盘。"""
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tools import voice_qa_check as voice
from tools.audio_io import read_wav, write_wav


@pytest.fixture
def local(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("离线验证不应连接游戏、联网、改车或播放")

    for name in ("src.telemetry.IrsdkTelemetry", "src.car_control.CarController.apply",
                 "src.engine.Assistant.ask_ai", "socket.socket.connect",
                 "src.player.Player.play_stream", "src.player.Player.play_bytes"):
        monkeypatch.setattr(name, blocked)
    asr = Mock()
    monkeypatch.setattr(voice, "_load_asr", lambda _: asr)
    rendered = []

    def stream(tts, text):
        rendered.append((tts.adapter, tts.config["local_voice"], text))
        yield np.ones(100) * .2, 24000
        yield np.zeros(50), 24000

    monkeypatch.setattr("src.tts_engine.TtsEngine.synth_stream", stream)
    wav = tmp_path / "input.wav"
    write_wav(wav, np.ones(16000, dtype=np.float32) * .1, 16000)
    return wav, asr, rendered


def test_batch_audio_uses_voice_and_separates_intent_from_answer(tmp_path, local):
    wav, asr, rendered = local
    before = wav.read_bytes()
    asr.transcribe.side_effect = [SimpleNamespace(text=s) for s in
                                  ("还剩多少油", "帮我换前胎", "前车比我快多少")]
    out = tmp_path / "test"
    with voice.VoiceCheck(out, voice="naiwa") as run:
        first = run.run(wav, "level")
        operation = run.run(wav, "level")
        swapped = run.run(wav, "me_vs_ahead")
        assert all(r["source"] == "voice" for r in run.assistant.history)
    assert first["match"] and first["status"] == "answered" and "18.4" in first["answer"]
    assert not operation["match"] and operation["status"] == "miss" and "未启用" in operation["answer"]
    assert not swapped["match"] and swapped["actual"] == "ahead_vs_me"
    assert rendered[0] == ("local", "naiwa", first["answer"])
    assert len({first["audio"], operation["audio"], swapped["audio"]}) == 3
    audio, rate = read_wav(first["audio"])
    assert (len(audio), rate) == (150, 24000)
    assert json.loads((out / "results.jsonl").read_text("utf8").splitlines()[0]) == first
    assert wav.read_bytes() == before
    with pytest.raises(RuntimeError):
        run.run(wav, "level")


def test_replay_preserves_original_age_and_never_falls_back_to_simulation(tmp_path, local):
    wav, asr, _ = local
    asr.transcribe.return_value = SimpleNamespace(text="还剩多少油")
    path = tmp_path / "answers.jsonl"
    stamp = datetime.fromtimestamp(1000, timezone.utc).isoformat()
    rows = [dict(n=n, asked_at=stamp, frame=dict(source="irsdk", t=1000-age, fuel_level=7.2))
            for n, age in ((1, .2), (2, 3))]
    path.write_text("".join(json.dumps(row)+"\n" for row in rows), encoding="utf8")
    with voice.VoiceCheck(tmp_path / "results", log=path) as run:
        fresh = run.run(wav, "fuel_level", n=1)
        stale = run.run(wav, "level", n=2)
        with pytest.raises(ValueError, match="题号"):
            run.run(wav, "level", n=3)
        with pytest.raises(ValueError, match="未知意图"):
            run.run(wav, "bogus")
    assert "7.2" in fresh["answer"] and fresh["match"] and fresh["n"] == 1
    assert stale["match"] and stale["status"] == "unavailable" and "7.2" not in stale["answer"]
    assert Path(stale["audio"]).is_file() and asr.transcribe.call_count == 2


def test_memory_input_does_not_save_original_voice(tmp_path, local):
    _, asr, _ = local
    asr.transcribe.return_value = SimpleNamespace(text="每圈油耗多少")
    out = tmp_path / "in-memory"
    x = np.full((24000, 2), 4096, dtype=np.int16)
    with voice.VoiceCheck(out) as run:
        result = run.run_samples(x, 24000, "burn")
        samples, rate = asr.transcribe.call_args.args
        assert samples.shape == (24000,) and np.allclose(samples, .125) and rate == 24000
        assert result["match"] and result["wav"] == "mic"
        assert list(out.rglob("*.wav")) == [Path(result["audio"])]
        for invalid in ([], [np.nan], np.zeros((8, 3))):
            with pytest.raises(ValueError):
                run.run_samples(invalid, 16000, "burn")
        assert asr.transcribe.call_count == 1
