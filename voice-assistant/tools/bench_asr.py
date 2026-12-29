"""离线评估 PTT 转写、只读意图与进站候选，不录音、不播放、不连接游戏或云端。

python -m tools.bench_asr --local-corpus --stress
python -m tools.bench_asr --audio-dir ../models/test-audio --models sense-voice

自备语料在 manifest.jsonl 中每行写入 file、phrase、intent。intent 为只读问答键、
command（需逐项比对原句的操作及参数）或 guard（只验证没有产生可执行操作）。
逐字命中仅忽略空格、标点和大小写。命中意图不保证当前遥测中存在该读数。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import command_match, qa_confidence              # noqa: E402
from src.listener import command_consistent, prepare_input  # noqa: E402
from tools.asr_models import REGISTRY, SAMPLE_RATE, load   # noqa: E402
from tools.audio_io import read_wav                       # noqa: E402

AUDIO_DIR = ROOT.parent / "models" / "test-audio"
OUT_DIR = ROOT.parent / "models" / "bench"
CONDITIONS = ("clean", "20db", "10db")
STRESS = ("quiet", "click", "cut", "hum", "hiss")


def local_corpus(directory: Path):
    from src.tts_engine import TtsEngine
    directory.mkdir(parents=True, exist_ok=True)
    prompts = (ROOT / "tests/fixtures/asr/ptt_spoken.tsv").read_text(encoding="utf-8")
    for voice in ("naidou", "naiwa"):
        tts = TtsEngine("local", {"local_voice": voice})
        for line in prompts.splitlines():
            key, phrase = line.split("\t")
            path = directory / f"{voice}-{hashlib.sha256(phrase.encode()).hexdigest()[:16]}.wav"
            if not path.exists():
                path.write_bytes(tts.synth(phrase))
            yield dict(file=path.name, phrase=phrase, intent=key, voice=voice)


def augment(x, sr, cond, seed):
    """所有增强施加在设备的采样率上，之后才走产品重采样。"""
    rng = np.random.default_rng(seed)
    if cond in ("quiet", "click"):
        y = np.pad(x * .012, (int(.30 * sr), int(.40 * sr)))
        if cond == "click":
            y[int(.09 * sr):int(.10 * sr)] = .35
        return y, sr
    if cond == "cut":
        return x[int(.15 * sr):-int(.14 * sr)], sr
    if cond == "hum":
        return x + np.sin(2 * np.pi * 66 * np.arange(len(x)) / sr).astype("f") * np.std(x) * 1.5, sr
    if cond == "hiss":
        # 生成输入不依赖被测的麦克风转换器，便于跨版本复用同一测试信号。
        count = round(len(x) * 48000 / sr)
        x = np.interp(np.arange(count) * (sr / 48000), np.arange(len(x)), x).astype("f")
        spec = np.fft.rfft(rng.normal(size=len(x)))
        spec[:int(.2 * len(x))] = 0  # 9.6 kHz 以上，带外干扰与人声等功率。
        n = np.fft.irfft(spec, len(x))
        return (x + n * np.std(x) / (np.std(n) + 1e-9)).astype("f"), 48000
    y = np.pad(x, (int(.15 * sr), int(.10 * sr)))
    if cond == "clean":
        return y, sr
    freq = np.fft.rfftfreq(len(y))
    spec = rng.normal(size=len(freq)) + 1j * rng.normal(size=len(freq))
    n = np.fft.irfft(spec / np.sqrt(np.maximum(freq, 1e-4)), len(y))
    gain = np.linalg.norm(y) / (np.linalg.norm(n) + 1e-9) * 10 ** (-int(cond[:2]) / 20)
    return (y + gain * n).astype("f"), sr


def _text(s):
    return re.sub(r"[\W_]", "", s.casefold())


def _action(s):
    action = command_match.match(s)
    return action if action and action["kind"] != "unsupported" else None


def evaluate(asr, row, samples, sr, cond):
    seed = int.from_bytes(hashlib.sha256(row["file"].encode()).digest()[:4], "big") & 0x7fffffff
    seed = seed if cond in ("10db", "20db", "hiss") else 0
    x, rate = augment(samples, sr, cond, seed)
    if not x.size:
        raise ValueError(f"录音过短，无法模拟 {cond}")
    start = time.perf_counter()
    if rate != SAMPLE_RATE:
        from tools.audio_io import resample
        x = resample(x, rate, SAMPLE_RATE)
    audio, clipped = prepare_input(x, SAMPLE_RATE)
    result = asr.transcribe(audio, SAMPLE_RATE)
    text = result.text
    action = _action(text)
    blocked = bool(action and (clipped or not command_consistent(asr, audio, SAMPLE_RATE, text)))
    elapsed = (time.perf_counter() - start) * 1000
    key = "guard" if row.get("neg") else row["intent"]
    wanted = _action(row["phrase"]) if key == "command" else None
    if key == "command" and not wanted:
        raise ValueError(f"未能解析标注操作 {row['phrase']}")
    proposal = qa_confidence.propose(text)
    actual = proposal.key if proposal.accepted and not action else None
    return dict(file=row["file"], phrase=row["phrase"], text=text, noise=cond, noise_seed=seed,
                exact=_text(text) == _text(row["phrase"]), intent=key, actual=actual,
                action=action, blocked=blocked, clipped=bool(clipped), ms=round(elapsed, 2),
                control_hit=bool(wanted and wanted == action and not blocked),
                wrong_control=bool(action and not blocked and wanted != action))


def summarize(rows):
    readings = [r for r in rows if r["intent"] not in ("guard", "command")]
    return dict(total=len(rows), exact=sum(r["exact"] for r in rows),
                readings=len(readings), correct_readings=sum(r["intent"] == r["actual"] for r in readings),
                controls=sum(r["intent"] == "command" for r in rows),
                correct_controls=sum(r["control_hit"] for r in rows),
                blocked=sum(r["blocked"] for r in rows),
                wrong_controls=sum(r["wrong_control"] for r in rows),
                p95_ms=round(float(np.percentile([r["ms"] for r in rows], 95)), 1))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", default="sense-voice")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    source = ap.add_mutually_exclusive_group()
    source.add_argument("--audio-dir", type=Path, default=AUDIO_DIR)
    source.add_argument("--local-corpus", action="store_true", help="本地合成两套音色，复用输出目录内的 WAV")
    ap.add_argument("--stress", action="store_true")
    args = ap.parse_args()
    directory = args.audio_dir
    if args.local_corpus:
        directory = args.out / "corpus"
        manifest = list(local_corpus(directory))
    else:
        manifest = [json.loads(s) for s in (directory / "manifest.jsonl").read_text("utf-8-sig").splitlines()
                    if s.strip()]
    if args.limit:
        manifest = manifest[:args.limit]
    if not manifest:
        ap.error("语料为空")
    args.out.mkdir(parents=True, exist_ok=True)
    conditions = CONDITIONS + (STRESS if args.stress else ())
    summary = {}
    for name in (s.strip() for s in args.models.split(",")):
        if name not in REGISTRY:
            ap.error(f"未知识别模型 {name}")
        asr = load(name, num_threads=args.threads)
        asr.warmup()
        rows = []
        with (args.out / f"records-{name}.jsonl").open("w", encoding="utf-8") as f:
            for item in manifest:
                x, sr = read_wav(directory / item["file"])
                for cond in conditions:
                    entry = evaluate(asr, item, x, sr, cond)
                    rows.append(entry)
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        summary[name] = dict(noise_seed_algorithm="sha256-utf8-filename-first32-mask31",
                             overall=summarize(rows), by_condition={
                                 c: summarize([r for r in rows if r["noise"] == c]) for c in conditions})
    report = json.dumps(summary, ensure_ascii=False, indent=2)
    (args.out / "summary.json").write_text(report, encoding="utf-8")
    print(report)
    return int(any(r["overall"]["wrong_controls"] for r in summary.values()))


if __name__ == "__main__":
    raise SystemExit(main())
