"""纯离线路由评估。用独立开发题选门槛，另用未参与选点的题只评当前门槛。"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import csv
import json
from time import perf_counter

from src import qa_confidence as confidence, qa_library as lib
from tools.catalog_bench import offline, read_tsv


def unique(cases, exclude):
    seen = {}
    for key, text in cases:
        if key not in lib.LABELS and key not in lib.PAIRS and key != "other":
            raise ValueError(f"未知标签 {key}")
        q = lib.canonical(text)
        if q in exclude:
            continue
        if q in seen:
            if key != seen[q]:
                raise ValueError(f"同一句标注冲突 {text}")
            continue
        seen[q] = key
        yield key, text


def evaluate(cases):
    # 启用模拟遥测。无真实 SDK、车控、模型请求、合成或播放。
    rows = []
    with offline() as a:
        for key, text in cases:
            a._previous_local = None
            start = perf_counter()
            rec = a.ask(text, source="voice")
            elapsed = (perf_counter()-start)*1000
            guess = rec.get("local_candidate")
            if guess not in lib.LABELS and guess not in lib.PAIRS:
                guess = None
            actual = rec.get("intent") if rec.get("local_status") == "answered" else None
            score = rec.get("local_confidence", 0)
            projected = guess if score >= confidence.THRESHOLD else None
            if actual != projected:
                raise AssertionError((text, projected, rec))
            rows.append(dict(expected=key, question=text, candidate=guess, score=score,
                             method=rec.get("local_match", "guard"), layer=rec["layer"],
                             in_catalog=lib.canonical(text) in lib.INDEX, ms=round(elapsed, 3)))
    return rows


def stats(rows, threshold):
    selected = [r for r in rows if r["candidate"] and r["score"] >= threshold]
    correct = sum(r["expected"] == r["candidate"] for r in selected)
    targets = sum(r["expected"] != "other" for r in rows)
    fp = sum(r["expected"] == "other" for r in selected)
    return dict(threshold=threshold, size=len(rows), targets=targets, direct=len(selected),
                correct=correct, wrong=len(selected)-correct, false_accept=fp,
                coverage=round(correct / targets, 5) if targets else None,
                precision=round(correct / len(selected), 5) if selected else None)


def choose(rows):
    # 先要求不直答范围外题，且全部直答准确率至少 99%。再最大化答对数，
    # 同分时优先少误答，再取较高的门槛，降低额外样本误入的风险。
    sweep = [stats(rows, t) for t in range(1, 101)]
    valid = [s for s in sweep if not s["false_accept"] and s["direct"] and
             100*s["correct"] >= 99*s["direct"]]
    if not valid:
        raise ValueError("没有满足准确率和反例限制的门槛")
    best = max(valid, key=lambda s: (s["correct"], -s["wrong"], s["threshold"]))
    return best, sweep


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--holdout", type=Path)
    p.add_argument("--audio", type=Path)
    args = p.parse_args()
    fixtures = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    dev = [fixtures / ("routing_" + name + ".tsv") for name in ("calibration", "contrasts", "scope")]
    past = {lib.canonical(q) for f in fixtures.glob("*.tsv")
            if f not in dev and f.name != "routing_verify.tsv"
            and f != (args.holdout.resolve() if args.holdout else None)
            for _, q in read_tsv(f)}
    raw = [case for f in dev for case in read_tsv(f)]
    dev_rows = evaluate(unique(raw, past))
    pick, sweep = choose(dev_rows)
    report = dict(configured=confidence.THRESHOLD, raw_dev=len(raw), pick=pick, sweep=sweep,
                  dev=dev_rows, deployed_dev=stats(dev_rows, confidence.THRESHOLD))
    print("calibration", len(raw), pick)
    if args.holdout:
        if pick["threshold"] != confidence.THRESHOLD:
            raise ValueError("先核对开发集选点和运行时门槛，再打开独立题集")
        raw_h = list(read_tsv(args.holdout))
        known = past | {lib.canonical(q) for _, q in raw}
        rows = evaluate(unique(raw_h, known))
        novel = [r for r in rows if not r["in_catalog"]]
        report.update(raw_holdout=len(raw_h), holdout=rows,
                      full=stats(rows, confidence.THRESHOLD), novel=stats(novel, confidence.THRESHOLD))
        print("holdout", len(raw_h), report["full"], report["novel"])
        print("layers", dict(Counter(r["layer"] for r in novel)))
    if args.audio:
        # 同一句分别以两种音色录制，保留全部尝试，包括 ASR 空串和重复转写。
        with args.audio.open(encoding="utf-8-sig", newline="") as f:
            raw_audio = list(csv.DictReader(f, delimiter="\t"))
        audio = evaluate((r["expected"], r["question"]) for r in raw_audio)
        for r, original in zip(audio, raw_audio, strict=True):
            r.update(original=original["original"], voice=original["voice"])
        report.update(audio=audio, audio_stats=stats(audio, confidence.THRESHOLD))
        print("audio", report["audio_stats"])
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf8")


if __name__ == "__main__":
    main()
