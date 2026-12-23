"""用合成样本和简易向量验证离线评测，不依赖本地模型或正式语料。"""
from unittest.mock import Mock

import numpy as np

from src import race_intent
from tools import intent_bench, race_bench


def test_race_bench_references_cover_both_comparison_orders():
    bench = race_bench.BENCH
    assert bench.direct == set(race_intent.LABELS) - {"clarify"}
    assert len(bench.direct) == 19
    keys = [bench.key_for(q) for group in bench.references.values() for q in group]
    assert len(keys) == len(set(keys))
    for side, car in race_intent.SIDES.items():
        assert f"我比{car}快多少" in bench.references[f"me_vs_{side}"]
        assert f"{car}比我快多少" in bench.references[f"{side}_vs_me"]


def test_race_bench_deduplicates_after_asr_correction(tmp_path):
    path = tmp_path / "samples.tsv"
    path.write_text("split\texpected\tquestion\n"
                    "dev\tlast\t我上圈圈速报给我听\n"
                    "test\tlast\t我上圈圈诉报给我听\n"
                    "test\tahead_vs_me\t前扯比我快多少\n"
                    "test\tbehind_gap\t后车离我多少秒\n", encoding="utf-8")
    splits, skipped = race_bench.BENCH.read_cases([path])
    assert skipped == {"duplicate": 1, "reference": 1}
    assert splits["test"] == [("behind_gap", "后车离我多少秒")]


def test_bench_independent_vectors_and_hybrid_only_after_rule_miss():
    calls = []

    def encode(texts):
        calls.extend(texts)
        return np.array([[1., 0.] if q.startswith("前车") else [0., 1.] for q in texts])

    match = Mock(side_effect=lambda q: "ahead_last" if q == "前车上一圈多少" else None)
    bench = intent_bench.IntentBench(
        {"ahead_last": ("前车上圈多少",), "other": ("其他",)},
        candidate=race_intent.candidate, match=match)
    retriever = intent_bench.Retriever(encode, bench)
    calls.clear()
    cases = [("ahead_last", "前车上一圈多少"), ("ahead_last", "前扯上圈多少"),
             ("other", "前车油温多少"), ("other", "加十升油"), ("other", "为什么给我黑旗"),
             ("other", "后车落后几圈")]
    row = bench.evaluate(cases, retriever, (.9, .1), repeats=2, rules_first=False)
    match.assert_not_called()
    assert calls == ["前车上一圈多少", "前车上圈多少"] * 2
    assert row["retrieved"] == row["correct"] == 2
    calls.clear()
    row = bench.evaluate(cases, retriever, (.9, .1), repeats=1)
    assert [call.args[0] for call in match.call_args_list] == [q for _, q in cases[:3]]
    assert calls == ["前车上圈多少"]
    assert row["retrieved"] == 1 and row["exact"] == len(cases)


def test_bench_calibration_abstains_when_no_safe_threshold():
    retriever = Mock()
    retriever.top.return_value = ("me_vs_ahead", .95, .1)
    dev = [("me_vs_ahead", "我比前车快多少"), ("ahead_vs_me", "前车比我快多少")]
    cutoffs, correct = race_bench.BENCH.calibrate(retriever, dev)
    assert correct == 0
    assert intent_bench.select(retriever.top.return_value, cutoffs) == "other"


def test_race_bench_separates_reversed_subjects_wrong_neighbors_and_ties():
    retriever = Mock()
    retriever.top.side_effect = [
        ("ahead_vs_me", .92, .12), ("me_vs_behind", .88, 0.),
        ("behind_last", .93, .12), ("me_vs_behind", .95, .1), ("vs_best", .95, .1),
    ] * 2
    cases = [("me_vs_ahead", "我比前车快多少"), ("behind_vs_me", "后车比我快多少"),
             ("ahead_gap", "前车差几秒"), ("me_vs_behind", "我比后车慢几秒"),
             ("vs_best", "上一圈比最佳慢多少")]
    row = race_bench.BENCH.evaluate(cases, retriever, (.85, .05), repeats=2, rules_first=False)
    assert row["direction_cases"] == row["raw_direction_cases"] == 3
    assert row["direction_correct"] == row["direction_swaps"] == 1
    assert row["neighbor_cases"] == 4 and row["neighbor_swaps"] == 1
    assert row["raw_direction_swaps"] == row["raw_direction_ties"] == 1
    assert row["wrong_direct"] == 2
