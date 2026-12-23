"""第九阶段离线实验。校准后固定模型和阈值，再评估未达到本地门槛的问题。

python -B -m tools.phase9_embeddings --out ../tmp/phase9-embed/frozen.json
python -B -m tools.phase9_embeddings new.tsv --policy ../tmp/phase9-embed/frozen.json --out ../tmp/phase9-embed/check.json

仅使用本地已校验的权重。调用方应先排除旧题和目录原句，工具保留输入中全部
规整去重后的题，另给去除目录原句及校准集重叠后的 novel 指标。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

from src import command_match, qa_confidence as confidence, qa_library as lib
from src.engine import _catalog_query
from tools.catalog_bench import offline, read_tsv, sample
from tools.catalog_embeddings import compatible, references
from tools.fuel_embeddings import DEFAULT_ROOT, load_encoder
from tools.routing_bench import unique

MODELS = ("m2v", "bge")
FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
# 固定旧题清单，新增盲测题不会被纳入校准。
DEVELOPMENT = ("routing_calibration", "routing_contrasts", "routing_scope", "routing_verify",
               "catalog_spoken", "catalog_radio", "catalog_expansion", "catalog_acceptance")
LIMIT = 24


def baseline(cases):
    rows = []
    with offline() as assistant:
        for key, question in cases:
            assistant._previous_local = None
            rec = assistant.ask(question, source="voice")
            layer = rec["layer"]
            score = rec.get("local_confidence")
            eligible = (layer == "ai_unconfigured" and score is not None and
                        score < confidence.THRESHOLD and command_match.match(question) is None)
            actual = rec.get("intent") if rec.get("local_status") == "answered" else None
            rows.append(dict(question=question, expected=key, actual=actual,
                             in_catalog=lib.canonical(question) in lib.INDEX,
                             layer=layer, method=rec.get("local_match"), local_score=score,
                             eligible=eligible))
    return rows


def guard(row, q, key):
    # 不能把相似度用作解除时段、车辆、额度和危险操作限制的依据。
    if row["method"] in ("tie", "ambiguous", "clarify", "disagreement"):
        return False
    if (confidence._OUTSIDE.search(q) or confidence._QUALIFIER.search(q)
            or confidence.scope_conflict(q)):
        return False
    return compatible(q, key) and not lib.unsupported_scope(q)


def rank(rows, model, root, refs):
    import numpy as np

    start = perf_counter()
    encode = load_encoder(model, root)
    labels, texts = zip(*refs)
    starts = [i for i, key in enumerate(labels) if not i or key != labels[i-1]]
    keys = [labels[i] for i in starts]
    vectors = encode(list(texts))
    build = perf_counter()-start
    times = []
    for row in rows:
        if not row["eligible"]:
            continue
        q = lib.canonical(row["question"])
        t0 = perf_counter()
        # 每个意图取其参考句中的最高分，间隔只比较两个不同意图。
        scores = np.maximum.reduceat(vectors @ encode([q])[0], starts)
        a, b = np.argsort(-scores, kind="stable")[:2]
        key = keys[a]
        safe = guard(row, q, key)
        ms = 1000*(perf_counter()-t0)
        times.append(ms)
        # 燃油、历史圈速和邻车读取也走原有分发，不能一律调用目录的 answer。
        if safe:
            query = _catalog_query(key)
            safe = query.resolve(query.intent, sample()).status == "answered"
        row[model] = dict(candidate=key, runner_up=keys[b], score=float(scores[a]),
                          gap=float(scores[a]-scores[b]), safe=safe, ms=round(ms, 4))
    return dict(build_s=round(build, 3), matrix_mib=round(vectors.nbytes/1048576, 3),
                tried=len(times), p95_ms=round(float(np.percentile(times, 95)), 4) if times else None)


def tune(rows, model):
    # 要求开发题额外误答为零。答对数相同时先选较高分数线，再选较大分差。
    eligible = [(r[model], r["expected"]) for r in rows if r["eligible"] and r[model]["safe"]]
    best = (0, 2., 2.)  # 无收益则关闭补答
    for i in range(50, 100):
        for j in range(1, 21):
            hits = [p["candidate"] == target for p, target in eligible
                    if p["score"] >= i/100 and p["gap"] >= j/100]
            if hits and all(hits):
                best = max(best, (len(hits), i/100, j/100))
    return dict(min_score=best[1], min_gap=best[2], rescued_on_dev=best[0])


def apply(rows, thresholds):
    for row in rows:
        if not row["eligible"]:
            continue
        for name, cuts in thresholds.items():
            pred = row[name]
            accepted = (pred["safe"] and pred["score"] >= cuts["min_score"] and
                        pred["gap"] >= cuts["min_gap"])
            pred.update(accepted=accepted, correct=pred["candidate"] == row["expected"] if accepted else None)


def metrics(rows, model=None):
    tried = [r for r in rows if r["eligible"]]
    changes = [r for r in tried if model and r[model]["accepted"]]
    rescued = sum(r[model]["correct"] for r in changes)
    previously_direct = [r for r in rows if r["actual"]]
    correct = sum(r["actual"] == r["expected"] for r in previously_direct)+rescued
    direct = len(previously_direct)+len(changes)
    targets = sum(r["expected"] != "other" for r in rows)
    return dict(size=len(rows), targets=targets, eligible=len(tried),
                eligible_targets=sum(r["expected"] != "other" for r in tried),
                rescued=rescued, extra_wrong=len(changes)-rescued,
                extra_false_accept=sum(r["expected"] == "other" for r in changes),
                direct=direct, correct=correct, wrong=direct-correct,
                precision=round(correct/direct, 5) if direct else None,
                coverage=round(correct/targets, 5) if targets else None)


def compare(rows):
    return {"rules": metrics(rows), **{m: metrics(rows, m) for m in MODELS}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("questions", type=Path, nargs="*")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--models", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--policy", type=Path, help="沿用已保存的旧题校准结果")
    args = parser.parse_args()
    if confidence.THRESHOLD != 55:
        parser.error("仅适用于 55 分的本地路由")
    if args.policy and not args.questions:
        parser.error("读取既有阈值时必须给出验证题")
    if args.out.resolve() in {p.resolve() for p in [*args.questions, args.policy] if p}:
        parser.error("输出路径必须与输入不同")
    refs = list(references(LIMIT))
    dev = list(unique((case for n in DEVELOPMENT for case in read_tsv(FIXTURES / f"{n}.tsv")), set()))
    known = {lib.canonical(q) for _, q in dev}
    digest = hashlib.sha256(json.dumps(refs, ensure_ascii=False).encode()).hexdigest()
    if args.policy:
        policy = json.loads(args.policy.read_text(encoding="utf8"))["policy"]
        if policy["ref_sha256"] != digest or policy["threshold"] != confidence.THRESHOLD:
            raise ValueError("参考目录或本地门槛已变更，请先独立重新校准")
    else:
        rows = baseline(dev)
        timings = {m: rank(rows, m, args.models, refs) for m in MODELS}
        cuts = {m: tune(rows, m) for m in MODELS}
        apply(rows, cuts)
        # 额外答对数相同时优先小模型；没有可验证的增益则保留原流程。
        selected = max(MODELS, key=lambda m: cuts[m]["rescued_on_dev"])
        if not cuts[selected]["rescued_on_dev"]:
            selected = "rules"
        policy = dict(threshold=confidence.THRESHOLD, ref_sha256=digest,
                      refs=len(refs), intents=len(set(k for k, _ in refs)),
                      per_intent_limit=LIMIT, dev_sources=DEVELOPMENT, cuts=cuts,
                      selected=selected, dev=compare(rows), timing=timings)
    report = dict(policy=policy)
    print("frozen", policy["selected"], policy["cuts"], flush=True)
    if args.questions:
        raw = [case for f in args.questions for case in read_tsv(f)]
        rows = baseline(unique(raw, set()))
        timings = {m: rank(rows, m, args.models, refs) for m in MODELS}
        apply(rows, policy["cuts"])
        for r in rows:
            r["in_dev"] = lib.canonical(r["question"]) in known
        novel = [r for r in rows if not r["in_catalog"] and not r["in_dev"]]
        report.update(raw=len(raw), full=compare(rows), novel=compare(novel), timing=timings)
        print("full", report["full"], flush=True)
    else:
        print("dev", policy["dev"], flush=True)
    report["rows"] = rows
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf8")


if __name__ == "__main__":
    main()
