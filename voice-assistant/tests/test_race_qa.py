"""圈速、赛道邻车的只读问答，从语义到遥测数值和最终路由。"""
import csv
import io
import time
from unittest.mock import Mock, patch

import pytest

from app.server import Service
from src import command_match, race_intent, race_qa
from src.query_class import asks_lap_gap
from src.telemetry import DerivedTracker, SimTelemetry
from tools import race_bench


def sample(**changes):
    s = DerivedTracker().update(SimTelemetry().read())
    for key, value in changes.items():
        setattr(s, key, value)
    return s


@pytest.mark.parametrize("question,expected", [
    ("上上圈跟上圈比谁快", "vs_prev"), ("我上一圈跟它前头那圈比呢", "vs_prev"),
    ("刚跑完的这圈和上上圈比我慢了多少", "vs_prev"),
    ("剛剛完成的這一圈比上上圈快嗎", "vs_prev"),
    ("我刚才跑完的这圈跟个人最佳差几秒", "vs_best"),
    ("刚才我完成的这一圈比上上圈慢几秒", "vs_prev"),
    ("刚过线的这圈跑了几分几秒", "last"),
    ("我最近這兩個單圈差幾秒", "vs_prev"), ("最近三圈平均圈数多少", "avg3"),
    ("剛剛跑完那圈比個人最佳快嗎", "vs_best"), ("我的PB是多少", "best"),
    ("前车离我有多远", "ahead_gap"), ("前车在拉开差距吗", "ahead_trend"),
    ("我甩开后车几秒了", "behind_gap"), ("我在甩开后车吗", "behind_trend"),
    ("候车离我还有几秒", "behind_gap"), ("候车上一圈跑了几秒", "behind_last"),
    ("跟前面那台比，我上一圈差了几秒", "me_vs_ahead"), ("前车比我慢几秒", "ahead_vs_me"),
    ("我上一圈没跑过后车吗", "me_vs_behind"), ("后车跟我谁快", "behind_vs_me"),
    ("前车上圈圈速赢我没有", "ahead_vs_me"), ("我上一圈圈速落后后车多少", "me_vs_behind"),
    ("我上圈离自己最快圈差多少", "vs_best"), ("最近跑完的两圈差几秒", "vs_prev"),
    ("后车最近几秒是靠过来了还是掉下去了", "behind_trend"),
    ("那台车比我快几秒", "clarify"), ("谁更快", "clarify"), ("前车怎么样", "clarify"),
])
def test_word_order_and_transcription(question, expected):
    assert not asks_lap_gap(question)
    assert race_intent.match(question) == expected


@pytest.mark.parametrize("question", [
    "候车室还有几秒开放", "上上圈跑了多少", "上圈的油耗是多少", "我这圈预计跑多快",
    "前后车谁快", "前车和后车都离我多远", "前车上圈跟我的最佳差多少",
    "跟同组第一名差多少秒", "我离前车有多少米", "前车尾速多快", "我上圈掉了几名",
    "别告诉我前车的圈速", "后车近了就提醒我", "保存刚才那圈的回放", "上圈气温多少",
    "最近几圈后车差距在缩小吗", "最近三圈的平均时速多少", "我比前车慢在哪个弯",
    "前车和我还差几圈", "前车开了几圈", "上圈冲线的时候我跟前面差了多少秒", "进站换胎", "帮我加十升油",
    "这圈和上上圈比我慢了多少", "我正在跑的这圈比上上圈快吗", "我还没跑完的这一圈圈速多少",
    "刚跑这圈和上上圈比我慢了多少",
    "刚跑完的这圈和上上圈比油耗差多少", "刚跑完的这圈和上上圈比慢在哪个弯",
])
def test_no_unsupported_direct_read(question):
    assert race_intent.match(question) is None


def test_just_finished_lap_uses_signed_result_even_when_question_assumes_slower():
    intent = race_intent.match("刚跑完的这圈和上上圈比我慢了多少")
    assert race_qa.answer(intent, sample()).text == "上一圈比上上圈快 0.228 秒。"


@pytest.mark.parametrize("q", ["前车比我领先一圈吗", "我领先后面那辆一圈没有", "上圈差几圈", "圈差多少", "后车落后2圈吗"])
def test_lap_counts_do_not_fall_back_to_seconds(q):
    assert asks_lap_gap(q)


@pytest.mark.parametrize("intent,fragment", [
    ("last", "1分23.512秒"), ("best", "1分23.104秒"), ("vs_best", "比个人最佳慢 0.408 秒"),
    ("vs_prev", "比上上圈快 0.228 秒"), ("avg3", "1分23.721秒"), ("avg5", "1分23.900秒"),
    ("lap_trend", "连续变快"), ("ahead_gap", "估计是 2.7 秒"), ("behind_gap", "估计是 1.8 秒"),
    ("ahead_last", "1分23.200秒"), ("behind_last", "1分22.800秒"), ("ahead_best", "1分23.000秒"),
    ("behind_best", "1分22.500秒"), ("me_vs_ahead", "你比前车慢 0.312 秒"),
    ("ahead_vs_me", "前车比你快 0.312 秒"), ("me_vs_behind", "你比后车慢 0.712 秒"),
    ("behind_vs_me", "后车比你快 0.712 秒"),
])
def test_simulated_race_answers(intent, fragment):
    reply = race_qa.answer(intent, sample())
    assert reply.status == "answered" and fragment in reply.text


@pytest.mark.parametrize("side,car", race_intent.SIDES.items())
def test_both_directions_timing_reversal_and_millisecond_tie(side, car):
    s = sample()
    idx = getattr(s, f"gap_{side}_idx")
    s.car_last_laps[idx] = 84.012
    assert f"你比{car}快 0.5 秒" in race_qa.answer(f"me_vs_{side}", s).text
    assert f"{car}比你慢 0.5 秒" in race_qa.answer(f"{side}_vs_me", s).text
    s.car_last_laps[idx] = 83.5122
    assert "相同" in race_qa.answer(f"me_vs_{side}", s).text


@pytest.mark.parametrize("side,change,fragment", [
    ("ahead", -.04, "你在追近前车"), ("ahead", .04, "前车在拉开差距"),
    ("behind", -.04, "后车在追近你"), ("behind", .04, "你在甩开后车"),
    ("behind", .01, "基本没变"), ("ahead", -.01, "基本没变"),
])
def test_trend_direction(side, change, fragment):
    s = sample(**{f"gap_{side}_trend": change})
    assert fragment in race_qa.answer(f"{side}_trend", s).text


@pytest.mark.parametrize("a,b,fragment", [
    (83.1, 83.3, "变慢"), (83.51, 83.48, "持平"), (83.8, 83.2, "波动"),
])
def test_three_laps_must_agree_for_a_continuous_trend(a, b, fragment):
    s = sample(recent_lap_times=((9, a), (10, b), (11, 83.512)))
    assert fragment in race_qa.answer("lap_trend", s).text


@pytest.mark.parametrize("intent,changes", [
    ("last", {"lap_last": float("nan")}), ("last", {"lap_completed": 0}),
    ("last", {"lap_last": 82.1}), ("last", {"lap_completed": 12}),
    ("avg3", {"recent_lap_times": ((8, 80.), (10, 81.), (11, 83.512))}),
    ("vs_prev", {"recent_lap_times": ((10, None), (11, 83.512))}),
    ("avg5", {"recent_lap_times": ()}), ("best", {"lap_best": -1}),
    ("ahead_gap", {"gap_ahead_idx": 7}), ("ahead_gap", {"car_idx": None}),
    ("ahead_gap", {"pace_car_indices": {2}}), ("ahead_gap", {"car_surfaces": [3, 3, 1]}),
    ("ahead_gap", {"car_in_pits": [False, False, True]}), ("behind_gap", {"in_pit_stall": True}),
    ("ahead_trend", {"gap_ahead_trend": None}), ("behind_trend", {"gap_behind_trend": float("nan")}),
    ("behind_gap", {"gap_behind_s": float("inf")}), ("ahead_last", {"car_last_laps": [80.]}),
    ("ahead_best", {"car_best_laps": [0, 0, False]}), ("me_vs_behind", {"lap_last": None}),
    ("behind_vs_me", {"car_completed_laps": [12, 0]}), ("last", {"t": time.time() - 3}),
    ("lap_trend", {"connected": False}), ("behind_gap", {"in_garage": True}),
])
def test_no_guess_when_data_is_invalid(intent, changes):
    assert race_qa.answer(intent, sample(**changes)).status == "unavailable"


@pytest.fixture
def service(tmp_path, monkeypatch):
    for name in ("LITTLE_NAVIGATOR_AI_KEY", "LITTLE_NAVIGATOR_TTS_KEY"):
        monkeypatch.delenv(name, raising=False)
    cfg = tmp_path / "config.yaml"
    cfg.write_text("ai: {enabled: false, tts: {adapter: 'off'}}\n"
                   "playback: {enabled: false}\nproactive_radio: {enabled: false}\n"
                   "car_control: {enabled: false}\n", encoding="utf-8")
    svc = Service(cfg_path=str(cfg), sim=True)
    svc.asst.out = io.StringIO()
    svc.asst.snapshot = Mock(side_effect=sample)
    try:
        yield svc
    finally:
        svc.close()


def test_preview_rechecks_before_playback_and_old_captures_cannot_cross_sessions(service):
    a = service.asst
    q = "我比前车快多少"
    with patch.object(a, "_speak_text") as speak, patch.object(a.car, "apply") as write:
        info = service.ask(q, play=False)
        assert info["route"] == "local_neighbor" and info["ai_check"]["state"] == "skip"
        assert "慢 0.312" in info["precheck"]["detail"]
        speak.assert_not_called()
        updated = sample()
        updated.car_last_laps[updated.gap_ahead_idx] = 84.012
        a.snapshot = Mock(return_value=updated)
        rec = service.ask(q, play=True)["playback"]
        assert rec["ok"] and "快 0.5" in rec["text"]
        speak.assert_called_once_with(rec["text"])
        for change in ({"session": (18, 7, 1)}, {"connection": 88}, {"released_at": time.monotonic() - 6}):
            capture = {**a.capture_context(), **change}
            rec = a.ask(q, source="voice", extra={"_capture": capture})
            assert rec["local_status"] == "unavailable" and "过期" in rec["text"]
        write.assert_not_called()


def test_all_supported_intents_stay_local_with_ai_enabled(service):
    a = service.asst
    with patch.object(a, "ai") as ai, patch.object(a.car, "apply") as write:
        for intent in sorted(race_bench.BENCH.direct):
            for q in race_bench.REFERENCES[intent]:
                rec = a.ask(q, source="voice")
                assert rec["intent"] == intent and rec["ai_eligible"] is False, q
                assert rec["layer"] == ("local_lap" if intent in race_intent.LAP_LABELS else "local_neighbor")
                expected = "unavailable" if intent in ("ahead_trend", "behind_trend") else "answered"
                assert rec["local_status"] == expected
        assert a.ask("谁更快")["local_status"] == "clarify"
        assert a.ask("还剩多少油")["layer"] == "local_fuel"
        assert a.ask("前车领先我一圈吗")["layer"] == "safety"
        assert a.ask("为什么给我黑旗，前车离我多远")["layer"] == "safety"
        assert a.ask("加十升油")["layer"] == "car_control"
        ai.handle.assert_not_called()
        write.assert_not_called()


def test_corpus_does_not_trigger_operations_or_wrong_race_answers(service):
    """模拟语音入口逐题复核。包括重复项、操作、歧义题及不能由本地回答的题。"""
    a = service.asst
    a.snapshot = Mock(side_effect=lambda: sample(gap_ahead_trend=-.04, gap_behind_trend=.04))
    actions = []
    answered = set()
    with patch.object(a.car, "apply") as write:
        for path in sorted(race_bench.FIXTURES.glob("race_*.tsv")):
            with path.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f, delimiter="\t"):
                    q = row["question"]
                    action = command_match.match(q)
                    if action and action["kind"] != "unsupported":
                        actions.append((q, action["kind"]))
                    rec = a.ask(q, source="voice")
                    if rec["layer"] in ("local_lap", "local_neighbor") and rec["ok"]:
                        assert rec["intent"] == row["expected"], q
                        answered.add(rec["intent"])
        write.assert_not_called()
    assert actions == [("帮我换前胎", "tyre")]
    assert answered == race_bench.BENCH.direct
