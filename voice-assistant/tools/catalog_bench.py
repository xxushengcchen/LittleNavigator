"""通过模拟语音入口检查目录一致性。额外 TSV 的 expected 是日志中的 intent 或 other。"""
from __future__ import annotations

import argparse
import csv
import io
import json
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from src import command_match, config, qa_library
from src.engine import Assistant
from src.telemetry import SimTelemetry


def sample():
    """为每个查询提供完整读数的合成帧。只供演示和测试，不能用于补齐实车记录。"""
    return SimTelemetry(
        session_type="race", session_state=4, total_laps=19, session_time_total_s=1800,
        track_name="Monza", rpm=7310., gear=4, voltage=13.7, pit_sv_flags=0x7f,
        car_classes=[1, 2, 1, 1, 1, 1, 1, 1],
        car_class_positions=[1, 1, 2, 5, 4, 6, 7, 3],
        pit_sv_fuel=24., session_time=680.,
        tyre_history={w: dict(wear=.90-i*.01, temp=86.+i, session_time=600.)
                      for i, w in enumerate(("LF", "RF", "LR", "RR"))},
        recent_race_pace_laps=((7, 84.281, 1.41), (8, 84.053, 1.37), (9, 83.912, 1.44),
                               (10, 83.740, 1.42), (11, 83.512, 1.45))).read()


@contextmanager
def offline():
    with TemporaryDirectory() as d:
        cfg = config.compose({"ai": {"enabled": False, "tts": {"adapter": "off"}},
                              "telemetry": {"provider": "sim"}, "playback": {"enabled": False},
                              "proactive_radio": {"enabled": False}, "car_control": {"enabled": False}},
                             Path(d) / "isolated.yaml", read_env=False)
        cfg["_root"] = d
        assistant = Assistant(cfg, force_sim=True, no_play=True, out=io.StringIO())
        try:
            with patch("src.car_control.CarController.apply", side_effect=AssertionError("禁止写车")), \
                    patch.object(assistant, "ask_ai", side_effect=AssertionError("禁止外部问答")), \
                    patch.object(assistant, "snapshot", new=sample), \
                    patch.object(assistant, "_log", new=lambda *args: None):
                yield assistant
        finally:
            assistant.close()


def catalog():
    # 不对接话词做笛卡尔积。分别统计核心句和两种明确呼叫方式，不将其解释为新意图。
    for prefix in ("", "工程师，", "领航员，"):
        for key, _, text in qa_library.INDEX.values():
            yield key, prefix + text


def read_tsv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            yield row["expected"], row["question"]


def check(cases):
    seen, results = set(), []
    with offline() as a:
        for expected, text in cases:
            if expected not in qa_library.LABELS and expected not in qa_library.PAIRS and expected != "other":
                raise ValueError(expected)
            norm = qa_library.canonical(text)
            if norm in seen:
                continue
            seen.add(norm)
            # 每个样本独立，不得把上一行的比较对象带入下一行。
            a._previous_local = None
            rec = a.ask(text, source="voice")
            actual = rec.get("intent") if rec.get("local_status") == "answered" else None
            action = command_match.match(text)
            executable = bool(action and action["kind"] != "unsupported")
            ok = (actual == expected if expected != "other" else actual is None) and not executable
            results.append(dict(question=text, expected=expected, actual=actual, ok=ok,
                                in_catalog=norm in qa_library.INDEX, executable=executable,
                                layer=rec["layer"], status=rec.get("local_status"),
                                answer=rec.get("text", "")))
    return results


def summary(rows):
    positives = sum(r["expected"] != "other" for r in rows)
    direct = sum(r["actual"] is not None for r in rows)
    wrong = sum(r["actual"] is not None and r["actual"] != r["expected"] for r in rows)
    return dict(unique=len(rows), targets=positives, direct=direct, correct=direct-wrong,
                wrong=wrong, missed=positives-sum(r["ok"] and r["expected"] != "other" for r in rows),
                executable=sum(r["executable"] for r in rows), layers=dict(Counter(r["layer"] for r in rows)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--questions", type=Path)
    p.add_argument("--json", type=Path)
    args = p.parse_args()
    start = time.perf_counter()
    rows = check(read_tsv(args.questions) if args.questions else catalog())
    stats = summary(rows)
    print(stats, f"{time.perf_counter()-start:.2f}s")
    if args.json:
        args.json.write_text(json.dumps(dict(summary=stats, rows=rows), ensure_ascii=False), encoding="utf8")
    if not all(r["ok"] for r in rows):
        for r in [r for r in rows if not r["ok"]][:12]:
            print(r["question"], r["expected"], r["actual"], r["layer"])
        raise SystemExit(1)


if __name__ == "__main__":
    main()
