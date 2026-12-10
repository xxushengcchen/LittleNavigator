from unittest.mock import patch

import pytest

from src import answer_checks, race_context
from src.ai_pipeline import AiPipeline
from src.config import compose
from src.query_class import QueryKind
from src.telemetry import Snapshot


@pytest.mark.parametrize(("wetness", "declared", "answer", "rejected"), [
    (1, False, "湿地，路面湿滑。", True),
    (1, None, "赛道有积水，建议换雨胎。", True),
    (1, False, "赛道偏湿。", True),
    (1, False, "干地，没有积水，不建议换雨胎。", False),
    (1, False, "如果赛道湿滑，再确认赛道状况。", False),
    (4, False, "现在是干地。", True),
    (2, True, "路面全干。", True),
    (1, True, "不是干地，赛道湿滑。", False),
    (3, False, "赛道微湿。", False),
])
def test_wetness_semantics(wetness, declared, answer, rejected):
    ctx = {"now": {"track_wetness": wetness, "declared_wet": declared}}
    assert bool(answer_checks.check_track_wetness(answer, ctx)) is rejected


def test_dry_snapshot_maps_to_chinese_and_never_presents_enum_as_percent():
    frame = Snapshot(connected=True, track_wetness=1, declared_wet=False)
    ctx = race_context.build(frame, [], QueryKind.UNKNOWN, "赛道干湿？")
    assert ctx["now"]["track_wetness_label"] == "干地"
    assert answer_checks.check_data(["track_wetness_label"], ctx) is None
    assert answer_checks.check_numbers("湿度1%", ctx, "") is not None


def test_previous_wrong_track_answer_never_reaches_tts():
    frame = Snapshot(connected=True, track_wetness=1, track_temp=38.9, air_temp=25.6)
    cfg = compose({"ai": {"enabled": True, "base_url": "https://api.example", "model": "fixture"}})
    cfg["ai"]["api_key"] = "test-key"
    p = AiPipeline(cfg)
    with patch.object(p.client, "ask", return_value={"answer": "湿地，气温25.6度，路面38.9度。",
                                                     "data_used": ["track_wetness_label"]}), \
         patch.object(p, "_maybe_speak") as speak:
        result = p.handle("路面温度现在是干地还是湿地？", frame, QueryKind.UNKNOWN, [])
    assert not result.ok
    assert result.checks["content"] == "fail"
    speak.assert_not_called()
