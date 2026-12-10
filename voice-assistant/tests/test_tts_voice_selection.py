import hashlib
import zipfile
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.server import Service
from src import config
from src.tts_engine import TtsEngine
from tools import download_tts_model as downloader


def test_local_voice_default_and_validated_override():
    assert config.compose({})["ai"]["tts"]["local_voice"] == "naidou"
    assert config.compose({"ai": {"tts": {"local_voice": "naiwa"}}})["ai"]["tts"]["local_voice"] == "naiwa"
    with pytest.raises(ValueError, match="local_voice"):
        config.compose({"ai": {"tts": {"local_voice": "other"}}})


def test_local_voice_uses_separate_weights_and_shared_runtime(tmp_path):
    nai = tmp_path / "naiwa"
    nai.mkdir()
    for name in downloader.NAIWA_FILES:
        (nai / name).write_text("naiwa", encoding="utf-8")
        (tmp_path / name).write_text("naidou", encoding="utf-8")
    for name in ("vocos_24khz.onnx", "lexicon.txt", "lexicon-en-us.txt"):
        (tmp_path / name).write_text("shared", encoding="utf-8")
    (tmp_path / "espeak-ng-data").mkdir()
    legacy = {"model_dir": str(tmp_path), "prompt_text": "custom legacy prompt"}
    original = TtsEngine("local", legacy)
    other = TtsEngine("local", {**legacy, "local_voice": "naiwa"})
    assert original._local_assets()["prompt_text"] == "custom legacy prompt"
    assets = other._local_assets()
    assert assets["prompt_text"] == "naiwa"
    assert assets["encoder"].parent == nai
    assert assets["tokens"].parent == nai
    assert assets["vocoder"].parent == tmp_path
    assert assets["has_en_lexicon"]
    assets["decoder"].unlink()
    assert not other.local_status()["ready"]
    assert original.local_status()["ready"]


def test_preview_uses_requested_model_without_switching_active_model():
    service = object.__new__(Service)
    saved = Mock()
    preview = Mock()
    preview.synth.return_value = b"x" * 640
    player = Mock(enabled=True)
    service.asst = SimpleNamespace(tts=saved, tts_preview=Mock(return_value=preview), player=player)
    assert service.ai_tts_test("前方黄旗。", local_voice="naiwa")["played"]
    service.asst.tts_preview.assert_called_once_with("naiwa")
    preview.synth.assert_called_once_with("前方黄旗。")
    saved.synth.assert_not_called()
    assert service.asst.tts is saved


def test_naiwa_zip_digest_and_allowlist(tmp_path, monkeypatch):
    archive = tmp_path / "model.zip"
    with zipfile.ZipFile(archive, "w") as pack:
        for name in downloader.NAIWA_FILES:
            pack.writestr(f"model/{name}", name.encode())
        pack.writestr("../encoder.int8.onnx", b"not an allowed path")
    out = tmp_path / "voice"
    out.mkdir()
    with pytest.raises(ValueError, match="SHA-256"):
        downloader._extract_naiwa(archive, out)
    assert list(out.iterdir()) == []
    monkeypatch.setattr(downloader, "NAIWA_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    downloader._extract_naiwa(archive, out)
    assert {path.name for path in out.iterdir()} == downloader.NAIWA_FILES
    assert (out / "encoder.int8.onnx").read_bytes() == b"encoder.int8.onnx"
