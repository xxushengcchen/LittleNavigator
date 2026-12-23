"""离线圈速、前后车意图对照。可选 --models bge m2v，模型仅从本地加载。"""
from __future__ import annotations

from src import race_intent
from tools.intent_bench import FIXTURES, IntentBench


REFERENCES = {
    "last": ("我上一圈多少", "刚才那圈用了多久", "报下上圈圈速", "我刚跑了几分几秒"),
    "best": ("个人最佳圈速多少", "我最快一圈", "我的PB是多少", "我最好圈时是多少"),
    "vs_best": ("上一圈比最佳慢多少", "上圈和个人最快差几秒", "刚才那圈比PB快吗", "我离最佳圈速差多少"),
    "vs_prev": ("上一圈比上上圈快多少", "我刚跑的圈和前一圈比", "上圈和再上一圈相差几秒", "上上圈比上圈慢了多少"),
    "avg3": ("近三圈平均圈速", "我最近3圈平均多少", "三圈平均用时", "过去三圈的圈时均值"),
    "avg5": ("近五圈平均圈速", "我最近5圈平均多少", "五圈平均用时", "过去五圈的圈时均值"),
    "lap_trend": ("我最近圈速在变快吗", "这几圈节奏有没有变慢", "近三圈圈速趋势", "我这几圈是快了还是慢了"),
    "clarify": ("谁更快", "我快了多少", "平均圈速多少", "前车怎么样", "后车什么情况"),
    "other": ("比赛还剩多少圈", "我现在排第几", "路面干了吗", "轮胎还行吗", "比赛还有多久"),
}
# 两侧、两种语序使用成对问句。同词异序不合并，避免把比较方向提前交给规则。
for side, car in race_intent.SIDES.items():
    REFERENCES.update({
        f"{side}_gap": (f"{car}离我多远", f"我和{car}差几秒", f"报一下{car}间隔", f"{car}的秒差是多少"),
        f"{side}_trend": (f"{car}差距在缩小吗", f"和{car}的距离拉大了吗", f"{car}越来越近了吗", f"{car}差距变化"),
        f"{side}_last": (f"{car}上一圈多少", f"{car}的圈速", f"{car}刚才那圈几秒", f"报一下{car}上圈用时"),
        f"{side}_best": (f"{car}最佳圈速多少", f"{car}最快一圈", f"{car}的PB", f"{car}最好单圈成绩"),
        f"{side}_vs_me": (f"{car}比我快多少", f"上圈{car}比我慢几秒", f"{car}和我谁更快", f"{car}和我的圈速差多少"),
        f"me_vs_{side}": (f"我比{car}快多少", f"上圈我比{car}慢几秒", f"我和{car}谁更快", f"我和{car}的圈速差多少"),
    })


def _side(label):
    return next((side for side in race_intent.SIDES if side in label.split("_")), None)


def _reversed(label):
    if "_vs_" not in label:
        return None
    left, right = label.split("_vs_")
    return f"{right}_vs_{left}"


def direction_metrics(decisions):
    """统计最终意图的主客颠倒和前后车误判。另列阈值过滤前的错向和近似平分。"""
    comparisons = [(expected, pred, top) for expected, pred, top in decisions
                   if "_vs_" in expected]
    neighbors = [(expected, pred) for expected, pred, _ in decisions if _side(expected)]
    retrieved = [(expected, top) for expected, _, top in comparisons if top is not None]
    return {
        "direction_cases": len(comparisons),
        "direction_correct": sum(pred == expected for expected, pred, _ in comparisons),
        "direction_swaps": sum(pred == _reversed(expected) for expected, pred, _ in comparisons),
        "neighbor_cases": len(neighbors),
        "neighbor_swaps": sum(_side(pred) not in (None, _side(expected)) for expected, pred in neighbors),
        "raw_direction_cases": len(retrieved),
        "raw_direction_swaps": sum(top[2] > 1e-6 and top[0] == _reversed(expected)
                                   for expected, top in retrieved),
        "raw_direction_ties": sum(top[2] <= 1e-6 for _, top in retrieved),
    }


BENCH = IntentBench(REFERENCES, candidate=race_intent.candidate, match=race_intent.match,
                    diagnostics=direction_metrics)


def main():
    parts = ("dev", "eval", "holdout", "blind", "verify")
    BENCH.run(__doc__, [FIXTURES / f"race_{part}.tsv" for part in parts])


if __name__ == "__main__":
    main()
