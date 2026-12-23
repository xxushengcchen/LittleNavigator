"""本地播报独立于屏显。比较方向、单位和小数各位都不能因断句而丢失。"""
import pytest

from src import fuel_qa, race_qa
from src.telemetry import Snapshot
from src.tts_engine import _split_local_tts_chunks, normalize_local_tts_text


@pytest.mark.parametrize("keep_en", [False, True])
@pytest.mark.parametrize("text,spoken", [
    ("前车上一圈跑了1分40.444秒。", "前车上一圈跑了一分四十秒四百四十四毫秒。"),
    ("后车上一圈跑了56.111秒。", "后车上一圈跑了五十六秒一百一十一毫秒。"),
    ("你上一圈跑了2分0.999秒。", "你上一圈跑了二分零秒九百九十九毫秒。"),
    ("你上一圈跑了1分32.246秒。", "你上一圈跑了一分三十二点二四六秒。"),
    ("前车上一圈跑了1分40.044秒。", "前车上一圈跑了一分四十点零四四秒。"),
    ("前车上一圈跑了1分40.000秒。", "前车上一圈跑了一分四十点零零零秒。"),
    ("前车上一圈跑了1分40.44秒。", "前车上一圈跑了一分四十点四四秒。"),
    ("按各自上一圈，你比前车快 11.199 秒。", "按各自上一圈，你比前车快了十一点一九九秒。"),
    ("按各自上一圈，后车比你慢 0.686 秒。", "按各自上一圈，后车比你慢了零点六八六秒。"),
    ("按各自上一圈，你和后车用时相同。", "按各自上一圈，你和后车用时相同。"),
    ("上一圈比上上圈慢 0.444 秒。", "上一圈比上上圈慢零点四四四秒。"),
    ("按当前油耗，还能跑不到 0.1 圈。", "按当前油耗，还能跑不到零点一圈。"),
    ("按当前油耗，还能跑约 18.3 圈。请进站。", "按当前油耗，还能跑约十八点三圈。请进站。"),
    ("进站加 4.444 升油。", "进站加四点四四四升油。"),
])
def test_racing_values_survive_local_normalization(text, spoken, keep_en):
    assert normalize_local_tts_text(text, keep_racing_english=keep_en) == spoken


def test_short_responses_have_one_synthesis_chunk_and_unchanged_display_text():
    snapshot = Snapshot(connected=True, car_idx=0, gap_ahead_idx=1, gap_ahead_s=2.0,
                        gap_ahead_trend=.1, fuel_level=18.3, fuel_per_lap=1.)
    cases = (
        (race_qa.answer("ahead_trend", snapshot),
         "按最近几秒的估计，前车在拉开差距。", "按最近几秒估算前车在拉开差距。"),
        (fuel_qa.answer("range", snapshot),
         "按当前油耗，还能跑约 18.3 圈。", "照现在的油耗大概还能跑十八点三圈。"),
    )
    for result, display, spoken in cases:
        assert result.text == display
        assert normalize_local_tts_text(result.text) == spoken
        assert len(_split_local_tts_chunks(spoken)) == 1
