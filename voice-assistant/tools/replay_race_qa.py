"""逐题复查实车问答日志。用 python -m tools.replay_race_qa answers.jsonl --json report.json。"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import fields, replace
from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from src import config
from src.engine import Assistant
from src.telemetry import DerivedTracker, Snapshot


def restore(frame: dict) -> Snapshot:
    """只还原采集器保存的三辆车，保留原来的车号和缺值。"""
    values = {f.name: frame[f.name] for f in fields(Snapshot) if f.name in frame}
    s = Snapshot(**values)
    s.connected = frame.get("connected", s.source == "irsdk")
    s.session_id = (s.connection_epoch, s.session_type, s.car_idx, frame.get("session_id"))
    s.recent_lap_times = tuple(map(tuple, s.recent_lap_times or ()))
    indices = ((s.car_idx, "self"), (s.gap_ahead_idx, "ahead"), (s.gap_behind_idx, "behind"))
    cars = [(i, frame[key]) for i, key in indices
            if type(i) is int and 0 <= i < 256 and frame.get(key)]
    if not cars:
        return s
    count = 1 + max(i for i, _ in cars)
    for field in ("car_lap_dist", "car_est_times", "car_in_pits", "car_surfaces",
                  "car_last_laps", "car_best_laps", "car_completed_laps"):
        readings = [None] * count
        for i, car in cars:
            readings[i] = car.get(field)
        if any(value is not None for value in readings):
            setattr(s, field, readings)
    return s


def _crossing(previous, current):
    """仅给本地最快圈复核估计过线时刻。圈时本身必须来自实车记录。"""
    if (previous is not None and previous.lap is not None and current.lap == previous.lap + 1
            and previous.session_time is not None and current.session_time is not None
            and 0 < current.session_time - previous.session_time <= 6
            and previous.car_lap_dist and current.car_lap_dist and type(current.car_idx) is int
            and 0 <= current.car_idx < min(len(previous.car_lap_dist), len(current.car_lap_dist))):
        a = previous.car_lap_dist[previous.car_idx]
        b = current.car_lap_dist[current.car_idx]
        if a is not None and b is not None and .8 <= a <= 1 and 0 <= b <= .2 and a - b < 1:
            fraction = (1 - a) / (1 - a + b)
            return previous.session_time + (current.session_time - previous.session_time) * fraction
    return current.session_time


def _first(s, tracked):
    """首圈需要过线判定和两路官方读数共同支持。"""
    value = dict(tracked.recent_lap_times).get(1)
    i = s.car_idx
    if (value and s.lap == 2 and s.lap_completed == 1 and s.lap_last
            and s.car_last_laps and s.car_completed_laps and type(i) is int
            and 0 <= i < min(len(s.car_last_laps), len(s.car_completed_laps))
            and s.car_completed_laps[i] == 1 and s.car_last_laps[i]
            and round(s.lap_last, 3) == round(s.car_last_laps[i], 3) == value):
        return value


def snapshots(rows):
    previous = candidate = first = None
    for row in rows:
        frame = row["frame"]
        s = restore(frame)
        if (previous is None or s.session_id != previous.session_id or not s.connected
                or s.in_garage or frame.get("connection_epoch") is None
                or s.session_time is None or previous.session_time is None
                or s.session_time <= previous.session_time or s.lap is None
                or previous.lap is None or s.lap < previous.lap):
            raw, aligned = DerivedTracker(), DerivedTracker()
            previous = candidate = first = None
            confirmed = set()
        # 不让稀疏采样重新算出的油耗、秒差和趋势污染原快照。
        tracked = raw.update(replace(s))
        best = aligned.update(replace(s, session_time=_crossing(previous, s)))
        value = _first(s, tracked)
        if value and value == candidate:
            first = value
        candidate = value
        if first:
            s.recent_lap_times = tuple((n, first if n == 1 and t is None else t)
                                       for n, t in s.recent_lap_times)
        confirmed.update(t for n, t in best.recent_lap_times
                         if n > 1 and t and (n, t) in s.recent_lap_times)
        if s.local_best_lap is None and best.local_best_lap in confirmed:
            s.local_best_lap = best.local_best_lap
        previous = s
        yield row, s


def replay(rows):
    results = []
    with tempfile.TemporaryDirectory() as folder:
        cfg = config.compose({
            "telemetry": {"provider": "sim"}, "car_control": {"enabled": False},
            "ai": {"enabled": False, "tts": {"adapter": "off"}},
            "proactive_radio": {"enabled": False}, "playback": {"enabled": False},
        }, Path(folder) / "config.yaml", read_env=False)
        cfg["_root"] = folder
        assistant = Assistant(cfg, force_sim=True, no_play=True, out=io.StringIO())
        try:
            for row, s in snapshots(rows):
                # 保留提问时的数据年龄，陈旧帧在复核时仍应被拒答。
                age = datetime.fromisoformat(row["asked_at"]).timestamp() - row["frame"]["t"]
                with patch.object(assistant, "snapshot", return_value=s):
                    s.t = time.time() - age
                    rec = assistant.ask(row["question"], source="keyboard")
                before = {k: row[k] for k in ("actual", "layer", "status", "answer")}
                after = {"actual": rec.get("intent", "").removeprefix("fuel_"),
                         "layer": rec.get("layer"), "status": rec.get("local_status", "miss"),
                         "answer": rec.get("text") or rec.get("reason", "")}
                results.append({"n": row["n"], "question": row["question"], "expected": row["expected"],
                                "before": before, "after": after, "changed": before != after,
                                "recent_lap_times": s.recent_lap_times,
                                "local_best_lap": s.local_best_lap})
        finally:
            assistant.close()
    summary = {"total": len(results)}
    for side in ("before", "after"):
        summary[side] = {"statuses": dict(Counter(r[side]["status"] for r in results)),
                         "intent_hits": sum(r[side]["actual"] == r["expected"] for r in results)}
    summary["changed"] = [r["n"] for r in results if r["changed"]]

    def answered(side):
        return {r["n"] for r in results if r[side]["status"] == "answered"}

    summary["newly_answered"] = sorted(answered("after") - answered("before"))
    summary["lost_answers"] = sorted(answered("before") - answered("after"))
    return {"summary": summary, "rows": results, "limits": [
        "按日志标签统计意图命中。回答数量和文案变化不能证明内容正确。",
        "五秒采样不能重建逐帧状态。保留日志中的油耗、秒差、趋势和已结算圈时，不推算缺失的比赛剩余时间。",
        "首圈经原始采样重放及连续两次双读数确认。本地最快另按过线前后位置插值校时，只接受已记录的圈时。",
    ]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--json", required=True, type=Path)
    args = parser.parse_args()
    if args.json.exists() and args.log.samefile(args.json):
        parser.error("输出不能覆盖原日志")
    with args.log.open(encoding="utf-8-sig") as source:
        report = replay(json.loads(line) for line in source if line.strip())
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
