"""Offline regression coverage for release audit settings, PTT and post-race workflows."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import socket
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
import pytest
import yaml

from app.server import Handler, Service, STATIC_DIR
from src import config
from src.ai_learn import LearnStore
from src.listener import PttListener


@pytest.fixture
def service(tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("Offline tests must not use a network or physical device")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr("src.listener.sd.InputStream", no_network)
    monkeypatch.setenv("LITTLE_NAVIGATOR_AI_KEY", "mock-model-key-a")
    monkeypatch.setenv("LITTLE_NAVIGATOR_TTS_KEY", "mock-voice-key-a")
    source = tmp_path / "config.yaml"
    source.write_text(yaml.safe_dump({
        "telemetry": {"provider": "sim"},
        "playback": {"enabled": False},
        "proactive_radio": {"enabled": False},
        "car_control": {"enabled": False},
        "ai": {"enabled": True, "provider": "custom",
               "base_url": "https://a.invalid/api", "model": "mock-model",
               "tts": {"adapter": "openai", "base_url": "https://a.invalid/voice"}},
    }), encoding="utf-8")
    svc = Service(str(source), sim=True)
    try:
        yield svc
    finally:
        svc.close()


@pytest.mark.parametrize("switch", [
    {"provider": "changed", "tts": {"adapter": "doubao"}},
    {"base_url": "https://b.invalid/api", "tts": {"base_url": "https://b.invalid/voice"}},
])
def test_environment_key_is_bound_across_reload_and_restart(service, switch):
    def keys(cfg):
        return cfg["ai"]["api_key"], cfg["ai"]["tts"]["api_key"]

    pair = keys(service.cfg)
    assert pair == ("mock-model-key-a", "mock-voice-key-a")
    for change in ({"ai": switch}, {"playback": {"volume": .25}},
                   {"ai": {"tts": {"radio_fx": True}}}, {"car_control": {"verify": False}}):
        assert service.configure(change)["ok"]
        assert keys(service.cfg) == ("", "")
        assert keys(config.load(service.cfg_path)) == ("", "")
        assert service.asst.ai.client is None
        assert not service.asst.tts.config["api_key"]
    replacement = ("mock-b", "mock-b-voice")
    assert service.configure({"ai": {"api_key": replacement[0],
                                     "tts": {"api_key": replacement[1]}}})["ok"]
    service.configure({"ui": {"theme": "dark"}})
    assert keys(service.cfg) == replacement
    restored_ai = replacement[0] if config.windows_credentials.SUPPORTED else ""
    assert keys(config.load(service.cfg_path)) == (restored_ai, "")
    saved = Path(service.cfg["_local_path"]).read_text(encoding="utf-8")
    assert all(secret not in saved for secret in (*pair, *replacement, "a.invalid"))
    # Only an explicit return to the original service on restart may rebind env keys.
    service.configure({"ai": {"provider": "custom", "base_url": "https://a.invalid/api",
                              "tts": {"adapter": "openai", "base_url": "https://a.invalid/voice"}}})
    assert keys(service.cfg) == ("", "")
    assert keys(config.load(service.cfg_path)) == pair


def test_manual_radio_toggle_is_live_and_persistent(service):
    client = service.asst.ai
    for enabled in (True, False):
        assert service.configure({"proactive_radio": {"enabled": enabled}})["ok"]
        assert service.asst.cfg["proactive_radio"]["enabled"] is enabled
        assert config.load(service.cfg_path)["proactive_radio"]["enabled"] is enabled
        assert service.asst.ai is client
    with pytest.raises(ValueError):
        service.configure({"proactive_radio": {"enabled": "false"}})


def test_update_route_requires_local_token_and_uses_installed_version():
    handler = SimpleNamespace(path="/api/updates/check", _local_request=Mock(return_value=False),
                              _body=Mock(return_value={}), _json=Mock())
    with patch("app.server.check_for_update", return_value={"ok": True}) as check, \
            patch("app.server.app_version", return_value="1.9.5"):
        Handler.do_POST(handler)
        handler._local_request.assert_called_once_with(mutation=True)
        check.assert_not_called()
        handler._local_request.return_value = True
        handler._body.return_value = {"url": "https://example.invalid"}
        Handler.do_POST(handler)
        assert handler._json.call_args.args[1] == 400
        check.assert_not_called()
        handler._body.return_value = {}
        Handler.do_POST(handler)
        check.assert_called_once_with("1.9.5")
        handler._json.assert_called_with({"ok": True})


def test_listener_startup_choice_persists_and_respects_no_listen(service):
    with patch.object(service, "start_listener", return_value={"running": True}) as start:
        service.start_listener_on_launch(no_listen=True)
        start.assert_not_called()
        service.start_listener_on_launch(no_listen=False)
        start.assert_called_once_with()
        start.reset_mock()
        assert service.configure({"ui": {"auto_listen": False}})["ok"]
        assert service.state()["config"]["ui"]["auto_listen"] is False
        assert config.load(service.cfg_path)["ui"]["auto_listen"] is False
        service.start_listener_on_launch(no_listen=False)
        with pytest.raises(ValueError):
            service.configure({"ui": {"auto_listen": "false"}})
        start.assert_not_called()


def test_ui_preferences_use_stored_value_without_reloading_keys_or_ai(service, monkeypatch):
    before = service.asst.ai
    monkeypatch.setenv("LITTLE_NAVIGATOR_AI_KEY", "new-env-key")
    assert service.configure({"ui": {"theme": "dark"}})["ok"]
    cfg = service.state()["config"]
    assert cfg["ui"]["theme"] == "dark"
    assert cfg["proactive_radio"]["enabled"] is False
    assert service.asst.ai is before
    assert before.client.api_key == service.cfg["ai"]["api_key"] == "mock-model-key-a"
    with pytest.raises(ValueError):
        service.configure({"ui": {"theme": "invalid"}})
    assert config.load(service.cfg_path)["ui"]["theme"] == "dark"

    def index(desktop):
        service.desktop_mode = desktop
        handler = SimpleNamespace(service=service, wfile=io.BytesIO(), send_header=Mock(),
                                  end_headers=Mock(), send_response=Mock(), _security_headers=Mock())
        Handler._file(handler, STATIC_DIR / "index.html")
        return handler.wfile.getvalue()

    assert b"desktop-theme" not in index(False)
    html = index(True)
    assert html.index(b'<meta name="desktop-theme" content="dark">') < html.index(b"/static/theme.js")


@pytest.mark.parametrize("running", [False, True])
def test_mic_test_never_sends_recognized_command_or_changes_listener(service, running):
    service.asr = Mock()
    service.asr.transcribe.return_value = SimpleNamespace(text="取消换胎")
    on_result = Mock()
    if running:
        service.listener = PttListener(service.asr, service.cfg, on_result)
        service.listener._thread = Mock(is_alive=Mock(return_value=True))
    was_listener = service.listener
    with patch.object(PttListener, "_record_while", return_value=np.full(16000, .2)), \
            patch.object(service, "start_listener") as start, \
            patch.object(service.asst, "ask") as ask:
        sample = service.simulate_ptt()
        assert sample == {"text": "取消换胎", "level": 20, "running": running,
                          "simulated_seconds": 2}
        assert service.listener is was_listener
        assert service.last_ask is None
        on_result.assert_not_called()
        start.assert_not_called()
        ask.assert_not_called()
    if running:
        service.listener._thread = None


def test_meter_does_not_load_asr_and_invalid_duration_never_records(service):
    with patch.object(service, "ensure_asr") as asr, \
            patch.object(PttListener, "_record_while", return_value=np.full(16000, .5)) as record:
        for invalid in (True, None, 0, -1, 11, float("nan")):
            with pytest.raises(ValueError):
                service.simulate_ptt(invalid)
        record.assert_not_called()
        sample = service.simulate_ptt(level_only=True)
        assert sample["level"] == 50 and sample["text"] == ""
        asr.assert_not_called()
        assert service.listener is None


def test_meter_never_interrupts_active_playback(service):
    player = Mock(streaming=True, foreground_streaming=False)
    with patch.object(service.asst, "player", player), \
            patch.object(PttListener, "_record_while") as record:
        result = service.simulate_ptt(level_only=True)
        assert result["error"] and not result["running"]
        player.stop.assert_not_called()
        record.assert_not_called()


def test_only_current_client_passing_test_recovers_breaker(service):
    ai = service.asst.ai
    for _ in range(3):
        ai.breaker.record(3000, timed_out=True)
    assert ai.breaker.should_skip()
    with patch.object(ai.client, "test_connection", return_value={"ok": False}):
        assert not service.ai_test()["ok"]
    assert ai.breaker.should_skip()

    def replace_during_request():
        service.configure({"ai": {"model": "different-model"}})
        return {"ok": True}

    with patch.object(ai.client, "test_connection", side_effect=replace_during_request):
        assert not service.ai_test()["ok"]
    assert ai.breaker.should_skip()
    current = service.asst.ai
    for _ in range(3):
        current.breaker.record(3000, timed_out=True)
    with patch.object(current.client, "test_connection", return_value={"ok": True}):
        assert service.ai_test()["ok"]
    assert not current.breaker.should_skip()


def test_meh_is_not_positive_feedback(service):
    store = service.asst.learn_store()
    entry = store.add_knowledge("什么是黄旗", "请注意前方")
    for verdict in ("bad", "meh", "bad"):
        assert service.ai_review_mark(entry["id"], verdict)["ok"]
    result, = store.stats()["knowledge"]
    assert (result["ok"], result["meh"], result["err"]) == (0, 1, 2)
    assert result["disabled"]
    assert not store.match(entry["q"])


def test_concurrent_reviews_across_store_instances_are_serialized(service, tmp_path):
    store = service.asst.learn_store()
    other = LearnStore(tmp_path / "." / "ai_learn")
    assert store._lock is other._lock
    records = [dict(review_id=f"review-{i}", question="黄旗是什么", answer="前方危险",
                    dynamic=False) for i in range(16)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        saved = list(pool.map(lambda i: (store if i % 2 else other).add_from_review(records[i]),
                              range(len(records))))
    assert all(result == "knowledge" for result in saved)
    assert {row["review_id"] for row in store.stats()["knowledge"]} == {
        row["review_id"] for row in records}


def test_failed_atomic_review_write_does_not_truncate_previous_entry(tmp_path):
    store = LearnStore(tmp_path)
    entry = store.add_knowledge("黄旗是什么", "前方危险")
    with patch.object(Path, "replace", side_effect=OSError("disk full")), pytest.raises(OSError):
        store.mark(entry["id"], False)
    assert store.stats()["knowledge"] == [entry]
    assert not list(tmp_path.glob("*.tmp"))


def test_stats_single_sample_window(service):
    service.asst._log(service.miss_log, {"q": "old", "ok": False})
    with service.qa_log.open("a", encoding="utf-8") as log:
        log.write((json.dumps({"q": "ok", "ok": True}) + "\n") * 1000)
    assert not service.stats()["top_miss"] and not service.stats()["miss"]
    service.asst._log(service.miss_log, {"q": "recent", "ok": False})
    result = service.stats()
    assert result["total"] == 1000
    assert result["miss"] == 1 and result["top_miss"] == [("recent", 1)]


def test_log_export_minimizes_diagnostics(service):
    refs = {"prompt_wav": r"C:\Users\privateName\reference.wav",
            "prompt_text": "mock private transcript\nanother private line",
            "model_dir": "personal-model-folder"}
    service.configure({"ai": {"tts": refs}})
    service.asst._log(service.qa_log, {"q": "sample question", "ok": True,
                                       "file": refs["prompt_wav"]})
    logs = service.asst.log_dir
    (logs / "private.wav").write_bytes(b"not-for-sharing")
    (logs / "app.log").write_text("mock-model-key-a mock-voice-key-a\n"
                                  "mock private transcript\nanother private line\n"
                                  f"{Path.home() / 'nonpublic-dir' / 'data.log'}\n"
                                  "C:\\Users\\otherName\\logs\\output.log\n", encoding="utf-8")
    with ZipFile(service.export_logs()["path"]) as archive:
        exported = "\n".join(archive.read(f).decode("utf-8") for f in archive.namelist())
        assert "private.wav" not in archive.namelist()
        assert json.loads(archive.read("qa.jsonl"))["q"] == "sample question"
        for value in (*refs.values(), *refs["prompt_text"].splitlines(), "nonpublic-dir",
                      "privateName", "otherName", "mock-model-key-a",
                      "mock-voice-key-a", "a.invalid"):
            assert value not in exported
