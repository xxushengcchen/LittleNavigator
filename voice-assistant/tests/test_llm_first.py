"""主动问答、配置热切换和异常响应。只用临时配置、模拟遥测与假模型。"""
from dataclasses import replace
import io
import json
import secrets
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import pytest

from app.server import Handler, Service
from src import config, http_transport, llm_engine
from src.llm_engine import LlmError
from src.voice_app import _followup_after_rule
from tools.catalog_bench import sample


@pytest.fixture
def service(tmp_path, monkeypatch):
    for key in ("LITTLE_NAVIGATOR_AI_KEY", "LITTLE_NAVIGATOR_TTS_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("socket.socket.connect", Mock(side_effect=AssertionError("禁止外部请求")))
    source = tmp_path / "config.yaml"
    source.write_text("playback: {enabled: false}\nproactive_radio: {enabled: false}\n"
                      "ai: {tts: {adapter: 'off'}}\n", encoding="utf-8")
    svc = Service(str(source), sim=True)
    svc.asst.snapshot = sample
    try:
        assert not svc.asst.ai_config_view()["llm_first"]
        svc.configure({"ai": {"enabled": True, "llm_first": True, "provider": "custom",
                              "base_url": "https://example.invalid/v1", "api_key": "fixture-key",
                              "model": "test-model"}})
        yield svc
    finally:
        svc.close()


def test_mode_is_saved_but_never_implicitly_enables_ai(service):
    cfg = config.load(service.cfg_path)
    assert cfg["ai"]["llm_first"] and service.state()["config"]["ai"]["llm_first"]
    with pytest.raises(ValueError, match="llm_first"):
        service.configure({"ai": {"llm_first": "true"}})
    service.configure({"ai": {"enabled": False}})
    assert service.ask("还剩多少油", play=True)["playback"]["layer"] == "local_fuel"
    assert service.asst.ai is None
    service.configure({"ai": {"enabled": True, "llm_first": False}})
    with patch.object(service.asst.ai.client, "ask") as request:
        assert service.ask("还剩多少油", play=True)["playback"]["layer"] == "local_fuel"
        request.assert_not_called()


@pytest.mark.parametrize("source", ["voice", "keyboard"])
def test_known_questions_call_model_once_bypass_learn_and_never_call_from_preview(service, source):
    a = service.asst
    q = "还剩多少油"
    a.ai._from_learn = Mock(side_effect=AssertionError("禁止复用旧答案"))
    with patch.object(a.ai.client, "ask", return_value={"answer": "还剩18.4升油。", "data_used": ["fuel_level"]}) as request:
        assert service.ask(q, play=False)["route"] == "ai"
        request.assert_not_called()
        if source == "voice":
            result = _followup_after_rule(a, a.ask(q, source=source), q, source)
        else:
            result = service.ask(q, play=True)["playback"]
        assert result["layer"] == "ai_model" and result["ok"]
        assert "reason" not in result and not result.get("ai_fallback")
        request.assert_called_once()
        assert request.call_args.args[1] == q
        a.ai._from_learn.assert_not_called()


def test_failures_recompute_reading_never_publish_rejected_answer(service):
    def failure(*_args):
        service.asst.snapshot = lambda: replace(sample(), fuel_level=13.7)
        return {"answer": "还剩999升油", "data_used": ["fuel_level"]}

    with patch.object(service.asst.ai.client, "ask", side_effect=failure):
        rec = service.ask("还剩多少油", play=True)["playback"]
    assert rec["ok"] and rec["ai_fallback"] and rec["layer"] == "local_fuel"
    assert "校验" in rec["reason"] and "13.7" in rec["text"]
    assert rec["text"] == service.asst.live["answer"]
    assert "999" not in rec["text"] and "ai_text" not in rec


def test_no_guessing_after_missing_data_boundary_or_expiry(service):
    a = service.asst
    with patch.object(a.ai.client, "ask") as request:
        for q in ("加十升油", "取消换胎", "前车领先我几圈", "报一下全部分段用时", "为什么给我黑旗"):
            assert service.ask(q, play=True)["playback"]["layer"] in ("car_control", "safety", "segment_full_split")
        meta = a.capture_context()
        meta["released_at"] = time.monotonic() - 10
        assert not a.ask("还剩多少油", source="voice", extra={"_capture": meta})["ai_eligible"]
        a.snapshot = lambda: replace(sample(), fuel_level=None)
        assert not a.ask("还剩多少油")["ai_eligible"]
        request.assert_not_called()


def test_followup_uses_only_same_channel_and_updates_target(service):
    a = service.asst
    with patch.object(a.ai.client, "ask", return_value={"answer": "收到。"}) as request:
        assert service.ask("气温多少", play=True)["playback"]["ok"]
        q = "那地温呢"
        assert service.ask(q, play=True)["playback"]["local_match"] == "follow_up"
        assert request.call_args.args[1].startswith(q) and "追问" in request.call_args.args[1]
        assert a.ask("那气温呢", source="voice")["local_match"] != "follow_up"


def test_switching_providers_after_precheck_does_not_forward_a_pending_question(service):
    a = service.asst
    q = "还剩多少油"
    pending = a.ask(q)
    service.configure({"ai": {"provider": "other", "api_key": "new-fixture"}})
    with patch.object(a.ai.client, "ask") as request:
        rec = _followup_after_rule(a, pending, q, "keyboard")
        assert rec["cancelled"] and not rec.get("ai_fallback")
        request.assert_not_called()


def test_hot_switch_interrupts_inflight_request_without_late_audio_or_fallback(service):
    started = threading.Event()
    result = {}

    def wait_cancel(*_args, cancelled, **_kwargs):
        started.set()
        deadline = time.monotonic() + 1.5
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(.005)
        if cancelled():
            raise http_transport.Cancelled
        raise AssertionError("配置切换未中止请求")

    with patch.object(http_transport, "fetch_bytes", side_effect=wait_cancel):
        thread = threading.Thread(target=lambda: result.update(service.ask("还剩多少油", play=True)))
        thread.start()
        assert started.wait(.8)
        assert service.ai_test()["ok"] is False
        service.configure({"ai": {"enabled": False}})
        thread.join(.8)
        assert not thread.is_alive()
    assert result["playback"]["cancelled"] and not result["playback"].get("ai_fallback")
    assert not service.asst.live["answer"]


def test_failure_paths_without_a_local_match_do_not_leak_or_stick(service):
    with patch.object(service.asst.ai.client, "ask", side_effect=RuntimeError("fixture-key")):
        result = service.ask("我上一圈为什么慢了", play=True)["playback"]
    assert result["layer"] == "ai_error"
    assert service.asst.live["state"] == "answer" and service.asst.live["answer"] == result["text"]
    assert "暂时答不了" in result["text"]
    assert "fixture-key" not in json.dumps(service.state()) + str(service.log.tail())


@pytest.mark.parametrize("payload", [
    b'{"error": "fixture-key"}', b"<html>fixture-key</html>", b"[" * 1200 + b"]" * 1200,
    b'{"choices":[{"message":{"content":null}}]}',
    b'{"choices":[{"message":{"content":"\\ud800"}}]}',
    b'{"choices":[{"message":{"content":"ok"}}],"usage":NaN}',
])
def test_malformed_responses_never_break_state_or_echo_service_data(service, payload):
    with patch.object(http_transport, "fetch_bytes", return_value=payload):
        probe = service.ai_test()
        assert not probe["ok"] and "fixture-key" not in str(probe)
        result = service.ask("还剩多少油", play=True)["playback"]
        assert result["ai_fallback"] and result["ok"], result
        public = json.dumps(service.state(), ensure_ascii=False, allow_nan=False).encode("utf8")
        assert b"fixture-key" not in public


def test_model_picker_is_bounded_and_never_displays_an_echoed_credential(service):
    data = ["fixture-key", "ok\nbad", "x" * 300, {"id": "ok", "owned_by": "fixture-key"}]
    data.extend(f"model-{i}" for i in range(5000))
    with patch.object(llm_engine, "_get_json", return_value=data):
        models = service.ai_models()["models"]
    assert len(models) == llm_engine.MAX_MODEL_CHOICES
    assert models[0] == {"id": "ok"}
    assert "fixture-key" not in str(models)


def test_real_transport_404_falls_back_to_versioned_path():
    missing = http_transport.HttpFailure(404, "missing")
    with patch.object(http_transport, "fetch_bytes", side_effect=[missing, b'["model"]']) as wire:
        assert llm_engine.list_models("http://localhost.invalid", "fixture-key")["ok"]
        assert wire.call_args.args[1].endswith("/v1/models")


@pytest.mark.parametrize("kind", ["userinfo", "api_key", "X-API-Key", "encoded", "fragment", "path"])
def test_credential_in_service_url_never_saved_displayed_or_requested(service, kind):
    marker = secrets.token_hex(12)
    base = "https://demo.invalid/v1"
    address = {
        "userinfo": base.replace("demo.invalid", f"user:{marker}@demo.invalid"),
        "api_key": base + "?" + urlencode({"api_key": marker}),
        "X-API-Key": base + "?" + urlencode({"version": 2026, "X-API-Key": marker}),
        "encoded": base + "?access%5Ftoken=" + marker,
        "fragment": base + "#secret=" + marker,
        "path": base + "/sk-" + marker + "/v1",
    }[kind]
    local = Path(service.cfg["_local_path"])
    before = local.read_bytes()
    for change in ({"base_url": address}, {"tts": {"base_url": address}}):
        with pytest.raises(ValueError, match="API Key") as error:
            service.configure({"ai": change})
        assert marker not in str(error.value)
        assert local.read_bytes() == before
    # 模拟旧版已有配置。保留本机编辑能力，测试连接和拉取都必须在联网前拒绝。
    service.cfg["ai"]["base_url"] = service.cfg["ai"]["tts"]["base_url"] = address
    service.asst.ai.client.base_url = address
    assert marker not in json.dumps(service.state())
    with patch.object(http_transport, "_take_slot") as gate:
        for answer in (service.ai_test(), service.ai_models()):
            assert not answer["ok"] and "API Key" in answer["error"]
            assert marker not in str(answer)
        gate.assert_not_called()


def test_normal_addresses_and_utf8_are_preserved(service):
    for address in ("https://demo.invalid/v1", "http://127.0.0.1:1234/v1",
                    "https://demo.invalid/path?api-version=2026"):
        service.configure({"ai": {"base_url": address, "model": "测试模型🏁"}})
        view = service.state()["config"]["ai"]
        assert view["base_url"] == address and view["model"] == "测试模型🏁"


@pytest.mark.parametrize("value", [r'"\ud800"', "NaN", "1e999"])
def test_non_serializable_post_rejected_before_commit(value):
    data = ('{"patch":{"ai":{"model":' + value + '}}}').encode()
    request = SimpleNamespace(rfile=io.BytesIO(data), headers={"Content-Length": str(len(data))})
    with pytest.raises(ValueError, match="无效 JSON"):
        Handler._body(request)


def test_legacy_broken_unicode_does_not_block_state_polling():
    handler = Mock(wfile=io.BytesIO())
    Handler._json(handler, {"model": "旧值\ud800"})
    assert json.loads(handler.wfile.getvalue()) == {"model": "旧值?"}


def test_payload_must_be_small_well_formed_and_credential_free():
    client = llm_engine.LlmClient("https://example.invalid", "fixture-key", "fixture")
    for content in ('{"answer":"fixture-key"}', '{"answer":"\\ud800"}', '{"answer":NaN}', "a" * 17000):
        with patch.object(llm_engine, "_post_json", return_value={"choices": [{"message": {"content": content}}]}):
            with pytest.raises(LlmError) as error:
                client.ask({}, "test")
            assert "fixture-key" not in str(error.value)


def _run(service, q, source):
    if source == "keyboard":
        return service.ask(q, play=True)["playback"]
    a = service.asst
    pending = a.ask(q, source="voice", extra={"_capture": a.capture_context()})
    service.last_ask = pending
    return service._maybe_ai(pending, q, source="voice")


@pytest.mark.parametrize("mode", ["missing_key", "breaker", "refusal", "rate_limit"])
def test_voice_and_keyboard_have_same_fallback_for_single_and_paired_readings(service, mode):
    if mode == "missing_key":
        service.configure({"ai": {"api_key": ""}})
    elif mode == "breaker":
        for _ in range(3):
            service.asst.ai.breaker.record(3000, timed_out=True)
    elif mode == "rate_limit":
        service.configure({"ai": {"rate_limit_per_min": 0}})
    with patch.object(llm_engine.LlmClient, "ask", return_value={"refused": True}) as request:
        for q in ("还剩多少油", "还剩多少油还能跑几圈", "水温和油温多少"):
            outcomes = [_run(service, q, src) for src in ("voice", "keyboard")]
            for result in outcomes:
                assert result["ok"] and result["ai_fallback"] and result["reason"]
                assert result["layer"].startswith("local_") and "ai_text" not in result
                if q != "还剩多少油":
                    assert result["intent"].startswith("both_")
            assert outcomes[0]["text"] == outcomes[1]["text"]
        assert request.call_count == (6 if mode == "refusal" else 0)
        for src in ("voice", "keyboard"):
            result = _run(service, "我为什么慢了", src)
            assert not result["ok"] and "暂时答不了" in result["text"]


@pytest.mark.parametrize("q", [
    "加十升油，赛道温度是多少？", "加十升油赛道温度是多少", "还剩几次快修，帮我勾选快修",
    "快修，顺便报一下油量", "这圈快吗进站换右后胎", "换胎然后加十升油", "我为什么慢了，换四条胎",
    "还剩几圈？进站加二十升", "不要加油，取消换胎",
])
def test_question_mixed_with_pit_request_is_refused_without_model_or_vehicle_write(service, q):
    with patch.object(service.asst.ai.client, "ask") as request, patch.object(service.asst.car, "apply") as apply:
        preview = service.ask(q, play=False)
        assert preview["route"] == "car_control" and not preview["can_execute"]
        for source in ("keyboard", "voice"):
            result = _run(service, q, source)
            assert not result["ok"] and result["cc_action"]["kind"] == "unsupported"
        request.assert_not_called()
        apply.assert_not_called()


def test_unrelated_pair_is_never_downgraded_to_partial_or_wrong_facts(service):
    with patch.object(service.asst.ai.client, "ask", return_value={"refused": True}) as request:
        for source in ("voice", "keyboard"):
            result = _run(service, "前车第几，后车离我多远", source)
            assert not result["ok"] and not result.get("ai_fallback")
            assert "暂时答不了" in result["text"]
        assert request.call_count == 2
