"""Unit tests for tools.download_tts_model zip overlay & short-prompt helpers."""
from __future__ import annotations

import pathlib
import zipfile

from tools import download_tts_model as dtm


def _make_voice_zip(zip_path: pathlib.Path, *, nested: bool = False) -> None:
    prefix = "taoyuan_pack/" if nested else ""
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(f"{prefix}encoder.int8.onnx", b"enc-taoyuan")
        zf.writestr(f"{prefix}decoder.int8.onnx", b"dec-taoyuan")
        zf.writestr(f"{prefix}tokens.txt", "tok\n")
        zf.writestr(f"{prefix}prompt.wav", b"RIFFlong")
        zf.writestr(f"{prefix}prompt.txt", "长参考文本\n")
        zf.writestr(f"{prefix}prompt_short.wav", b"RIFFshort")
        zf.writestr(f"{prefix}prompt_short.txt", "短参考文本\n")
        # Traversal & macOS junk should be ignored safely
        zf.writestr("../escape.txt", "bad")
        zf.writestr("__MACOSX/._prompt.wav", b"junk")


def test_safe_extract_zip_flat_and_blocks_traversal(tmp_path: pathlib.Path) -> None:
    zpath = tmp_path / "pack.zip"
    _make_voice_zip(zpath, nested=False)
    dest = tmp_path / "tts"
    dest.mkdir()

    extracted = dtm._safe_extract_zip(zpath, dest)
    assert "encoder.int8.onnx" in extracted
    assert (dest / "encoder.int8.onnx").read_bytes() == b"enc-taoyuan"
    assert not (tmp_path / "escape.txt").exists()
    assert not (dest / "__MACOSX").exists()


def test_safe_extract_zip_strips_single_top_dir(tmp_path: pathlib.Path) -> None:
    zpath = tmp_path / "nested.zip"
    _make_voice_zip(zpath, nested=True)
    dest = tmp_path / "tts"
    dest.mkdir()

    extracted = dtm._safe_extract_zip(zpath, dest)
    assert "decoder.int8.onnx" in extracted
    assert (dest / "decoder.int8.onnx").read_bytes() == b"dec-taoyuan"


def test_main_from_zip_and_short_prompt(tmp_path: pathlib.Path) -> None:
    dest = tmp_path / "models_tts"
    dest.mkdir()
    # Pre-seed base runtime files so no network call is made
    for name in ("encoder.int8.onnx", "decoder.int8.onnx", "vocos_24khz.onnx", "tokens.txt", "lexicon.txt", "lexicon-en-us.txt"):
        (dest / name).write_bytes(b"base")
    (dest / "espeak-ng-data").mkdir()

    zpath = tmp_path / "taoyuan.zip"
    _make_voice_zip(zpath, nested=False)

    rc = dtm.main(["--dest", str(dest), "--from-zip", str(zpath), "--use-short-prompt"])
    assert rc == 0
    assert (dest / "encoder.int8.onnx").read_bytes() == b"enc-taoyuan"
    assert (dest / "prompt.wav").read_bytes() == b"RIFFshort"
    assert (dest / "prompt.txt").read_text(encoding="utf-8").strip() == "短参考文本"
    assert (dest / ".voice_pack").read_text(encoding="utf-8").strip() == "taoyuan-cc0"
    assert (dest / "lexicon-racing.txt").is_file()
    ok, _ = dtm._check_status(dest)
    assert ok


def test_main_falls_back_to_gh_release_on_private_repo_404(tmp_path: pathlib.Path, monkeypatch) -> None:
    dest = tmp_path / "models_tts"
    dest.mkdir()
    for name in ("encoder.int8.onnx", "decoder.int8.onnx", "vocos_24khz.onnx", "tokens.txt", "lexicon.txt", "lexicon-en-us.txt"):
        (dest / name).write_bytes(b"base")
    (dest / "espeak-ng-data").mkdir()

    def fake_download_file(url, dst, label):
        raise dtm.urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    def fake_gh(repo, tag, asset, dst):
        _make_voice_zip(dst, nested=False)
        return True

    monkeypatch.setattr(dtm, "_download_file", fake_download_file)
    monkeypatch.setattr(dtm, "_download_via_gh_release", fake_gh)

    rc = dtm.main(["--dest", str(dest)])
    assert rc == 0
    assert (dest / "encoder.int8.onnx").read_bytes() == b"enc-taoyuan"
    assert (dest / ".voice_pack").read_text(encoding="utf-8").strip() == "taoyuan-cc0"

