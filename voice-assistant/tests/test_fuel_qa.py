"""燃油意图、实时数据、服务路由和离线评测的独立回归。"""
import json
import time
from unittest.mock import Mock, patch

import numpy as np
import pytest

from app.server import Service
from src import fuel_qa
from src.telemetry import Snapshot
from tools import fuel_bench


def frame(**fields):
    base = dict(connected=True, session_type="race", total_laps=20, fuel_level=12.,
                fuel_per_lap=2., laps_remain=5, source="irsdk", lap=16, lap_completed=15,
                car_idx=0, car_lap_dist=[0.])
    return Snapshot(**{**base, **fields})


@pytest.mark.parametrize("question,intent", [
    ("还剩多少油", "level"), ("剩餘燃油量是多少升？", "level"), ("剩余有量多少", "level"),
    ("每圈油耗多少", "burn"), ("一圈烧几升", "burn"), ("美圈油耗多少", "burn"),
    ("这箱油还能跑几圈", "range"), ("这香油还能跑几圈", "range"),
    ("按现在的油耗还能撑几圈", "range"),
    ("按现在的油耗能跑到终点吗", "finish"), ("油还够跑完吗", "finish"),
    ("油够完赛吗", "finish"), ("需要省油吗", "save"), ("我是不是得省油了", "save"),
    ("油还够吗", "clarify"), ("油到底够不够", "clarify"), ("还能跑几圈", "clarify"),
])
def test_match(question, intent):
    assert fuel_qa.match(question) == intent


@pytest.mark.parametrize("q", [
    "给我加十升油", "取消加油", "这圈进站", "这圈别进站", "这圈要不要进站", "应该补油吗",
    "进站加油设了几升", "油温多少", "油压多少", "机油够吗", "油门开度多少", "刹车油还剩几升",
    "一小时烧多少油", "油还能跑多久", "油箱容量多少", "油箱还有多少空间", "油还剩多少公斤",
    "油量剩多少加仑", "还有多少升力", "后车油量多少", "前车比我一圈省多少油", "现在瞬时油耗多少",
    "我刚刚那圈比前一圈多烧了多少油", "油量和油耗多少", "油还剩多少升还能跑几圈",
    "油还够跑三圈吗", "不用提醒我省油了", "别报油量", "不要说我还剩多少油", "不省油能完赛吗",
    "比赛还剩多少圈", "刚才那个弯为什么慢了", "油箱还有多少％", "一圈多少秒",
    "电池续航还有多少圈", "刹车液还剩几升", "前一辆车还有多少油", "黄旗时每圈油耗是多少",
    "比赛初始油量多少", "这箱油够跑完这个赛段吗", "按排位赛的油耗能坚持到终点吗",
])
def test_no_wrong_query_or_commands(q):
    assert fuel_qa.match(q) is None


@pytest.mark.parametrize("fields", [
    {"connected": False}, {"t": time.time() - 4}, {"t": float("nan")},
    {"in_garage": True}, {"is_on_track": False}, {"on_track_player": False},
    {"fuel_level": -1}, {"fuel_level": True}, {"fuel_level": None}, {"fuel_level": float("inf")},
])
def test_missing_or_stale_fields(fields):
    result = fuel_qa.answer("finish", frame(**fields))
    assert result.status == "unavailable"
    assert "够完赛" not in result.text


@pytest.mark.parametrize("burn", [None, 0, -1, True, .01, 20, float("nan"), float("inf")])
def test_no_valid_laps(burn):
    s = frame(fuel_per_lap=burn, laps_of_fuel=999)
    assert "12 升" in fuel_qa.answer("level", s).text
    for intent in ("burn", "range", "finish", "save"):
        result = fuel_qa.answer(intent, s)
        assert result.status == "unavailable" and "有效单圈油耗" in result.text


@pytest.mark.parametrize("fields", [
    {"session_type": "practice"}, {"session_type": "unknown"}, {"total_laps": None},
    {"laps_remain": None}, {"laps_remain": 0}, {"laps_remain": True}, {"laps_remain": -1},
    {"laps_remain": 32767}, {"laps_remain": 21}, {"laps_remain": 4.5},
    {"session_state": 5}, {"session_flags": 1},
])
def test_no_race_distance_still_answers_range(fields):
    s = frame(**fields)
    assert "6 圈" in fuel_qa.answer("range", s).text
    for intent in ("finish", "save"):
        result = fuel_qa.answer(intent, s)
        assert result.status == "unavailable" and "剩余圈数" in result.text
        assert "够完赛" not in result.text


def test_last_lap_requires_consistent_player_progress():
    s = frame(lap=20, lap_completed=19, laps_remain=1, fuel_level=1.2, fuel_per_lap=2.4,
              car_idx=1, car_lap_dist=[.05, .9])
    assert "刚够完赛" in fuel_qa.answer("finish", s).text
    s.car_lap_dist = [0, .1]
    assert "不够完赛" in fuel_qa.answer("finish", s).text
    s.car_lap_dist = None
    assert fuel_qa.answer("finish", s).status == "unavailable"
    s.car_lap_dist = [0, .9]
    s.lap_completed = 18
    assert fuel_qa.answer("save", s).status == "unavailable"


def test_unrounded_reserve_and_empty_tank():
    def reply(fuel, intent="finish"):
        return fuel_qa.answer(intent, frame(fuel_level=fuel, laps_of_fuel=100.)).text

    assert "0 升" in reply(0, "level")
    assert "不足 0.1" in reply(.02, "level")
    assert "不到 0.1" in reply(.02, "range")
    assert "不够完赛" in reply(9.99)  # 展示为 5 圈，但仍有缺口
    assert "余量不足半圈" in reply(10)
    assert "建议省油" in reply(10.99, "save")
    assert "不用额外省油" in reply(11, "save")
    assert "每圈约用 2 升" in reply(12, "burn")


@pytest.fixture
def service(tmp_path, monkeypatch):
    for name in ("LITTLE_NAVIGATOR_AI_KEY", "LITTLE_NAVIGATOR_TTS_KEY"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "config.yaml"
    path.write_text("ai: {enabled: false, tts: {adapter: 'off'}}\n"
                    "playback: {enabled: false}\nproactive_radio: {enabled: false}\n"
                    "car_control: {enabled: false}\n",
                    encoding="utf-8")
    svc = Service(cfg_path=str(path), sim=True)
    try:
        yield svc
    finally:
        svc.close()


def test_service_previews_silently_then_rechecks_and_speaks(service):
    a = service.asst
    assert a.ai is None
    a.snapshot = Mock(return_value=frame())
    a.ask_ai = Mock(side_effect=AssertionError("不应转交 AI"))
    with patch.object(a, "_speak_text") as speak, patch.object(a.car, "apply") as write:
        q = "还剩多少油"
        preview = service.ask(q, play=False)
        assert preview["route"] == "local_fuel" and preview["ai_check"]["state"] == "skip"
        assert "12 升" in preview["precheck"]["detail"]
        speak.assert_not_called()
        assert not a.history
        a.snapshot.return_value = frame(fuel_level=7.2)
        rec = service.ask(q, play=True)["playback"]
        assert rec["ok"] and "7.2 升" in rec["text"]
        assert rec["layer"] == "local_fuel" and rec["intent"] == "fuel_level"
        speak.assert_called_once_with(rec["text"])
        write.assert_not_called()
        a.ask_ai.assert_not_called()
        assert service.stats()["layers"] == {"local_fuel": 1}
        assert json.loads(a.qa_log.read_text(encoding="utf-8"))["text"] == rec["text"]


def test_fuel_is_local_even_with_ai_and_voice(service):
    a = service.asst
    a.ai = Mock()
    a.snapshot = Mock(return_value=frame())
    with patch.object(a.car, "apply") as write:
        for q in ("油还够跑完吗", "油耗多少", "要不要省油", "这箱油够跑几圈"):
            rec = a.ask(q, source="voice")
            assert rec["ok"] and rec["ai_eligible"] is False and rec["layer"] == "local_fuel"
            assert a.live["answer"] == rec["text"]
        a.snapshot.return_value = frame(fuel_per_lap=None)
        assert a.ask("油还够跑完吗")["fuel_status"] == "unavailable"
        assert a.ask("油还够吗")["fuel_status"] == "clarify"
        assert a.ask("为什么给我黑旗，油还够吗")["layer"] == "safety"
        assert a.ask("进站要加油吗")["layer"] != "car_control"
        assert a.ask("加十升油")["layer"] == "car_control"
        a.ai.handle.assert_not_called()
        write.assert_not_called()
    a.ai = None


def test_old_voice_queries_cannot_read_new_session_values(service):
    a = service.asst
    a.snapshot = Mock(return_value=frame(session_id=(1, 0, 1)))
    for change in ({"session": (2, 0, 1)}, {"connection": 7},
                   {"released_at": time.monotonic() - 6}):
        capture = {**a.capture_context(), **change}
        rec = a.ask("剩多少油", source="voice", extra={"_capture": capture})
        assert rec["fuel_status"] == "unavailable" and "过期" in rec["text"]
        assert "_capture" not in rec


def test_bench_compares_distinct_intents_and_rejects_ambiguous_matches():
    def fake_encoder(texts):
        bank = np.zeros((len(texts), 2), dtype=np.float32)
        bank[:, 1] = 1
        if len(texts) == 1:
            bank[0] = [1, 0]
        else:
            bank[:2] = [1, 0]  # 两条最接近的代表句属于同一意图
            bank[4] = [.8, .6]
        return bank

    r = fuel_bench.Retriever(fake_encoder)
    top = r.top("还剩多少油")
    assert top[0] == "level" and top[2] == pytest.approx(.2)
    assert fuel_bench.select(top, (.9, .1)) == "level"
    assert fuel_bench.select(top, (.9, .21)) == "other"
    assert r.top("前车还剩多少油") is None


def test_bench_scores_wrong_positive_and_filters_duplicates(tmp_path):
    path = tmp_path / "samples.tsv"
    path.write_text("split\texpected\tquestion\ndev\tburn\t每圈用掉多少油\n"
                    "test\tburn\t每圈用掉多少油？\ntest\tlevel\t还剩多少油\n"
                    "test\tlevel\t油量还剩几升\ntest\tother\t剩余油量读数\n"
                    "test\tburn\t还剩几升油\ntest\tlevel\t还剩几升油\n", encoding="utf-8")
    data, skipped = fuel_bench.read_cases([path])
    assert skipped == {"duplicate": 1, "reference": 1, "conflict": 2}
    score = fuel_bench.evaluate(data["test"])
    assert score["wrong_direct"] == 1 and score["precision_pct"] == 50
    assert score["coverage_pct"] == 100 and score["retrieved"] == 0


def test_corpus_never_turns_questions_into_pit_actions():
    import csv
    from src import command_match

    # 独立核对命令。仅看 bench 的 other 分数无法发现把问题识别成改车的错误。
    actions = []
    for path in sorted(fuel_bench.FIXTURES.glob("fuel_*.tsv")):
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                q = row["question"]
                action = command_match.match(q)
                if action and action["kind"] != "unsupported":
                    actions.append((q, action["kind"]))
    assert actions == [("取消加油", "clear_fuel")]
