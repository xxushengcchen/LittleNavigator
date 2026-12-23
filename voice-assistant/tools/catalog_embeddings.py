"""开发用的纯离线对照。保留完整规则链，只对可继续提问的未命中样本模拟补答。"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import time

from src import qa_library, qa_spoken
from tools.catalog_bench import check, read_tsv, sample, summary
from tools.fuel_embeddings import DEFAULT_ROOT, load_encoder


def references(limit=24):
    """每项按原目录顺序等距取样，避免问法较多的意图占据整个近邻列表。"""
    groups = defaultdict(list)
    for norm, (key, _, _) in qa_library.INDEX.items():
        groups[key].append(norm)
    for key, texts in sorted(groups.items()):
        n = min(limit, len(texts))
        for i in range(n):
            yield key, texts[i * len(texts) // n]


def compatible(q, key):
    """先保留对象、时间窗口和敏感表达。相似度不能绕过操作入口或变更读数口径。"""
    if (not q or len(q) > 42 or qa_spoken._BLOCK.search(q)
            or re.search(r"别再|别念|禁止|不报|不听|不太想|别给|取消|切换|开启|关闭|设置|调整|帮调|操作|能不能进|可以进|会怎样|还会|之后|之前|过线时|发车时|起步时|出站|到时候|实时胎|胎压|胎面|胎温|磨损|损伤", q)):
        return False
    a = bool(re.search("前车|前面|前边|前方|身前|前头|我跟着", q))
    b = bool(re.search("后车|后面|后边|后方|身后|后头|跟着我|后视镜", q))
    if key in ("both_gap", "ext_nearer", "ext_faster_neighbor"):
        return (a and b) or "前后" in q
    if a != ("ahead" in key) or b != ("behind" in key) or ("前后车" in q):
        return False
    if not a and not b and qa_spoken._OTHER.search(q):
        return False
    window = re.findall(r"([零一二两三四五六七八九十\d]+)个?圈", q)
    if key.endswith(("3", "5")):
        return len(window) == 1 and window[0] in (("三", "3") if key[-1] == "3" else ("五", "5"))
    if any(x not in ("一", "1") for x in window):
        return False
    return not qa_library.unsupported_scope(q)


def tune(rows):
    """在开发题上单独考察检索器，包括规则已答的难负例和近邻。不使用盲测题定阈值。"""
    possible = [r for r in rows if r["safe"]]
    best, cuts = 0, (2., 2.)
    for score in range(98, 49, -1):
        for gap in range(20, 0, -1):
            accepted = [r for r in possible if r["score"] >= score/100 and r["gap"] >= gap/100]
            if len(accepted) > best and all(r["key"] == r["expected"] for r in accepted):
                best, cuts = len(accepted), (score/100, gap/100)
    return dict(min_score=cuts[0], min_gap=cuts[1], dev_correct=best, dev_size=len(rows))


def retrieval(name, root, dev, holdout):
    import numpy as np

    start = time.perf_counter()
    encoder = load_encoder(name, root)
    ids, texts = zip(*references())
    starts = [i for i, k in enumerate(ids) if i == 0 or k != ids[i-1]]
    keys = [ids[i] for i in starts]
    matrix = encoder(list(texts))
    build = time.perf_counter() - start

    def rank(r):
        q = qa_library.canonical(r["question"])
        t = time.perf_counter()
        scores = np.maximum.reduceat(matrix @ encoder([q])[0], starts)
        first, second = scores.argsort()[-2:][::-1]
        key = keys[first]
        safe = compatible(q, key) and not r["executable"] and r["layer"] not in ("safety", "refuse")
        return dict(expected=r["expected"], key=key, score=float(scores[first]),
                    gap=float(scores[first]-scores[second]), safe=safe,
                    ms=1000*(time.perf_counter()-t))

    cuts = tune([rank(r) for r in dev])
    changes, latency, merged = [], [], []
    for row in holdout:
        new = dict(row)
        if row["layer"] == "ai_unconfigured" and not row["executable"] and not row["status"]:
            pred = rank(row)
            latency.append(pred["ms"])
            if pred["safe"] and pred["score"] >= cuts["min_score"] and pred["gap"] >= cuts["min_gap"]:
                ans = qa_library.answer(pred["key"], sample())
                if ans.status == "answered":
                    new.update(actual=pred["key"], ok=pred["key"] == row["expected"],
                               answer=ans.text, status=ans.status, layer=name)
                    changes.append({**pred, "question": row["question"], "ok": new["ok"]})
        merged.append(new)
    return dict(**cuts, references=len(texts), build_s=round(build, 3),
                matrix_mib=round(matrix.nbytes/1048576, 2), tried=len(latency),
                p95_ms=round(float(np.percentile(latency, 95)), 3) if latency else None,
                changes=changes, full=summary(merged),
                novel=summary([r for r in merged if not r["in_catalog"]]))


def independent(rows, known):
    """排除历史语料与开发题。保留目录重叠标识供独立计分。"""
    seen = {}
    for key, text in rows:
        q = qa_library.canonical(text)
        if q in known:
            continue
        if q in seen and key != seen[q]:
            raise ValueError(f"同一题有冲突标注 {text}")
        if q not in seen:
            seen[q] = key
            yield key, text


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("questions", type=Path, nargs="+")
    p.add_argument("--models", type=Path, default=DEFAULT_ROOT)
    p.add_argument("--exclude", action="append", default=[], type=Path,
                   help="额外排除的开发语料，可重复传入")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--fixtures", type=Path, default=Path("tests/fixtures"))
    args = p.parse_args()
    dev = check(read_tsv(args.fixtures / "catalog_spoken.tsv"))
    known = {qa_library.canonical(q) for f in (*args.fixtures.glob("*.tsv"), *args.exclude)
             if f.resolve() not in {p.resolve() for p in args.questions}
             for _, q in read_tsv(f)}
    raw = [item for f in args.questions for item in read_tsv(f)]
    rows = check(independent(raw, known))
    if not rows:
        raise ValueError("没有独立题目")
    result = dict(raw=len(raw), excluded=len(raw)-len(rows), rules=dict(full=summary(rows),
                  novel=summary([r for r in rows if not r["in_catalog"]])), rows=rows)
    print(result["rules"], flush=True)
    for name in ("bge", "m2v"):
        report = result[name] = retrieval(name, args.models, dev, rows)
        print(name, {k: v for k, v in report.items() if k != "changes"}, flush=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
