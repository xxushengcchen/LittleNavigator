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
        self._stream_lock = threading.Lock()
        self._stream_stop: threading.Event | None = None
        self._active_stream = None
        # 即使启动时禁播也初始化后端，以便界面开关可以热生效。
        try:
            import sounddevice as sd
            self._sd = sd
            self._backend = "sounddevice"
        except Exception:
            try:
                import winsound
                self._winsound = winsound
                self._backend = "winsound"
            except Exception:
                self.enabled = False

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

    def play_stream(self, chunks, *, on_start=None, cancelled=None) -> float:
        """流式连续播放 `(float32_samples, sample_rate)` 迭代器，边合成边播。

        第 1 块到达后立即开流播放，同时由后台生产者线程提前拉取后续分块放进队列：
        因为本地 ZipVoice 合成速度约为播放的 2.5 倍（RTF ~0.4），后续分块会在
        前一块播放窗口内提前就绪，整句连续输出零卡顿；调用 `stop()` 或 `cancelled()`
        触发时在 <85 ms 内即时中断播放并停止拉取剩余分块。
        """
        if not self.enabled:
            return 0.0

        def _is_cancelled() -> bool:
            if cancelled is None:
                return False
            try:
                return bool(cancelled())
            except Exception:  # noqa: BLE001
                return False

        it = iter(chunks)
        first_arr = None
        first_sr = 0
        for raw, sr in it:
            if _is_cancelled():
                return 0.0
            arr = np.asarray(raw, dtype=np.float32).reshape(-1)
            if arr.size > 0 and int(sr) > 0:
                first_arr = arr
                first_sr = int(sr)
                break
        if first_arr is None:
            return 0.0

        stop_ev = threading.Event()
        with self._stream_lock:
            self._stream_stop = stop_ev

        q: queue.Queue = queue.Queue(maxsize=8)
        prod_err: list[BaseException] = []

        def _prepare(arr: np.ndarray, sr: int) -> np.ndarray:
            out = arr
            if sr != first_sr and out.size > 1:
                count = max(1, round(out.size * first_sr / sr))
                out = np.interp(
                    np.arange(count, dtype=np.float32) * sr / first_sr,
                    np.arange(out.size, dtype=np.float32),
                    out,
                ).astype(np.float32)
            if self.volume != 1.0:
                out = np.clip(out * self.volume, -1.0, 1.0).astype(np.float32)
            return out

        def _producer() -> None:
            try:
                for raw, sr in it:
                    if stop_ev.is_set() or _is_cancelled():
                        break
                    arr = np.asarray(raw, dtype=np.float32).reshape(-1)
                    if arr.size == 0 or int(sr) <= 0:
                        continue
                    prepared = _prepare(arr, int(sr))
                    while not stop_ev.is_set() and not _is_cancelled():
                        try:
                            q.put(prepared, timeout=0.05)
                            break
                        except queue.Full:
                            continue
            except BaseException as exc:  # noqa: BLE001
                prod_err.append(exc)
            finally:
                # 无论正常结束还是异常/取消，必须放入哨兵防止消费者死等
                while True:
                    try:
                        q.put(None, timeout=0.05)
                        break
                    except queue.Full:
                        if stop_ev.is_set():
                            try:
                                q.get_nowait()
                            except queue.Empty:
                                pass

        prod = threading.Thread(target=_producer, name="tts-stream-prod", daemon=True)
        prod.start()

        started = time.perf_counter()
        first_prepared = _prepare(first_arr, first_sr)

        try:
            if self._sd is not None and hasattr(self._sd, "OutputStream"):
                block = 2048  # ~85 ms @ 24 kHz：兼顾流畅度与 stop/cancel 响应速度
                with self._sd.OutputStream(
                    samplerate=first_sr,
                    channels=1,
                    dtype="float32",
                    device=self.device,
                ) as stream:
                    with self._stream_lock:
                        self._active_stream = stream
                    if on_start:
                        on_start()

                    def _write_arr(buf: np.ndarray) -> bool:
                        for pos in range(0, buf.size, block):
                            if stop_ev.is_set() or _is_cancelled():
                                return False
                            piece = buf[pos:pos + block]
                            stream.write(piece.reshape(-1, 1))
                        return True

                    if _write_arr(first_prepared):
                        while not stop_ev.is_set() and not _is_cancelled():
                            try:
                                nxt = q.get(timeout=0.05)
                            except queue.Empty:
                                continue
                            if nxt is None:
                                break
                            if not _write_arr(nxt):
                                break
            else:
                # 兜底后端（如 winsound 或精简版 sounddevice mock）：同样复用后台预取队列
                if on_start:
                    on_start()

                def _play_one(buf: np.ndarray) -> None:
                    if self._sd is not None:
                        self._sd.play(buf, first_sr, device=self.device, blocking=True)
                    elif self._winsound is not None:
                        pcm = (np.clip(buf, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                        wbuf = io.BytesIO()
                        with wave.open(wbuf, "wb") as wf:
                            wf.setnchannels(1)
                            wf.setsampwidth(2)
                            wf.setframerate(first_sr)
                            wf.writeframes(pcm)
                        self.play_bytes(wbuf.getvalue())

                _play_one(first_prepared)
                while not stop_ev.is_set() and not _is_cancelled():
                    try:
                        nxt = q.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if nxt is None:
                        break
                    _play_one(nxt)
        finally:
            stop_ev.set()
            with self._stream_lock:
                self._active_stream = None
                if self._stream_stop is stop_ev:
                    self._stream_stop = None
            prod.join(timeout=1.0)

        return time.perf_counter() - started

    def stop(self) -> None:
        with self._stream_lock:
            ev = self._stream_stop
            stream = self._active_stream
        if ev is not None:
            ev.set()
        if stream is not None:
            try:
                stream.abort()
            except Exception:  # noqa: BLE001
                pass
        if self._sd is not None:
            self._sd.stop()
        if self._winsound is not None:
            self._winsound.PlaySound(None, self._winsound.SND_PURGE)
