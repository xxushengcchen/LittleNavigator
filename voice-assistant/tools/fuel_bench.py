"""离线燃油意图对照。只测文本路由，不调用大模型、游戏接口或语音服务。"""
from __future__ import annotations

from src import fuel_qa
from tools import intent_bench
from tools.intent_bench import FIXTURES, blocked, select

# 同一意图可有多个代表句，分差只比较不同意图。other/clarify 也参与竞争。
REFERENCES = {
    "level": ("还剩多少油", "油箱里还有几升", "报一下当前油量", "剩余燃油是多少升"),
    "burn": ("每圈油耗多少", "一圈烧几升油", "单圈油耗", "跑一圈平均用多少燃油"),
    "range": ("这箱油还能跑几圈", "剩下的油够几圈", "燃油续航圈数", "按现在的油耗还能撑多少圈"),
    "finish": ("油还够跑完吗", "这些油够不够完赛", "这箱油能撑到终点吗", "跑完比赛油够吗"),
    "save": ("需要省油吗", "我要不要省点油", "是不是该开始省油了", "为了完赛要节约燃油吗"),
    "clarify": ("油够不够", "燃油怎么样", "油呢", "这箱油还行吗"),
    "other": ("油温多少", "比赛还剩多少圈", "要不要进站加油", "油能跑多久"),
}


BENCH = intent_bench.IntentBench(REFERENCES, candidate=fuel_qa.candidate, match=fuel_qa.match)
DIRECT = BENCH.direct
read_cases = BENCH.read_cases
evaluate = BENCH.evaluate
calibrate = BENCH.calibrate


class Retriever(intent_bench.Retriever):
    def __init__(self, encode):
        super().__init__(encode, BENCH)


def main():
    parts = ("dev", "eval", "spoken", "boundary", "holdout")
    BENCH.run(__doc__, [FIXTURES / f"fuel_{part}.tsv" for part in parts])


if __name__ == "__main__":
    main()
