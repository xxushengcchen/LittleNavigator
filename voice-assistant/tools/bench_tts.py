"""实机测试本地离线 ZipVoice-Distill TTS 的合成耗时、RTF 与输出质量。

用法：
  uv run --with sherpa-onnx --with numpy python -m tools.bench_tts
  uv run --with sherpa-onnx --with numpy python -m tools.bench_tts --threads 4 --out-dir /tmp/tts_out
"""
from __future__ import annotations

import argparse
import io
import pathlib
import sys
import time
import wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.tts_engine import TtsEngine, normalize_local_tts_text

DEFAULT_PHRASES: list[tuple[str, str]] = [
    ("01_yellow_flag", "注意，前方二号弯黄旗，左侧已清空。"),
    ("02_fuel_ok", "当前油量 36.8 升，预计够跑 11.4 圈，剩 8 圈完全够用。"),
    ("03_pit_confirm", "已取消换胎，只保留加 15 升油。"),
    ("04_gap_behind", "后车距离 1.4 秒，上一圈比你快 0.25 秒，守住内线。"),
    ("05_laptime", "上一圈 1:41.32，比个人最快慢 0.18 秒，三号弯丢了时间。"),
    ("06_position", "目前 P4，距离前三差 2.6 秒，还剩 12 分钟。"),
    ("07_tire_temp", "左前胎偏热 96 度，右前 88 度，稍微晚一点给油保护前轮。"),
    ("08_english_mix", "注意 Yellow Flag，前面 Car Left，Clear Left 后可以加速。"),
]


def _wav_stats(wav_bytes: bytes) -> tuple[float, int, float, float]:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    dur = n / float(sr) if sr else 0.0
    peak = float(np.max(np.abs(samples))) if samples.size else 0.0
    rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
    return dur, sr, peak, rms


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地 ZipVoice-Distill TTS 延迟与语料实测")
    parser.add_argument("--model-dir", default=str(ROOT.parent / "models" / "tts"))
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--num-steps", type=int, default=4)
    parser.add_argument("--out-dir", default="", help="可选：保存合成 WAV 文件到该目录")
    args = parser.parse_args(argv)

    out_dir = pathlib.Path(args.out_dir).expanduser().resolve() if args.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    tts = TtsEngine(
        "local",
        {
            "model_dir": args.model_dir,
            "num_threads": args.threads,
            "speed": args.speed,
            "num_steps": args.num_steps,
        },
    )
    status = tts.local_status()
    print(f"[状态] ready={status['ready']} model_dir={status['model_dir']} err={status['error']}", flush=True)
    if not status["ready"]:
        return 1

    print(
        f"[参数] threads={args.threads} speed={args.speed} num_steps={args.num_steps}\n",
        flush=True,
    )

    hot_latencies: list[float] = []
    hot_rtfs: list[float] = []

    for idx, (slug, raw_text) in enumerate(DEFAULT_PHRASES):
        norm = normalize_local_tts_text(raw_text)
        t0 = time.perf_counter()
        wav_bytes = tts.synth(raw_text)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        dur, sr, peak, rms = _wav_stats(wav_bytes)
        rtf = (dt_ms / 1000.0) / dur if dur > 0 else 0.0
        tag = "冷启动+首句" if idx == 0 else "热合成"
        if idx > 0:
            hot_latencies.append(dt_ms)
            hot_rtfs.append(rtf)
        if out_dir:
            (out_dir / f"{slug}.wav").write_bytes(wav_bytes)
        print(
            f"[{slug}] ({tag}) {dt_ms:6.0f} ms | 音频 {dur:4.2f}s @ {sr}Hz | RTF={rtf:.2f} | peak={peak:.2f} rms={rms:.3f}\n"
            f"  原文: {raw_text}\n"
            f"  规整: {norm}",
            flush=True,
        )

    if hot_latencies:
        print(
            f"\n[汇总（不含首句冷启动，共 {len(hot_latencies)} 句）]\n"
            f"  平均耗时: {sum(hot_latencies)/len(hot_latencies):.0f} ms "
            f"(最短 {min(hot_latencies):.0f} ms / 最长 {max(hot_latencies):.0f} ms)\n"
            f"  平均 RTF: {sum(hot_rtfs)/len(hot_rtfs):.2f} (<1.0 即快于实时)",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
