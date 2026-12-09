import base64
import json
import unittest
from unittest.mock import patch

from src.tts_engine import TtsEngine, TtsError, _parse_doubao


class AdapterSelectTests(unittest.TestCase):
    def test_off_raises_on_synth(self):
        e = TtsEngine("off", {})
        with self.assertRaises(TtsError):
            e.synth("测试")

    def test_unknown_adapter_raises(self):
        with self.assertRaises(ValueError):
            TtsEngine("nope", {})

    def test_missing_credentials_raises(self):
        e = TtsEngine("openai", {"base_url": "http://x"})
        with self.assertRaises(TtsError):
            e.synth("测试")

    def test_deadline_is_clamped(self):
        from src import ai_constants as const
        e = TtsEngine("openai", {"timeout_s": 99})
        # 用常量断言：v1.5.1 把 TTS 硬上限从 1.5s 放宽到 2.5s。
        self.assertEqual(e.timeout_s, const.TTS_DEADLINE_HARD_MAX)

    def test_smaller_deadline_kept(self):
        e = TtsEngine("openai", {"timeout_s": 0.9})
        self.assertEqual(e.timeout_s, 0.9)


class EmptyTextTests(unittest.TestCase):
    def test_blank_text_raises(self):
        e = TtsEngine("openai", {"base_url": "http://x", "api_key": "k"})
        with self.assertRaises(TtsError):
            e.synth("   ")


class ShortAudioTests(unittest.TestCase):
    def test_tiny_response_is_treated_as_failure(self):
        e = TtsEngine("openai", {"base_url": "http://x", "api_key": "k"})
        with patch("src.tts_engine._post", return_value=b"tiny"):
            with self.assertRaises(TtsError):
                e.synth("测试")

    def test_reasonable_audio_passes(self):
        e = TtsEngine("openai", {"base_url": "http://x", "api_key": "k"})
        with patch("src.tts_engine._post", return_value=b"x" * 2048):
            self.assertEqual(len(e.synth("测试")), 2048)


class DoubaoParseTests(unittest.TestCase):
    def _line(self, code, data=None, message=None):
        obj = {"code": code}
        if data is not None:
            obj["data"] = base64.b64encode(data).decode()
        if message is not None:
            obj["message"] = message
        return json.dumps(obj).encode()

    def test_concatenates_chunks_until_done(self):
        raw = b"\n".join([
            self._line(0, b"AAA"),
            self._line(0, b"BBB"),
            self._line(20000000),
        ])
        self.assertEqual(_parse_doubao(raw), b"AAABBB")

    def test_error_code_raises(self):
        raw = self._line(55000000, message="resource mismatch")
        with self.assertRaises(TtsError):
            _parse_doubao(raw)

    def test_ignores_blank_lines_and_garbage(self):
        raw = b"\n\nnot json\n" + self._line(0, b"X") + b"\n"
        self.assertEqual(_parse_doubao(raw), b"X")

    def test_empty_stream_returns_empty(self):
        self.assertEqual(_parse_doubao(b""), b"")


class DoubaoSynthTests(unittest.TestCase):
    def test_requires_speaker(self):
        e = TtsEngine("doubao", {"api_key": "k"})
        with self.assertRaises(TtsError):
            e.synth("测试")

    def test_sends_resource_header(self):
        captured = {}

        def fake_post(url, body, headers, timeout):
            captured.update({"url": url, "headers": headers, "body": body})
            return json.dumps({"code": 0,
                               "data": base64.b64encode(b"z" * 1024).decode()}).encode()

        e = TtsEngine("doubao", {"api_key": "k", "speaker": "zh_female",
                                 "resource_id": "seed-tts-2.0"})
        with patch("src.tts_engine._post", side_effect=fake_post):
            e.synth("你好")
        self.assertEqual(captured["headers"]["X-Api-Key"], "k")
        self.assertEqual(captured["headers"]["X-Api-Resource-Id"], "seed-tts-2.0")
        self.assertEqual(captured["body"]["req_params"]["speaker"], "zh_female")


class OpenAiSynthTests(unittest.TestCase):
    def test_endpoint_is_built_once(self):
        captured = {}

        def fake_post(url, body, headers, timeout):
            captured["url"] = url
            return b"y" * 1024

        e = TtsEngine("openai", {"base_url": "http://x/v1", "api_key": "k"})
        with patch("src.tts_engine._post", side_effect=fake_post):
            e.synth("你好")
        self.assertEqual(captured["url"], "http://x/v1/audio/speech")

    def test_explicit_speech_endpoint_is_kept(self):
        captured = {}

        def fake_post(url, body, headers, timeout):
            captured["url"] = url
            return b"y" * 1024

        e = TtsEngine("openai", {"base_url": "http://x/v1/audio/speech",
                                 "api_key": "k"})
        with patch("src.tts_engine._post", side_effect=fake_post):
            e.synth("你好")
        self.assertEqual(captured["url"], "http://x/v1/audio/speech")


class TestButtonTests(unittest.TestCase):
    def test_success_reports_bytes_and_latency(self):
        e = TtsEngine("openai", {"base_url": "http://x", "api_key": "k"})
        with patch("src.tts_engine._post", return_value=b"z" * 2048):
            out = e.test()
        self.assertTrue(out["ok"])
        self.assertEqual(out["bytes"], 2048)
        self.assertIn("latency_ms", out)

    def test_failure_is_reported_not_raised(self):
        e = TtsEngine("openai", {"base_url": "http://x", "api_key": "k"})
        with patch("src.tts_engine._post", side_effect=OSError("boom")):
            out = e.test()
        self.assertFalse(out["ok"])
        self.assertIn("error", out)


if __name__ == '__main__':
    unittest.main()


class StreamingWavFixTests(unittest.TestCase):
    """豆包返回的 WAV 长度字段是 0xFFFFFFFF 占位（流式），必须修。

    实测不修的话：3 万字节的音频会被 wave 解析成 37 小时，
    player.py 按声明长度读会撑爆内存或播出噪音。
    """

    def _wav_with_placeholder(self, pcm: bytes, rate: int = 16000) -> bytes:
        import struct
        hdr = bytearray()
        hdr += b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE"
        hdr += b"fmt " + struct.pack("<I", 16) + struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
        hdr += b"data" + struct.pack("<I", 0xFFFFFFFF)
        return bytes(hdr) + pcm

    def test_placeholder_is_corrected(self):
        import io
        import wave
        from src.tts_engine import fix_streaming_wav
        pcm = b"\x00\x10" * 16000          # 1 秒
        fixed = fix_streaming_wav(self._wav_with_placeholder(pcm))
        with wave.open(io.BytesIO(fixed), "rb") as w:
            self.assertEqual(w.getnframes(), 16000)
            self.assertAlmostEqual(w.getnframes() / w.getframerate(), 1.0, places=2)

    def test_riff_size_is_corrected(self):
        from src.tts_engine import fix_streaming_wav
        pcm = b"\x00\x10" * 100
        fixed = fix_streaming_wav(self._wav_with_placeholder(pcm))
        import struct
        self.assertEqual(struct.unpack("<I", fixed[4:8])[0], len(fixed) - 8)

    def test_valid_wav_is_untouched(self):
        import io
        import wave
        from src.tts_engine import fix_streaming_wav
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b"\x00\x10" * 1000)
        original = buf.getvalue()
        self.assertEqual(fix_streaming_wav(original), original)

    def test_non_wav_is_untouched(self):
        from src.tts_engine import fix_streaming_wav
        mp3ish = b"ID3\x03\x00" + b"\x00" * 100
        self.assertEqual(fix_streaming_wav(mp3ish), mp3ish)

    def test_short_blob_is_untouched(self):
        from src.tts_engine import fix_streaming_wav
        self.assertEqual(fix_streaming_wav(b"RIFF"), b"RIFF")

    def test_synth_returns_corrected_audio(self):
        import base64
        import io
        import json
        import wave
        from src.tts_engine import TtsEngine
        pcm = b"\x00\x10" * 16000
        wav = self._wav_with_placeholder(pcm)
        line = json.dumps({"code": 0,
                           "data": base64.b64encode(wav).decode()}).encode()
        e = TtsEngine("doubao", {"api_key": "k", "speaker": "s"})
        with patch("src.tts_engine._post", return_value=line):
            audio = e.synth("测试")
        with wave.open(io.BytesIO(audio), "rb") as w:
            self.assertEqual(w.getnframes(), 16000)


class LocalZipvoiceTtsTests(unittest.TestCase):
    """本地 sherpa-onnx ZipVoice-Distill 适配器（免 API Key）单元测试。"""

    def _make_model_dir(self, root):
        import pathlib
        import wave
        d = pathlib.Path(root) / "tts"
        d.mkdir(parents=True, exist_ok=True)
        for name in ("encoder.int8.onnx", "decoder.int8.onnx",
                     "vocos_24khz.onnx", "tokens.txt", "lexicon.txt"):
            (d / name).write_bytes(b"stub")
        (d / "espeak-ng-data").mkdir()
        with wave.open(str(d / "prompt.wav"), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(b"\x00\x10" * 2400)
        (d / "prompt.txt").write_text("现在进入第三圈，节奏非常稳。", encoding="utf-8")
        return d

    def test_normalize_replaces_awkward_english_and_dedups(self):
        from src.tts_engine import normalize_local_tts_text
        self.assertEqual(
            normalize_local_tts_text("前方黄旗 Yellow Flag，左侧清空 Clear！"),
            "前方黄旗，左侧清空已清空！",
        )
        self.assertEqual(
            normalize_local_tts_text("前车 Box Box，刷新 PB，排在 P1"),
            "前车进站，刷新个人最快，排在第一",
        )
        self.assertEqual(
            normalize_local_tts_text("Clear Left，注意安全"),
            "左侧已清空，注意安全",
        )

    def test_normalize_verbalizes_racing_numbers_laptimes_and_units(self):
        from src.tts_engine import normalize_local_tts_text
        self.assertEqual(
            normalize_local_tts_text("当前油量 36.8 升，预计够跑 11.4 圈，剩 8 圈。"),
            "当前油量三十六点八升，预计够跑十一点四圈，剩八圈。",
        )
        self.assertEqual(
            normalize_local_tts_text("上一圈 1:41.32，比个人最快慢 0.18 秒，T3 丢了时间。"),
            "上一圈一分四十一秒三二，比个人最快慢零点一八秒，三号弯丢了时间。",
        )
        self.assertEqual(
            normalize_local_tts_text("目前 P4，距前三 2.6s，剩余 12:05，胎温 96℃，TC 保持。"),
            "目前第四，距前三二点六秒，剩余十二分零五秒，胎温九十六度，牵引力控制保持。",
        )
        self.assertEqual(
            normalize_local_tts_text("圈速差 -0.34s，电量 85%，预计 3-5 圈进站。"),
            "圈速差负零点三四秒，电量百分之八十五，预计三到五圈进站。",
        )
        self.assertEqual(
            normalize_local_tts_text("S2 慢了 1:05.08，油量 15L"),
            "第二赛段慢了一分零五秒零八，油量十五升",
        )

    def test_local_synth_clamps_speed_for_short_text_and_retries_empty(self):
        import tempfile
        from types import SimpleNamespace
        import numpy as np
        from src import tts_engine

        calls = []

        class FakeOfflineTts:
            def generate(self, text, **kwargs):
                calls.append((text, kwargs.get("speed")))
                if kwargs.get("speed", 1.0) > 1.0:
                    return SimpleNamespace(samples=np.array([], dtype=np.float32), sample_rate=24000)
                return SimpleNamespace(samples=np.full(2400, 0.2, dtype=np.float32), sample_rate=24000)

        with tempfile.TemporaryDirectory() as td:
            model_dir = self._make_model_dir(td)
            tts_engine._LOCAL_CACHE.clear()
            e = TtsEngine("local", {"model_dir": str(model_dir), "speed": 1.2, "num_steps": 4})
            with patch("src.tts_engine._create_sherpa_zipvoice", return_value=FakeOfflineTts()):
                # 短句（<=8字）直接按 speed=1.0 合成，不触发高语速截断
                e.synth("已取消换胎。")
                # 长句若高语速返回空样本，自动降回 1.0 重试一次
                e.synth("当前油量三十六点八升，预计够跑十一点四圈，剩八圈完全够用。")
            self.assertEqual(calls[0][1], 1.0)
            self.assertEqual(calls[1][1], 1.2)
            self.assertEqual(calls[2][1], 1.0)
            tts_engine._LOCAL_CACHE.clear()

    def test_normalize_keep_racing_english_preserves_terms_and_verbalizes_numbers(self):
        from src.tts_engine import normalize_local_tts_text
        self.assertEqual(
            normalize_local_tts_text(
                "上一圈 1:41.32，比 PB 慢 0.18s，目前 P4，把 TC 加一档直接 Overcut。",
                keep_racing_english=True,
            ),
            "上一圈一分四十一秒三二，比 PB 慢零点一八秒，目前 P4，把 TC 加一档直接 Overcut。",
        )

    def test_team_radio_fx_produces_valid_wav_and_runs_when_enabled(self):
        import io
        import tempfile
        import wave
        from types import SimpleNamespace
        import numpy as np
        from src import tts_engine

        # 直接测 WAV 处理器：返回合法 16-bit 单声道 WAV，并附带起止电台提示音（帧数变长）
        t = np.linspace(0.0, 0.5, 12000, dtype=np.float32)
        sine = 0.4 * np.sin(2.0 * np.pi * 800.0 * t)
        dry_wav = tts_engine._samples_to_wav_bytes(sine, 24000)
        radio_wav = tts_engine.apply_team_radio_wav(dry_wav)
        with wave.open(io.BytesIO(radio_wav), "rb") as wf:
            self.assertEqual(wf.getframerate(), 24000)
            self.assertEqual(wf.getnchannels(), 1)
            self.assertGreater(wf.getnframes(), 12000)

        # 端到端测试 TtsEngine(radio_fx=True) + 多词典识别
        with tempfile.TemporaryDirectory() as td:
            model_dir = self._make_model_dir(td)
            (model_dir / "lexicon-en-us.txt").write_text("overcut || o ʊ v ɚ k ʌ t\n", encoding="utf-8")
            (model_dir / "lexicon-racing.txt").write_text("pb || p i ː b i ː\n", encoding="utf-8")
            seen_assets = {}

            class FakeOfflineTts:
                def generate(self, text, **kwargs):
                    seen_assets["text"] = text
                    return SimpleNamespace(samples=sine, sample_rate=24000)

            def fake_create(assets, num_threads):
                seen_assets["lexicons"] = [p.name for p in assets["lexicons"]]
                return FakeOfflineTts()

            tts_engine._LOCAL_CACHE.clear()
            e = TtsEngine("local", {"model_dir": str(model_dir), "radio_fx": True})
            with patch("src.tts_engine._create_sherpa_zipvoice", side_effect=fake_create):
                out_wav = e.synth("比 PB 慢 0.18s，直接 Overcut。")
            self.assertEqual(seen_assets["lexicons"], ["lexicon.txt", "lexicon-en-us.txt", "lexicon-racing.txt"])
            self.assertIn("PB", seen_assets["text"])
            self.assertIn("Overcut", seen_assets["text"])
            self.assertIn("零点一八秒", seen_assets["text"])
            with wave.open(io.BytesIO(out_wav), "rb") as wf:
                self.assertGreater(wf.getnframes(), 12000)
            tts_engine._LOCAL_CACHE.clear()

    def test_samples_to_wav_bytes_prevents_clipping(self):
        import io
        import struct
        import wave
        import numpy as np
        from src.tts_engine import _samples_to_wav_bytes
        # 故意超幅（1.5），应被归一到 <= 0.92，不削波到 32767
        raw_samples = np.array([0.0, 1.5, -1.5, 0.5] * 200, dtype=np.float32)
        blob = _samples_to_wav_bytes(raw_samples, 24000)
        with wave.open(io.BytesIO(blob), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getframerate(), 24000)
            frames = struct.unpack(f"<{wf.getnframes()}h", wf.readframes(wf.getnframes()))
        peak = max(abs(s) for s in frames) / 32768.0
        self.assertLessEqual(peak, 0.93)
        self.assertGreater(peak, 0.85)

    def test_missing_model_dir_raises_clear_error(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            e = TtsEngine("local", {"model_dir": td + "/does_not_exist"})
            with self.assertRaises(TtsError) as ctx:
                e.synth("油量还够")
            self.assertIn("不存在", str(ctx.exception))

    def test_incomplete_model_dir_lists_missing_files(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            e = TtsEngine("local", {"model_dir": td})
            with self.assertRaises(TtsError) as ctx:
                e.synth("油量还够")
            msg = str(ctx.exception)
            self.assertIn("encoder.int8.onnx", msg)
            self.assertIn("vocos_24khz.onnx", msg)
            self.assertIn("prompt.wav", msg)

    def test_local_synth_uses_zipvoice_and_returns_valid_wav(self):
        import io
        import tempfile
        import wave
        from types import SimpleNamespace
        import numpy as np
        from src import tts_engine

        captured = {}

        class FakeOfflineTts:
            def generate(self, text, **kwargs):
                captured["text"] = text
                captured.update(kwargs)
                return SimpleNamespace(
                    samples=np.full(4800, 0.25, dtype=np.float32),
                    sample_rate=24000,
                )

        with tempfile.TemporaryDirectory() as td:
            model_dir = self._make_model_dir(td)
            tts_engine._LOCAL_CACHE.clear()
            e = TtsEngine("local", {"model_dir": str(model_dir), "num_threads": 2,
                                    "speed": 1.0, "num_steps": 4})
            with patch("src.tts_engine._create_sherpa_zipvoice",
                       return_value=FakeOfflineTts()) as mock_create:
                audio1 = e.synth("前方 Yellow Flag，注意靠右")
                audio2 = e.synth("油量充足")
            # 两次调用应命中进程缓存，只构造一次 OfflineTts
            self.assertEqual(mock_create.call_count, 1)
            self.assertEqual(captured["sample_rate"], 24000)
            self.assertEqual(captured["num_steps"], 4)
            self.assertEqual(captured["prompt_text"], "现在进入第三圈，节奏非常稳。")
            with wave.open(io.BytesIO(audio1), "rb") as wf:
                self.assertEqual(wf.getframerate(), 24000)
                self.assertEqual(wf.getnframes(), 4800)
            self.assertGreater(len(audio2), 512)
            tts_engine._LOCAL_CACHE.clear()
