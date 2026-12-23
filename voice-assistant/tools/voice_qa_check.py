"""离线验证 16 位 PCM WAV，不开麦、不播放、不连接游戏。

python -m tools.voice_qa_check --out ../tmp/check --case level q1.wav --case avg3 q2.wav
python -m tools.voice_qa_check --out ../tmp/check --log answers.jsonl --n 1 --case finish q3.wav

每条 --case 都使用同一帧或默认模拟数据。match 只核对意图，status 单独标明是否直答。
"""
from __future__ import annotations

import argparse
from datetime import datetime
import io
import json
from pathlib import Path
import time
from unittest.mock import patch
import uuid
import wave

import numpy as np

from src import config, fuel_qa, qa_library, race_intent
from src.engine import Assistant
from src.listener import _trim_silence
from tools.audio_io import read_wav, write_wav
from tools.replay_race_qa import restore


def _load_asr(models):
    from tools.asr_models import load
    return load("sense-voice", models_root=models)


def _read_rows(log):
    rows = {}
    if log is not None:
        with Path(log).open(encoding="utf-8-sig") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    if row["n"] in rows:
                        raise ValueError(f"日志题号重复 {row['n']}")
                    rows[row["n"]] = row
    return rows


class VoiceCheck:
    """每个验证会话复用一次加载的模型，供桌面手动采集及批量文件串行调用。"""

    def __init__(self, out_dir, voice="naidou", models_root=None, log=None):
        self.out = Path(out_dir).resolve()
        self.voice = voice
        self.models = Path(models_root or Path(__file__).resolve().parents[2] / "models").resolve()
        self.rows = _read_rows(log)
        self.assistant = None

    def __enter__(self):
        if self.assistant is not None:
            raise RuntimeError("验证会话已启动")
        # 不读取用户配置、API 密钥或桌面应用的日志。
        cfg = config.compose({
            "telemetry": {"provider": "sim"},
            "playback": {"enabled": False}, "proactive_radio": {"enabled": False},
            "car_control": {"enabled": False},
            "ai": {"enabled": False, "tts": {"adapter": "local", "local_voice": self.voice,
                                             "model_dir": str(self.models / "tts")}},
        }, self.out / "isolated.yaml", read_env=False)
        cfg["_root"] = str(self.out)
        self.asr = _load_asr(self.models)
        a = Assistant(cfg, force_sim=True, no_play=True, out=io.StringIO())
        if a.car is not None:
            a.car.close()
            a.car = None
        if a.ai or a.player.enabled or a.tts is None or a.tts.adapter != "local":
            a.close()
            raise RuntimeError("无法初始化隔离的本地语音环境")
        self.assistant = a
        return self

    def __exit__(self, *exc):
        self.assistant.close()
        self.assistant = self.asr = None

    def run(self, wav_path, expected, n=None):
        with wave.open(str(wav_path), "rb") as w:
            if w.getnchannels() not in (1, 2):
                raise ValueError("请提供单声道或双声道 WAV")
        x, rate = read_wav(wav_path)
        return self.run_samples(x, rate, expected, n=n, name=Path(wav_path).name)

    def run_samples(self, x, rate, expected, n=None, name="mic"):
        """接收一段浮点或 int16 录音，只写入文字结果及本地合成的回答。"""
        a = self.assistant
        if a is None:
            raise RuntimeError("请在 with VoiceCheck(...) 中运行")
        expected = expected.removeprefix("fuel_")
        if (expected not in fuel_qa.LABELS and expected not in race_intent.LABELS
                and expected not in qa_library.BY_KEY and expected not in qa_library.PAIRS
                and expected not in qa_library.LIMITS):
            raise ValueError(f"未知意图 {expected}")
        if n is not None and (type(n) is not int or n not in self.rows):
            raise ValueError(f"日志中没有题号 {n}")
        if not (0 < rate <= 384000 and rate == int(rate)):
            raise ValueError("采样率无效")
        rate = int(rate)
        x = np.asarray(x)
        x = x.astype(np.float32) / 32768 if x.dtype == np.int16 else np.asarray(x, dtype=np.float32)
        if x.ndim == 2 and x.shape[1] in (1, 2):
            x = x.mean(axis=1)
        if x.ndim != 1 or not x.size or not np.isfinite(x).all() or np.max(np.abs(x)) > 8:
            raise ValueError("录音为空、声道数量错误或信号无效")
        start = time.perf_counter()
        released = time.monotonic()
        text = self.asr.transcribe(_trim_silence(x, rate), rate).text
        decoded = time.perf_counter()
        if n is None:
            snap = a.snapshot()
        else:
            row = self.rows[n]
            snap = restore(row["frame"])
            # 使用原提问时的数据年龄，过期或断连的帧仍应拒答。
            age = datetime.fromisoformat(row["asked_at"]).timestamp() - snap.t
            snap.t = time.time() - age
        with patch.object(a, "snapshot", return_value=snap):
            capture = a.capture_context()
            capture["released_at"] = released
            rec = a.ask(text, source="voice", extra={"_capture": capture})
        actual = (rec.get("intent") or "").removeprefix("fuel_")
        answer = rec.get("text") or ""
        path = None
        render = time.perf_counter()
        if answer:
            chunks = list(a.tts.synth_stream(answer))
            if not chunks or len({sr for _, sr in chunks}) != 1:
                raise ValueError("未生成统一采样率的回答")
            samples = np.concatenate([chunk for chunk, _ in chunks])
            if not np.isfinite(samples).all() or not np.any(samples):
                raise ValueError("合成结果无效或静音")
            path = self.out / f"{self.voice}-{uuid.uuid4().hex}.wav"
            write_wav(path, samples, chunks[0][1])
        done = time.perf_counter()
        result = dict(wav=name, n=n, voice=self.voice, transcript=text, expected=expected,
                      actual=actual, match=actual == expected, layer=rec["layer"],
                      status=rec.get("local_status", "miss"), answer=answer or rec.get("reason", ""),
                      audio=str(path) if path else None, elapsed_ms=round((done-start)*1000, 2),
                      asr_ms=round((decoded-start)*1000, 2), tts_ms=round((done-render)*1000, 2))
        with (self.out / "results.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(result, ensure_ascii=False) + "\n")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", nargs=2, action="append", required=True, metavar=("INTENT", "WAV"))
    parser.add_argument("--voice", choices=config.LOCAL_TTS_VOICES, default="naidou")
    parser.add_argument("--models-root", type=Path)
    parser.add_argument("--log", type=Path)
    parser.add_argument("--n", type=int)
    args = parser.parse_args()
    if (args.log is None) != (args.n is None):
        parser.error("--log 和 --n 必须一起指定")
    with VoiceCheck(args.out, args.voice, args.models_root, args.log) as check:
        for expected, path in args.case:
            print(json.dumps(check.run(path, expected, args.n), ensure_ascii=False))


if __name__ == "__main__":
    main()
