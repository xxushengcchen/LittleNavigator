import hashlib
import threading

import numpy as np
import pytest

from src.player import Player, RADIO_CUE_PATH
from src.tts_engine import apply_team_radio_fx_chunk


class Output:
    def __init__(self, player):
        self.started = threading.Event()
        self.release = threading.Event()
        self.order = []
        self.player = player

    def OutputStream(self, **_options):
        outer = self

        class Stream:
            def __enter__(self):
                self.start()
                return self

            def __exit__(self, *_args):
                self.close()

            def start(self):
                outer.order.append("cue" if threading.current_thread().name == "radio-cue" else "answer")

            def write(self, _samples):
                if threading.current_thread().name == "radio-cue":
                    outer.started.set()
                    assert outer.release.wait(.7)

            def stop(self):
                if threading.current_thread().name == "radio-cue":
                    outer.order.append("cue_finished")

            def abort(self):
                outer.release.set()

            def close(self):
                pass

        return Stream()

    def stop(self):
        self.release.set()


def test_packaged_cue_is_exact_and_loaded_once():
    assert hashlib.sha256(RADIO_CUE_PATH.read_bytes()).hexdigest() == (
        "10c8146de94e00b9db7e18011cc8c877e7cc2ba8bf898fd634780edcdda6466c")
    samples, rate = Player(enabled=False).radio_cue
    assert rate == 24000
    assert samples.shape == (12000,)
    assert samples.dtype == np.float32


@pytest.mark.parametrize("stop", [False, True])
def test_cue_overlaps_synthesis_but_never_opens_concurrent_answer_stream(stop):
    player = Player()
    backend = Output(player)
    player._sd, player._winsound = backend, None
    player.enabled = True
    samples = np.ones(1300, dtype=np.float32) * .1
    assert player.play_cue_async(samples, 24000)
    assert backend.started.wait(.5)
    synth = threading.Event()

    def chunks():
        synth.set()
        if not stop:
            yield samples, 24000
        else:
            assert backend.release.wait(.5)

    with np.errstate(all="raise"):
        worker = threading.Thread(target=player.play_stream, args=(chunks(),))
        worker.start()
        try:
            assert synth.wait(.5)
            assert backend.order == ["cue"]
            if stop:
                player.stop()
            else:
                backend.release.set()
        finally:
            backend.release.set()
            worker.join(.9)
            assert player.wait_cue()
    assert not worker.is_alive()
    if stop:
        assert "answer" not in backend.order
    else:
        assert backend.order == ["cue", "cue_finished", "answer"]


def test_suppression_removes_only_radio_start_audio():
    rate = 24000
    x = np.sin(np.arange(4000) * .13).astype(np.float32) * .17
    normal = apply_team_radio_fx_chunk(x, rate)
    suppressed = apply_team_radio_fx_chunk(x, rate, skip_start_beep=True)
    intro_frames = int(rate * .028) + int(rate * .025)
    np.testing.assert_array_equal(normal[intro_frames:], suppressed)
    assert len(suppressed) > len(x)
