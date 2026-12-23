"""文本意图评测公用流程。仅读本地数据，不加载客户端或请求外部服务。"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
import time

import numpy as np

from src.phrase_match import normalize
from src.query_class import QueryKind, asks_lap_gap, classify
from src.segment_rules import is_full_split
from tools.fuel_embeddings import DEFAULT_ROOT, load_encoder

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
SPLITS = ("dev", "test", "holdout", "blind", "verify")


def blocked(q):
    if classify(q, None) in (QueryKind.OPERATION, QueryKind.SAFETY):
        return True
    return is_full_split(q) or asks_lap_gap(q)


def select(top, cutoffs):
    if top is not None and top[1] >= cutoffs[0] and top[2] >= cutoffs[1]:
        return top[0]
    return "other"


class Retriever:
    def __init__(self, encode, bench):
        self.encode = encode
        self.candidate = bench.candidate
        self.labels = list(bench.references)
        groups = bench.references.values()
        self.index = encode([bench.key_for(q) for group in groups for q in group])
        self.starts = np.cumsum([0] + [len(group) for group in groups][:-1])

    def top(self, q):
        text = self.candidate(q)
        if not text:
            return None
        vec = self.encode([text])[0]
        # 小索引直接计算点积。每类取最大值，分差只比较不同意图。
        scores = np.maximum.reduceat(np.einsum("ij,j->i", self.index, vec), self.starts)
        second, first = scores.argsort()[-2:]
        return self.labels[first], float(scores[first]), float(scores[first] - scores[second])


class IntentBench:
    def __init__(self, references, *, candidate, match, diagnostics=None):
        self.references = references
        self.direct = set(references) - {"other", "clarify"}
        self.candidate = candidate
        self.match = match
        self.diagnostics = diagnostics

    def key_for(self, q):
        return self.candidate(q) or normalize(q)

    def read_cases(self, paths):
        # 按编码器实际看到的文本（含同音纠错）去重。不同标签发生冲突时整组剔除。
        used = {self.key_for(q) for group in self.references.values() for q in group}
        cases, discarded = {}, Counter()
        for path in paths:
            with path.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f, delimiter="\t"):
                    q = row["question"].strip()
                    key = self.key_for(q)
                    label = row["expected"]
                    if not key or label not in self.references or row["split"] not in SPLITS:
                        raise ValueError(f"无效样本 {path}: {row}")
                    if key in used:
                        discarded["reference"] += 1
                    elif key in cases:
                        if cases[key] and cases[key][1] != label:
                            cases[key] = None
                            discarded["conflict"] += 2
                        else:
                            discarded["duplicate"] += 1
                    else:
                        cases[key] = (row["split"], label, q)
        splits = {s: [(v[1], v[2]) for v in cases.values() if v and v[0] == s]
                  for s in SPLITS}
        for name in ("blind", "verify"):
            if not splits[name]:
                del splits[name]
        if not splits["dev"] or not splits["test"]:
            raise ValueError("需要互不重叠的 dev 和 test 集")
        return splits, dict(discarded)

    def calibrate(self, retriever, dev):
        """仅用开发集校准模型。先约束错误，再最大化直答数。"""
        rows = [(label, retriever.top(q)) for label, q in dev if not blocked(q)]
        best, cutoffs = 0, (2., 2.)
        for score in range(95, 39, -1):
            for gap in range(15, 0, -1):
                trial = (score / 100, gap / 100)
                correct = 0
                for expected, top in rows:
                    pred = select(top, trial)
                    if pred in self.direct:
                        if pred != expected:
                            break
                        correct += 1
                else:
                    if correct > best:
                        best, cutoffs = correct, trial
        return cutoffs, best

    def evaluate(self, cases, retriever=None, cutoffs=None, repeats=3, *, rules_first=True):
        elapsed, semantic, mistakes, decisions = [], [], [], []
        direct = correct = answerable = hits = 0
        per_intent = {k: Counter() for k in self.references}
        for rep in range(repeats):
            for expected, question in cases:
                start = time.perf_counter_ns()
                pred = "other" if blocked(question) else None
                if pred is None and rules_first:
                    pred = self.match(question)
                top = None
                if pred is None and retriever is not None:
                    top = retriever.top(question)
                    pred = select(top, cutoffs)
                dt = (time.perf_counter_ns() - start) / 1e6
                elapsed.append(dt)
                if top is not None:
                    semantic.append(dt)
                if rep:
                    continue
                pred = pred or "other"
                answerable += expected in self.direct
                direct += pred in self.direct
                hits += expected == pred
                correct += pred == expected and pred in self.direct
                per_intent[expected][pred] += 1
                if self.diagnostics:
                    decisions.append((expected, pred, top))
                if pred != expected:
                    mistakes.append({"question": question, "expected": expected, "pred": pred, "top": top})

        def p95(xs):
            return round(float(np.percentile(xs, 95)), 4) if xs else None

        return {
            "total": len(cases), "exact": hits,
            "answerable": answerable, "direct": direct, "correct": correct,
            "wrong_direct": direct - correct,
            "precision_pct": round(100 * correct / direct, 2) if direct else None,
            "coverage_pct": round(100 * correct / answerable, 2) if answerable else None,
            "retrieved": len(semantic) // repeats, "repeats": repeats,
            "p95_all_ms": p95(elapsed), "p95_retrieval_path_ms": p95(semantic),
            "confusion": per_intent, "errors": mistakes,
            **(self.diagnostics(decisions) if self.diagnostics else {}),
        }

    def run(self, description, paths):
        p = argparse.ArgumentParser(description=description)
        p.add_argument("--models", choices=["bge", "m2v"], nargs="+", default=[])
        p.add_argument("--root", type=Path, default=DEFAULT_ROOT)
        p.add_argument("--repeats", type=int, default=3)
        p.add_argument("--json", type=Path)
        args = p.parse_args()
        if args.repeats < 1:
            p.error("--repeats 必须为正整数")
        data, excluded = self.read_cases(paths)
        result = {"excluded": excluded, "sizes": {k: len(v) for k, v in data.items()}}
        print(result)
        if not data["holdout"]:
            raise ValueError("缺少独立留出集")
        reports = [s for s in data if s != "dev"]
        for split in reports:
            result[split] = {}
        for name in ["rules", *args.models]:
            retriever = None
            cutoffs = calibrated = None
            if name != "rules":
                retriever = Retriever(load_encoder(name, args.root), self)
                cutoffs, calibrated = self.calibrate(retriever, data["dev"])
            for split in reports:
                for rules_first in ([True, False] if retriever else [True]):
                    mode = "rules+" + name if rules_first and retriever else name
                    row = self.evaluate(data[split], retriever, cutoffs, args.repeats, rules_first=rules_first)
                    row.update(cutoffs=cutoffs, dev_correct=calibrated)
                    print(split, mode, {k: v for k, v in row.items() if k not in ("errors", "confusion")})
                    result[split][mode] = row
        if args.json:
            args.json.parent.mkdir(parents=True, exist_ok=True)
            args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
