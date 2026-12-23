"""分流测试只用已隔离的模拟遥测和假模型。禁用真实网络、改车及声卡。"""
from dataclasses import replace
import io
import json
from pathlib import Path
import time
from unittest.mock import Mock, patch

import pytest

from src import config, qa_confidence as routing
from src.engine import Assistant, LOW_CONFIDENCE_TEXT
from src.query_class import QueryKind
from src.voice_app import _followup_after_rule
from tools.catalog_bench import sample
from tools.routing_bench import choose, evaluate, main, stats, unique


@pytest.fixture
def build(tmp_path, monkeypatch):
    assistants = []

    def forbidden(*args, **kwargs):
        raise AssertionError("不允许连接网络、改车或使用声卡")

    for path in ("socket.socket.connect", "src.car_control.CarController.apply",
                 "src.player.Player.play_stream", "src.player.Player.play_bytes"):
        monkeypatch.setattr(path, forbidden)

    def start(*, enabled=True, tts="off", **values):
        ai = dict(enabled=enabled, base_url="http://localhost.invalid", api_key="test",
                  model="fake", tts={"adapter": tts, "local_voice": "naiwa"})
        ai.update(values)
        cfg = config.compose({"ai": ai, "telemetry": {"provider": "sim"},
                              "playback": {"enabled": False}, "car_control": {"enabled": False},
                              "proactive_radio": {"enabled": False}},
                             tmp_path / "dev.yaml", read_env=False)
        cfg["_root"] = str(tmp_path)
        # 配置加载器会清除内联密钥，在隔离实例内补回假配置。
        cfg["ai"].update(ai)
        a = Assistant(cfg, no_play=True, force_sim=True, out=io.StringIO())
        assistants.append(a)
        a.snapshot = sample
        a._log = Mock()
        return a

    yield start
    for a in assistants:
        a.close()


@pytest.mark.parametrize("source", ["voice", "keyboard"])
def test_boundary_and_transfer_of_only_original_question(build, source):
    a = build()
    q = "播一下水温"
    with patch.object(routing, "THRESHOLD", 70), patch.object(routing, "propose") as proposal:
        proposal.return_value = routing.Proposal("car_water_temp", 70, "similarity")
        assert a.explain(q)["route"] == "local_info"
        assert a.ask(q, source=source)["intent"] == "car_water_temp"
        proposal.return_value = routing.Proposal("car_oil_temp", 69, "similarity")
        with patch.object(a.ai, "_from_learn", side_effect=AssertionError("不能复用弱命中")), \
                patch.object(a.ai.client, "ask", return_value={"answer": "水温正常。", "data_used": [],
                                                             "refused": False}) as request:
            pre = a.explain(q)
            rec = a.ask(q, source=source)
            assert pre["route"] == "ai" and rec["layer"] == "ai_pending"
            assert rec["ai_eligible"] and "intent" not in rec and not rec.get("text")
            assert pre["local_confidence"] == rec["local_confidence"] == 69
            assert pre["local_threshold"] == rec["local_threshold"] == 70
            assert a._previous_local is None
            request.assert_not_called()
            done = _followup_after_rule(a, rec, q, source)
            assert done["layer"] == "ai_model", done
            assert done["local_confidence"] == 69 and done["ai_text"] == "水温正常。"
            request.assert_called_once()
            assert request.call_args.args[1] == q


@pytest.mark.parametrize("values", [dict(enabled=False), dict(api_key=""), dict(api_key="   "),
                                     dict(model=""), dict(base_url=""), dict(broken=True)])
def test_no_model_refuses_only_with_local_voice_even_with_cloud_settings(build, values):
    broken = values.get("broken")
    a = build(tts="openai", **({} if broken else values))
    if broken:
        a.ai.breaker.should_skip = Mock(return_value=True)
    a.player.enabled = True
    a.player.play_bytes = Mock()
    local = Mock(adapter="local", supports_streaming=False)
    local.local_status.return_value = {"ready": True, "model_dir": "local"}
    local.synth.return_value = b"offline"
    a.tts_preview = Mock(return_value=local)
    cloud = a.tts
    cloud.synth = Mock(side_effect=AssertionError("禁止云端"))
    q = "为什么我这几圈越来越慢"
    tr = a.explain(q)
    assert tr["route"] == "ai_unconfigured" and tr["ai_check"]["state"] == "miss"
    assert "本地" in tr["tts_check"]["label"] and tr["precheck"]["detail"] == LOW_CONFIDENCE_TEXT
    local.synth.assert_not_called()
    rec = a.ask(q, source="voice")
    assert rec["layer"] == tr["route"] and not rec["ai_eligible"] and not rec["ok"]
    assert rec["text"] == a.live["answer"] == LOW_CONFIDENCE_TEXT and rec["refusal_spoken"]
    assert a.tts is cloud
    a.tts_preview.assert_called_with("naiwa")
    local.synth.assert_called_once_with(LOW_CONFIDENCE_TEXT)
    a.player.play_bytes.assert_called_once_with(b"offline")
    cloud.synth.assert_not_called()


def test_voice_off_failed_or_disabled_never_falls_back_to_cloud(build):
    a = build(enabled=False, tts="local")
    a.tts.synth_stream = Mock(side_effect=RuntimeError("没有本地模型"))
    q = "按进站限速开完维修区要烧多少油"
    assert not a.ask(q)["refusal_spoken"]
    a.tts.synth_stream.assert_not_called()
    a.player.enabled = True
    assert not a.ask(q)["refusal_spoken"]
    a.tts.synth_stream.assert_called_once_with(LOW_CONFIDENCE_TEXT)
    assert a.live["answer"] == LOW_CONFIDENCE_TEXT
    b = build(enabled=False)
    b.player.enabled = True
    assert not b.ask(q)["refusal_spoken"]
    assert b.explain(q)["tts_check"]["state"] == "skip"


def test_actions_and_invalid_data_never_get_forwarded(build):
    a = build()
    with patch.object(routing, "propose", side_effect=AssertionError("硬边界必须先行")):
        for text in ("加十升油", "取消换胎", "罚时为什么给我", "前车领先我几圈", "报一下全部分段用时", ""):
            assert not a.ask(text, source="voice").get("ai_eligible")
            assert a.explain(text)["route"] not in ("ai", "ai_unconfigured")
    a.snapshot = lambda: replace(sample(), oil_temp=None)
    for q in ("油温多少", "左前胎温多少"):
        r = a.ask(q)
        assert r["local_status"] == "unavailable" and not r["ai_eligible"]
    capture = a.capture_context()
    capture["released_at"] = time.monotonic()-10
    rec = a.ask("我应该什么时候进站", source="voice", extra={"_capture": capture})
    assert not rec["ai_eligible"] and "过期" in rec["text"] and "_capture" not in rec


def test_switching_off_between_handoff_and_inference_is_local(build):
    a = build()
    q = "油还够吗"
    pending = a.ask(q)
    assert pending["layer"] == "ai_pending" and pending["local_match"] == "clarify"
    a.ai = None
    r = a.ask_ai(q, QueryKind.UNKNOWN, extra=pending)
    assert r["layer"] == "ai_unconfigured" and r["text"] == LOW_CONFIDENCE_TEXT


def test_scoring_does_not_equate_familiar_words_with_valid_context():
    assert routing.propose("这一圈跑了多久").accepted
    assert routing.propose("我的事故点累积到多少了").accepted
    for q in ("我还剩几个事故点", "事故点余额是多少", "我还能吃几个事故点",
              "我还有多少事故点能用", "还可以有多少事故分"):
        assert not routing.propose(q).accepted, q
    assert routing.propose("呃我现在刹车偏制多少").key == "car_brake_bias"
    for q in ("上一圈第一段用了几升油", "前车跟他前面那台现在相差几秒",
              "按进站限速开完维修区要烧多少油", "五分钟后前后车谁会离我更近",
              "我近十一圈最快用时几分几秒", "我上一次出站的时候还剩几升油"):
        assert not routing.propose(q).accepted, q


def test_choice_requires_specificity_and_includes_equal_scores():
    cases = [("car_speed", "车速多少"), ("car_speed", "车速多少？"), ("other", "某句话")]
    assert list(unique(cases, {"某句话"})) == cases[:1]
    rows = [dict(score=60, expected="x", candidate="x"), dict(score=58, expected="other", candidate="x")]
    assert choose(rows)[0]["threshold"] == 60
    assert stats(rows, 58)["false_accept"] == 1
    with pytest.raises(ValueError):
        choose(rows[1:])
    tested = evaluate([("car_speed", "车速多少"), ("other", "帮我关发动机")])
    assert stats(tested, routing.THRESHOLD)["correct"] == 1
    assert not tested[1]["candidate"]


def test_prefix_preserves_entire_catalog_match():
    for text, key in (("工程师，报一下赛道的弯道数量", "session_turns"),
                      ("领航员，查一下一圈的耗油量", "fuel_burn")):
        hit = routing.propose(text)
        assert (hit.key, hit.method, hit.score) == (key, "catalog", 100)


def test_threshold_sweep_and_separate_regression(tmp_path, monkeypatch):
    path = tmp_path / "routing.json"
    questions = Path(__file__).parent / "fixtures" / "routing_verify.tsv"
    monkeypatch.setattr("sys.argv", ["routing_bench", "--out", str(path), "--holdout", str(questions)])
    main()
    report = json.loads(path.read_text(encoding="utf8"))
    assert report["pick"]["threshold"] == routing.THRESHOLD
    assert report["pick"]["false_accept"] == 0
    assert report["pick"]["correct"] >= 446
    assert report["novel"]["size"] == 260
    assert report["novel"]["wrong"] == 0
    assert report["novel"]["correct"] >= 156
