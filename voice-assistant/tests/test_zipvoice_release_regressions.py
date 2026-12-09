import threading
from types import SimpleNamespace

import numpy as np
import pytest

from src.ai_pipeline import AiPipeline, AiResult
from src.player import Player
from src.tts_engine import _split_local_tts_chunks, normalize_local_tts_text


@pytest.fixture
def playback():
    written = []
    p = Player()
    p.enabled = True
    p._winsound = None

    class Stream:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def write(self, data):
            written.append(len(data))

        def abort(self):
            pass

    p._sd = SimpleNamespace(OutputStream=Stream, stop=lambda: None)
    return p, written


def test_stop_during_first_chunk_does_not_play(playback):
    p, written = playback

    def generate():
        p.stop()
        yield np.ones(32), 24000

    assert p.play_stream(generate()) == 0
    assert not written
    assert not p.streaming


def test_producer_failure_reaches_caller(playback):
    p, written = playback

    def generate():
        yield np.ones(32), 24000
        raise ValueError("second chunk failed")

    with pytest.raises(ValueError, match="second chunk failed"):
        p.play_stream(generate())
    assert written == [32]
    assert not p.streaming


def test_queue_full_cancellation_closes_generator(playback):
    p, written = playback
    filled = threading.Event()
    closed = threading.Event()

    def generate():
        try:
            for i in range(50):
                if i == 9:
                    filled.set()
                yield np.ones(32), 24000
        finally:
            closed.set()

    def on_start():
        assert filled.wait(timeout=1)
        p.stop()

    p.play_stream(generate(), on_start=on_start)
    assert closed.is_set()
    assert not written
    assert not p.streaming


def test_pipeline_does_not_play_cancelled_expiry_notice(playback):
    p, written = playback
    cancelled = threading.Event()
    live = []

    def synth(text, **kwargs):
        if "变化" in text:
            cancelled.set()
        yield np.ones(32), 24000

    tts = SimpleNamespace(supports_streaming=True, synth_stream=synth)
    pipeline = AiPipeline({}, tts=tts, player=p, on_live=live.append)
    result = AiResult(ok=True, text="油量足够")
    pipeline._maybe_speak(result.text, result, before_play=lambda: "过期",
                          cancelled=cancelled.is_set)
    assert result.checks["cancelled"] == "yes"
    assert result.checks["freshness"] == "expired"
    assert not written
    assert live == ["数据已经变化，请重新提问。"]


def test_number_units_and_long_words():
    assert normalize_local_tts_text("剩120s，上一圈83.512s") == "剩一百二十秒，上一圈八十三点五一二秒"
    assert len(_split_local_tts_chunks("A" * 120)) == 3
    assert _split_local_tts_chunks("！！！") == []
