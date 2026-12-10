"""播一个 wav：可指定输出设备、可调音量。

默认后端 sounddevice（能选设备、能控音量）；环境缺 PortAudio 时退回
Windows 自带的 winsound（只能播到系统默认设备，零依赖兜底）。
"""
from __future__ import annotations

import io
import pathlib
import queue
import sys
import threading
import time
import wave

import numpy as np


def _read_wav(path: pathlib.Path) -> tuple[np.ndarray, int]:
    """读 16-bit PCM wav → (float32 [-1,1], 采样率)。"""
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        width = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
    else:
        raise ValueError(f"只支持 8/16-bit PCM：{path}")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1).astype(np.float32)
    return data, sr


def _read_wav_bytes(blob: bytes) -> tuple[np.ndarray, int]:
    """从内存里的 WAV 字节读出 (float32, 采样率)。

    TTS 返回的就是内存字节，没必要先落盘再读回来。
    """
    with wave.open(io.BytesIO(blob), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        width = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
    else:
        raise ValueError("只支持 8/16-bit PCM")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1).astype(np.float32)
    return data, sr


RADIO_CUE_PATH = pathlib.Path(__file__).resolve().parents[1] / "assets/audio/radio_cue.wav"


class Player:
    supports_streaming = True

    def __init__(self, enabled: bool = True, device=None, volume: float = 1.0,
                 out=sys.stdout):
        self.enabled = enabled
        self.device = device
        self.volume = float(volume)
        self.out = out
        self._backend = "none"
        self._sd = None
        self._winsound = None
        self._stream_lock = threading.Condition()
        self._stream_background = False
        self._stream_stop: threading.Event | None = None
        self._active_stream = None
        self._cue_thread: threading.Thread | None = None
        self._cue_stop: threading.Event | None = None
        self._cue_stream = None
        try:
            self.radio_cue = _read_wav(RADIO_CUE_PATH)
        except (OSError, EOFError, ValueError, wave.Error):
            self.radio_cue = None
        # 即使启动时禁播也初始化后端，以便界面开关可以热生效。
        try:
            import sounddevice as sd
            self._sd = sd
            self._backend = "sounddevice"
        except Exception:
            pass
        try:
            import winsound
            self._winsound = winsound
            if self._sd is None:
                self._backend = "winsound"
        except ImportError:
            if self._sd is None:
                self.enabled = False

    def play_cue_async(self, samples: np.ndarray, sr: int) -> bool:
        """启动过渡提示音。由回答播放器等它落音，合成与网络无需等待。"""
        with self._stream_lock:
            if (not self.enabled or not (self._sd or self._winsound)
                    or self._stream_stop is not None or self._cue_thread is not None):
                return False
            stop_ev = threading.Event()
            self._cue_stop = stop_ev
            self._cue_thread = threading.Thread(
                target=self._play_cue, args=(samples, sr, stop_ev),
                name="radio-cue", daemon=True)
            self._cue_thread.start()
            return True

    def _play_cue(self, samples, sr, stop_ev) -> None:
        stream = None
        try:
            data = np.clip(samples * self.volume, -1.0, 1.0)
            if stop_ev.is_set():
                return
            if self._sd is not None:
                try:
                    stream = self._sd.OutputStream(
                        samplerate=sr, channels=1, dtype="float32", device=self.device)
                    with self._stream_lock:
                        if stop_ev.is_set():
                            return
                        self._cue_stream = stream
                        stream.start()
                    for pos in range(0, len(data), 1024):
                        if stop_ev.is_set():
                            return
                        stream.write(data[pos:pos + 1024].reshape(-1, 1))
                    if not stop_ev.is_set():
                        stream.stop()
                    return
                except Exception:
                    if self._winsound is None or stop_ev.is_set():
                        return
                finally:
                    with self._stream_lock:
                        self._cue_stream = None
                    if stream is not None:
                        stream.close()
            if self._winsound is not None and not stop_ev.is_set():
                self._play_winsound_chunk(data, sr, stop_ev.is_set, stop_ev)
        except Exception:
            # 提示音出错时问答仍继续。
            pass
        finally:
            with self._stream_lock:
                self._cue_thread = None
                self._cue_stop = None

    def wait_cue(self, timeout: float = 0.8, *, cancelled=None) -> bool:
        """等自然落音。超时只中止提示音，避免两个流同时占用输出。"""
        deadline = time.monotonic() + timeout
        while True:
            with self._stream_lock:
                thread, event, stream = self._cue_thread, self._cue_stop, self._cue_stream
            if thread is None:
                return True
            if (cancelled is not None and cancelled()) or time.monotonic() >= deadline:
                event.set()
                self._abort(stream)
                thread.join(timeout=0.05)
                return not thread.is_alive()
            thread.join(timeout=min(0.02, max(0., deadline - time.monotonic())))

    def _abort(self, stream) -> None:
        if stream is not None:
            try:
                stream.abort()
            except Exception as exc:
                print(f"停止流式播放失败：{exc}", file=self.out)

    @property
    def backend(self) -> str:
        if not self.enabled:
            return "dry-run"
        if self._backend == "sounddevice":
            extra = "" if self.device is None else f" dev={self.device}"
            return f"sounddevice{extra}"
        if self._backend == "winsound":
            return "winsound"
        return "none"

    # ------------------------------------------------------------------
    def play(self, path: str | pathlib.Path) -> float:
        """播一个 wav，返回墙钟耗时（秒）。同步播完才返回。"""
        p = pathlib.Path(path)
        t0 = time.perf_counter()
        if not self.enabled:
            return 0.0
        if not p.exists():
            raise FileNotFoundError(f"音频不存在：{p}")

        if self._sd is not None:
            x, sr = _read_wav(p)
            if self.volume != 1.0:
                x = x * self.volume
            self._sd.play(x, sr, device=self.device, blocking=True)
        elif self._winsound is not None:
            self._winsound.PlaySound(str(p), self._winsound.SND_FILENAME)
        return time.perf_counter() - t0

    def play_bytes(self, blob: bytes) -> float:
        """播内存里的 WAV 字节，返回墙钟耗时（秒）。

        TTS 合成结果是字节，直接播；不要为了复用 play() 先落盘——
        落盘会带来清理负担，也会在只读目录（Program Files 安装）下失败。
        """
        t0 = time.perf_counter()
        if not self.enabled or not blob:
            return 0.0
        if not self.wait_cue():
            return 0.0
        if self._sd is not None:
            x, sr = _read_wav_bytes(blob)
            if self.volume != 1.0:
                x = x * self.volume
            self._sd.play(x, sr, device=self.device, blocking=True)
        elif self._winsound is not None:
            # winsound 只认文件；临时文件是这个后端的唯一出路
            import tempfile
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
                fh.write(blob)
                tmp = fh.name
            try:
                self._winsound.PlaySound(tmp, self._winsound.SND_FILENAME)
            finally:
                try:
                    pathlib.Path(tmp).unlink()
                except OSError:
                    pass
        return time.perf_counter() - t0

    def play_many(self, paths, gap_ms=60, on_start=None):
        """整句一次提交，避免片段之间反复打开音频设备。"""
        if not self.enabled:
            return 0.0
        if self._sd is None:
            # 审计 R12：winsound 只能整段播文件，以前直接 sum(play(...))，
            # 既不执行 gap_ms 也不回调 on_start，导致拼接节奏与主后端不同、
            # 成功播放的 first_audio_ms 仍然是 None。这里按同样的语义补上。
            total = 0.0
            first = True
            for path in paths:
                if not first and gap_ms:
                    time.sleep(gap_ms / 1000.0)
                if first and on_start:
                    on_start()
                first = False
                total += self.play(path)
            return total
        parts = []
        rate = None
        for path in paths:
            data, sr = _read_wav(pathlib.Path(path))
            if rate is None:
                rate = sr
            if sr != rate:
                count = round(len(data) * rate / sr)
                data = np.interp(np.arange(count) * sr / rate, np.arange(len(data)), data).astype(np.float32)
            if parts and gap_ms:
                parts.append(np.zeros(round(rate * gap_ms / 1000), dtype=np.float32))
            parts.append(data)
        data = np.clip(np.concatenate(parts) * self.volume, -1, 1)
        started = time.perf_counter()
        if on_start:
            on_start()
        self._sd.play(data, rate, device=self.device, blocking=True)
        return time.perf_counter() - started

    @property
    def streaming(self) -> bool:
        with self._stream_lock:
            return self._stream_stop is not None

    @property
    def foreground_streaming(self) -> bool:
        with self._stream_lock:
            return self._stream_stop is not None and not self._stream_background

    def play_stream(self, chunks, *, on_start=None, cancelled=None,
                    background: bool = False) -> float:
        """Play generated audio with bounded prefetch and cooperative cancellation."""
        if not self.enabled:
            return 0.0
        stop_ev = threading.Event()
        with self._stream_lock:
            if (not background and self._stream_background and self._stream_stop is not None
                    and self._stream_stop.is_set()):
                self._stream_lock.wait_for(lambda: self._stream_stop is None, timeout=.25)
            if self._stream_stop is not None:
                raise RuntimeError("已有语音正在播报")
            self._stream_stop = stop_ev
            self._stream_background = background
        pending = queue.Queue(maxsize=8)
        finished = threading.Event()
        errors = []
        producer = None
        iterator = None

        def stopped():
            return (stop_ev.is_set() or not self.enabled
                    or (cancelled is not None and cancelled()))

        def produce():
            try:
                while not stopped():
                    try:
                        chunk = next(iterator)
                    except StopIteration:
                        break
                    while not stopped():
                        try:
                            pending.put(chunk, timeout=0.05)
                            break
                        except queue.Full:
                            continue
            except Exception as exc:
                errors.append(exc)
            finally:
                try:
                    close = getattr(iterator, "close", None)
                    if close:
                        close()
                except Exception as exc:
                    errors.append(exc)
                finally:
                    finished.set()

        def queued():
            while not stopped():
                try:
                    yield pending.get(timeout=0.05)
                except queue.Empty:
                    if finished.is_set() and pending.empty():
                        if errors:
                            raise errors[0]
                        return

        def prepare(raw, sample_rate, output_rate):
            data = np.asarray(raw, dtype=np.float32).reshape(-1)
            if sample_rate <= 0:
                raise ValueError("语音采样率必须大于零")
            if sample_rate != output_rate and data.size:
                count = max(1, round(data.size * output_rate / sample_rate))
                data = np.interp(
                    np.arange(count) * sample_rate / output_rate,
                    np.arange(data.size), data,
                ).astype(np.float32)
            return np.clip(data * self.volume, -1.0, 1.0)

        def audio_parts(first, rate):
            yield prepare(first, rate, rate)
            for raw, sr in queued():
                data = prepare(raw, sr, rate)
                if data.size:
                    yield data

        try:
            if stopped():
                return 0.0
            iterator = iter(chunks)
            first = None
            while not stopped():
                try:
                    raw, rate = next(iterator)
                except StopIteration:
                    break
                if np.asarray(raw).size:
                    first = raw
                    break
            if first is None or stopped():
                return 0.0

            producer = threading.Thread(target=produce, name="tts-stream-prod", daemon=True)
            producer.start()
            if not self.wait_cue(cancelled=stopped) or stopped():
                return 0.0
            started = time.perf_counter()
            stream = None
            try:
                if self._sd is not None and hasattr(self._sd, "OutputStream"):
                    stream = self._sd.OutputStream(
                        samplerate=rate, channels=1, dtype="float32", device=self.device,
                    )
                    stream.__enter__()
            except Exception:
                if stream is not None:
                    stream.close()
                stream = None
                if self._winsound is None:
                    raise

            if stream is not None:
                with self._stream_lock:
                    self._active_stream = stream
                try:
                    if not stopped() and on_start:
                        on_start()
                    for data in audio_parts(first, rate):
                        for pos in range(0, data.size, 2048):
                            if stopped():
                                return time.perf_counter() - started
                            stream.write(data[pos:pos + 2048].reshape(-1, 1))
                finally:
                    try:
                        if stopped() or sys.exc_info()[0] is not None:
                            stream.abort()
                    finally:
                        with self._stream_lock:
                            self._active_stream = None
                        stream.__exit__(*sys.exc_info())
            elif self._winsound is not None:
                if not stopped() and on_start:
                    on_start()
                for data in audio_parts(first, rate):
                    if stopped():
                        break
                    self._play_winsound_chunk(data, rate, stopped, stop_ev)
            else:
                raise RuntimeError("没有可用的音频输出后端")
            return time.perf_counter() - started
        finally:
            stop_ev.set()
            with self._stream_lock:
                self._stream_stop = None
                self._stream_background = False
                self._stream_lock.notify_all()
            if producer is not None:
                if not background or not (cancelled is not None and cancelled()):
                    producer.join(timeout=1.0)
            elif iterator is not None:
                close = getattr(iterator, "close", None)
                if close:
                    close()

    def _play_winsound_chunk(self, data, rate, stopped, stop_ev):
        import tempfile

        pcm = (data * 32767.0).astype("<i2").tobytes()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            tmp = pathlib.Path(fh.name)
            with wave.open(fh, "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                wav.writeframes(pcm)
        try:
            if stopped():
                return
            flags = self._winsound.SND_FILENAME | self._winsound.SND_ASYNC | self._winsound.SND_NODEFAULT
            self._winsound.PlaySound(str(tmp), flags)
            until = time.monotonic() + len(data) / rate
            while not stopped():
                remaining = until - time.monotonic()
                if remaining <= 0:
                    break
                stop_ev.wait(min(0.05, remaining))
        finally:
            try:
                self._winsound.PlaySound(None, 0)
            finally:
                tmp.unlink(missing_ok=True)

    def stop(self) -> None:
        with self._stream_lock:
            event = self._stream_stop
            if event is not None:
                event.set()
            stream = self._active_stream
            cue_stream = self._cue_stream
            if self._cue_stop is not None:
                self._cue_stop.set()
        self._abort(cue_stream)
        self._abort(stream)
        if self._sd is not None:
            self._sd.stop()
        if self._winsound is not None:
            self._winsound.PlaySound(None, 0)
