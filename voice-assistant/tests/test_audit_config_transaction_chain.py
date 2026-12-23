"""S07 regression: saving an override must preserve the base YAML layer.

The real configuration/Service methods run; only runtime audio and listener
objects are substitutes. No SDK, microphone, external API or user data is used.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from app.server import Service
from src import config
from src.engine import Assistant


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("LITTLE_NAVIGATOR_AI_KEY", "synthetic-source-key")
    source = tmp_path / "config.yaml"
    source.write_text(yaml.safe_dump({
        "ai": {"base_url": "https://saved.example/v1",
               "model": "saved-model", "mode": "analysis_key", "enabled": False},
        "asr": {"num_threads": 3},
        "playback": {"device": "named-output", "volume": 0.4},
    }), encoding="utf-8")
    svc = Service.__new__(Service)
    svc.cfg_path = str(source)
    svc.cfg = config.load(source)
    svc.asr = None
    svc.listener = None
    svc.listener_lock = threading.RLock()
    svc.asst = SimpleNamespace(
        cfg=svc.cfg,
        _operation_lock=threading.RLock(), apply_live=Mock(),
        reload_switchables=Mock(return_value={}),
    )
    svc.stop_listener = Mock(return_value={"running": False})
    svc.start_listener = Mock(return_value={"running": True})
    return svc


@pytest.mark.parametrize("section,key,expected", [
    ("ai", "base_url", "https://saved.example/v1"),
    ("ai", "api_key", "synthetic-source-key"),
    ("ai", "model", "saved-model"),
    ("ai", "mode", "analysis_key"),
    ("asr", "num_threads", 3),
    ("playback", "device", "named-output"),
])
def test_saving_volume_preserves_unrelated_base_values(service, section, key, expected):
    source = Path(service.cfg_path)
    original_source = source.read_bytes()
    result = service.configure({"playback": {"volume": 0.7}})
    assert result["ok"] is True
    assert service.cfg[section][key] == expected
    assert source.read_bytes() == original_source
    reloaded = config.load(source)
    assert service.cfg[section][key] == reloaded[section][key]
    assert service.cfg["playback"]["volume"] == 0.7
    assert yaml.safe_load(Path(service.cfg["_local_path"]).read_text(encoding="utf-8")) == {
        "playback": {"volume": 0.7},
    }


def test_consecutive_saves_keep_base_and_previous_override(service):
    service.configure({"playback": {"volume": 0.7}})
    service.configure({"playback": {"enabled": False}})
    assert service.cfg["playback"]["volume"] == 0.7
    assert service.cfg["playback"]["device"] == "named-output"
    assert service.cfg["ai"]["model"] == "saved-model"


def test_failed_replace_restores_previously_running_listener(service, monkeypatch):
    listener = SimpleNamespace(running=True)
    service.listener = listener

    def stop():
        listener.running = False
        return {"running": False}

    def start():
        listener.running = True
        return {"running": True}

    service.stop_listener = Mock(side_effect=stop)
    service.start_listener = Mock(side_effect=start)
    before_cfg = copy.deepcopy(service.cfg)
    local = Path(service.cfg["_local_path"])
    before_disk = local.read_bytes() if local.exists() else None

    def fail_replace(self, target):
        raise OSError("simulated replacement failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replacement failure"):
        service.configure({"ptt": {"poll_ms": 17}})
    assert service.cfg == before_cfg
    assert service.asst.cfg == before_cfg
    assert (local.read_bytes() if local.exists() else None) == before_disk
    assert listener.running is True
    service.start_listener.assert_called_once()
    assert list(local.parent.glob(local.name + ".*.tmp")) == []


def test_plaintext_keys_are_never_written_and_are_bound_to_provider(service):
    key = "temporary-test-credential"
    patch = {"ai": {"api_key": key, "tts": {"adapter": "doubao", "api_key": key}}}
    assert service.configure(patch)["ok"]
    assert service.cfg["ai"]["api_key"] == key
    assert service.cfg["ai"]["tts"]["api_key"] == key
    local = Path(service.cfg["_local_path"])
    assert "api_key" not in local.read_text(encoding="utf-8")
    service.configure({"playback": {"volume": 0.5}})
    assert service.cfg["ai"]["api_key"] == key
    assert service.cfg["ai"]["tts"]["api_key"] == key
    service.configure({"ai": {"base_url": "https://new.example/v1",
                              "tts": {"adapter": "openai", "base_url": "https://tts.example/v1"}}})
    assert not service.cfg["ai"]["api_key"]
    assert not service.cfg["ai"]["tts"]["api_key"]
    assert "api_key" not in local.read_text(encoding="utf-8")


@pytest.mark.skipif(not config.windows_credentials.SUPPORTED, reason="Windows DPAPI")
def test_model_key_survives_restart_without_exposing_it(service, monkeypatch):
    monkeypatch.delenv("LITTLE_NAVIGATOR_TTS_KEY", raising=False)
    secret = "synthetic-model-value"
    local = Path(service.cfg["_local_path"])
    tts_key = "synthetic-voice-value"
    service.configure({"ai": {"api_key": secret, "tts": {"api_key": tts_key}}})
    service.configure({"ai": {"model": "another-model", "base_url": "https://saved.example/v1/"}})
    service.configure({"playback": {"volume": 0.25}})
    text = local.read_text(encoding="utf-8")
    assert all(s not in text for s in (secret, tts_key, "synthetic-source-key", "api_key"))
    record = yaml.safe_load(text)["ai"]["protected_key"]
    restored = config.load(service.cfg_path)
    assert restored["ai"]["api_key"] == secret  # explicit save takes priority over env
    assert restored["ai"]["tts"]["api_key"] == ""
    assert "protected_key" not in restored["ai"]
    view = Assistant.ai_config_view(SimpleNamespace(cfg=restored))
    assert view["api_key_set"] and view["api_key_saved"] and not view["api_key_unavailable"]
    assert secret not in json.dumps(view) and record not in json.dumps(view)
    service.configure({"ai": {"api_key": "replacement"}})
    assert config.load(service.cfg_path)["ai"]["api_key"] == "replacement"
    service.configure({"ai": {"api_key": ""}})
    assert not service.cfg["ai"]["api_key"]
    assert "protected_key" not in local.read_text(encoding="utf-8")
    assert config.load(service.cfg_path)["ai"]["api_key"] == "synthetic-source-key"
    monkeypatch.delenv("LITTLE_NAVIGATOR_AI_KEY")
    assert config.load(service.cfg_path)["ai"]["api_key"] == ""


@pytest.mark.skipif(not config.windows_credentials.SUPPORTED, reason="Windows DPAPI")
@pytest.mark.parametrize("change", [{"provider": "other"}, {"base_url": "https://other.invalid"},
                                    {"protected_key": "malformed!"}, {"protected_key": 3}])
def test_changed_or_unreadable_key_never_falls_back_to_env(service, change):
    secret = "synthetic-model-value"
    service.configure({"ai": {"api_key": secret}})
    local = Path(service.cfg["_local_path"])
    data = yaml.safe_load(local.read_text(encoding="utf-8"))
    data["ai"].update(change)
    local.write_text(yaml.safe_dump(data), encoding="utf-8")
    service.cfg = config.load(service.cfg_path)
    assert not service.cfg["ai"]["api_key"]
    assert service.cfg["_ai_key_unavailable"]
    service.configure({"ui": {"theme": "dark"}})
    assert service.cfg["_ai_key_unavailable"]
    service.configure({"ai": {"api_key": "corrected"}})
    assert not service.cfg.get("_ai_key_unavailable")
    assert config.load(service.cfg_path)["ai"]["api_key"] == "corrected"


def test_encryption_failure_does_not_commit_or_leak(service, monkeypatch):
    service.configure({"ui": {"theme": "dark"}})
    local = Path(service.cfg["_local_path"])
    before = local.read_bytes()
    assert b"protected_key" not in before
    monkeypatch.setattr(config.windows_credentials, "SUPPORTED", True)
    monkeypatch.setattr(config.windows_credentials, "protect", Mock(side_effect=OSError("fake-secret")))
    with pytest.raises(ValueError, match="Windows") as exc:
        service.configure({"ai": {"api_key": "fake-secret", "model": "new"}})
    assert "fake-secret" not in str(exc.value)
    assert local.read_bytes() == before
    assert service.cfg["ai"]["api_key"] == "synthetic-source-key"
    assert service.cfg["ai"]["model"] == "saved-model"


def test_unsupported_platform_keeps_session_only(service, monkeypatch):
    monkeypatch.setattr(config.windows_credentials, "SUPPORTED", False)
    secret = "session-value"
    service.configure({"ai": {"api_key": secret}})
    assert service.cfg["ai"]["api_key"] == secret
    assert "protected_key" not in Path(service.cfg["_local_path"]).read_text(encoding="utf-8")
    monkeypatch.delenv("LITTLE_NAVIGATOR_AI_KEY")
    assert not config.load(service.cfg_path)["ai"]["api_key"]
