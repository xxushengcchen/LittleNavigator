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

    def test_normalize_uses_liang_for_quantities_and_er_for_ordinals(self):
        from src.tts_engine import normalize_local_tts_text

        for text, expected in (
            ("现在第3圈，已完成2圈。", "现在第三圈，已完成两圈。"),
            ("剩二圈，进站补2L。", "剩两圈，进站补两升。"),
            ("第 2 圈，2号弯，2档。", "第二圈，二号弯，二档。"),
            ("快2秒，剩2.2圈，还能跑12圈。", "快二秒，剩二点二圈，还能跑十二圈。"),
        ):
            with self.subTest(text=text):
                self.assertEqual(normalize_local_tts_text(text), expected)

    def test_local_synth_clamps_speed_for_short_text_and_retries_empty(self):
        import tempfile
        from types import SimpleNamespace
        import numpy as np
        from src import tts_engine

        calls = []

        class FakeOfflineTts:
            def generate(self, text, **kwargs):
                calls.append((text, kwargs.get("speed")))
                if kwargs.get("speed", 1.0) > tts_engine._LOCAL_DURATION_SCALE:
                    return SimpleNamespace(samples=np.array([], dtype=np.float32), sample_rate=24000)
                return SimpleNamespace(samples=np.full(2400, 0.2, dtype=np.float32), sample_rate=24000)

        with tempfile.TemporaryDirectory() as td:
            model_dir = self._make_model_dir(td)
            tts_engine._LOCAL_CACHE.clear()
            e = TtsEngine("local", {"model_dir": str(model_dir), "speed": 1.2, "num_steps": 4})
            with patch("src.tts_engine._create_sherpa_zipvoice", return_value=FakeOfflineTts()):
                # 短句（<=8字）直接封顶到安全校准基准（0.94），不触发高语速截断
                e.synth("已取消换胎。")
                # 较长单句（>8字）按校准后语速尝试，若返回空样本自动降回安全基准重试一次
                e.synth("当前油量三十六点八升完全够用。")
            safe = tts_engine._LOCAL_DURATION_SCALE
            expected_high = round(1.2 * safe, 4)
            self.assertEqual(calls[0][1], safe)
            self.assertEqual(calls[1][1], expected_high)
            self.assertEqual(calls[2][1], safe)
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
                    seen_assets.setdefault("texts", []).append(text)
                    return SimpleNamespace(samples=sine, sample_rate=24000)

            def fake_create(assets, num_threads):
                seen_assets["lexicons"] = [p.name for p in assets["lexicons"]]
                return FakeOfflineTts()

            tts_engine._LOCAL_CACHE.clear()
            e = TtsEngine("local", {"model_dir": str(model_dir), "radio_fx": True})
            with patch("src.tts_engine._create_sherpa_zipvoice", side_effect=fake_create):
                out_wav = e.synth("比 PB 慢 0.18s，直接 Overcut。")
            joined_text = "".join(seen_assets["texts"])
            self.assertEqual(seen_assets["lexicons"], ["lexicon.txt", "lexicon-en-us.txt", "lexicon-racing.txt"])
            self.assertIn("PB", joined_text)
            self.assertIn("Overcut", joined_text)
            self.assertIn("零点一八秒", joined_text)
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

    def test_normalize_car_and_corner_codes(self):
        from src.tts_engine import normalize_local_tts_text

        self.assertEqual(
            normalize_local_tts_text("后面那台 Porsche 911 GT3 R 追上来了", keep_racing_english=True),
            "后面那台 Porsche 九幺幺 GT3-R 追上来了",
        )
        self.assertEqual(
            normalize_local_tts_text("刚才那台 Ferrari 296 GT3 过 130R 和 103R", keep_racing_english=True),
            "刚才那台 Ferrari 二九六 GT3 过幺三零 R 和幺零三 R",
        )
        self.assertEqual(
            normalize_local_tts_text("你开这台 BMW M4 GT3 和 Mercedes AMG GT3 还有 McLaren 720S", keep_racing_english=True),
            "你开这台 BMW-M四 GT3 和 Mercedes-AMG-GT3 还有 McLaren 七二零 S",
        )

    def test_split_local_tts_chunks_preserves_punctuation_and_guards_length(self):
        from src.tts_engine import _split_local_tts_chunks, _normalized_chunk_bytes

        # 第 4 条紧急黄旗：短引导词「注意！」「好了，」与后半句自然合并，保留原标点，避免碎片化
        c4 = _split_local_tts_chunks(
            "注意！三号弯黄旗，前面三车并排打转了，走最外线绕过去，慢车在左边，好了，右边已清空！"
        )
        self.assertEqual(
            [t for t, _ in c4],
            ["注意！三号弯黄旗，", "前面三车并排打转了，", "走最外线绕过去，", "慢车在左边，", "好了，右边已清空！"],
        )

        # 第 5 条进站确认：收到与已取消换胎自然合并
        c5 = _split_local_tts_chunks("收到，已取消换胎，只加十八升油，快修关着。")
        self.assertEqual([t for t, _ in c5], ["收到，已取消换胎，", "只加十八升油，", "快修关着。"])

        # 超长无标点句必须在 C++ 硬切上限（58 字节）内提前切分且不切碎英文词
        overlong = "这圈在斯帕红水弯全油门通过之后前面那台保时捷完全跟不住尾流了"
        cl = _split_local_tts_chunks(overlong)
        self.assertGreaterEqual(len(cl), 2)
        self.assertEqual("".join(t for t, _ in cl), overlong)
        for seg, _ in cl:
            self.assertLessEqual(_normalized_chunk_bytes(seg), 58)

    def test_trim_and_join_local_chunks_strips_excess_silence_without_cutting_speech(self):
        import numpy as np
        from src.tts_engine import _join_local_audio_chunks

        sr = 24000
        lead_sil = np.zeros(int(sr * 0.25), dtype=np.float32)
        voice = np.full(int(sr * 0.30), 0.25, dtype=np.float32)
        trail_sil = np.zeros(int(sr * 0.25), dtype=np.float32)
        chunk = np.concatenate([lead_sil, voice, trail_sil])

        joined = _join_local_audio_chunks([(chunk, 0.06), (chunk, 0.0)], sr)
        # 应裁掉过长死静音，但完整保留两段语音（0.60s）+ 保护垫 + 句间停顿（总长约 0.8~0.9s，远小于 1.6s）
        self.assertGreater(joined.size, int(sr * 0.72))
        self.assertLess(joined.size, int(sr * 0.95))
        # 首尾经余弦淡入淡出，边界接近零，无拼接咔哒声
        self.assertLess(abs(float(joined[0])), 1e-4)
        self.assertLess(abs(float(joined[-1])), 1e-4)

    def test_espeak_fingerprint_detects_same_size_update_and_file_removal(self):
        import os
        import pathlib
        import tempfile
        from src.tts_engine import _data_directory_fingerprint

        with tempfile.TemporaryDirectory() as tmp:
            data = pathlib.Path(tmp)
            nested = data / "lang"
            nested.mkdir()
            p = nested / "dict"
            p.write_bytes(b"first")
            original = _data_directory_fingerprint(data)
            st = p.stat()
            p.write_bytes(b"later")
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
            updated = _data_directory_fingerprint(data)
            self.assertNotEqual(original, updated)
            p.unlink()
            self.assertNotEqual(updated, _data_directory_fingerprint(data))

    def test_synth_stream_yields_incrementally_caches_short_and_honors_cancel(self):
        import tempfile
        from types import SimpleNamespace
        import numpy as np
        from src import tts_engine

        generated: list[str] = []

        class FakeOfflineTts:
            def generate(self, text, **kwargs):
                generated.append(text)
                return SimpleNamespace(samples=np.full(2400, 0.2, dtype=np.float32), sample_rate=24000)

        with tempfile.TemporaryDirectory() as td:
            model_dir = self._make_model_dir(td)
            tts_engine._LOCAL_CACHE.clear()
            tts_engine._LOCAL_AUDIO_CACHE.clear()
            e = TtsEngine("local", {"model_dir": str(model_dir), "speed": 1.0, "num_steps": 4, "radio_fx": True})
            self.assertTrue(e.supports_streaming)
            with patch("src.tts_engine._create_sherpa_zipvoice", return_value=FakeOfflineTts()):
                # 1) 增量产出：拉取第 1 块时绝不能提前合成第 2、3 块
                gen = e.synth_stream("收到，已取消换胎，只加十八升油，快修关着。")
                first_chunk, first_sr = next(gen)
                self.assertEqual(first_sr, 24000)
                self.assertGreater(first_chunk.size, 2400)   # 首块带起播提示音
                self.assertEqual(len(generated), 1)
                rest = list(gen)
                self.assertEqual(len(rest), 2)
                self.assertEqual(len(generated), 3)

                # 2) 短句缓存命中：同一短句第二次调用 0 次推理、直接产出缓存
                generated.clear()
                cached_chunks = list(e.synth_stream("收到，已取消换胎，只加十八升油，快修关着。"))
                self.assertEqual(len(cached_chunks), 1)
                self.assertEqual(len(generated), 0)

                # 3) 中途取消：只算完第 1 块后置 cancel=True，不再推理剩余分块
                flag = {"cancel": False}
                gen2 = e.synth_stream(
                    "这圈斯帕红水弯全油门咬得太稳了，后面那台保时捷完全跟不住你的尾流，下一站去蒙扎咱们照样晚进站反超他。",
                    cancelled=lambda: flag["cancel"],
                )
                c1, _ = next(gen2)
                self.assertGreater(c1.size, 0)
                self.assertEqual(len(generated), 1)
                flag["cancel"] = True
                self.assertEqual(list(gen2), [])
                self.assertEqual(len(generated), 1)
            tts_engine._LOCAL_CACHE.clear()
            tts_engine._LOCAL_AUDIO_CACHE.clear()

    def test_player_play_stream_overlaps_synthesis_and_playback_and_stops_cleanly(self):
        import threading
        import numpy as np
        from src.player import Player

        written: list[int] = []
        stream_opened = {"count": 0, "aborted": False}
        second_started = threading.Event()
        first_written = threading.Event()

        class FakeOutputStream:
            def __init__(self, **kwargs):
                stream_opened["count"] += 1

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def write(self, data):
                written.append(len(data))
                first_written.set()
                # 给后台生产者窗口验证并发预取
                second_started.wait(timeout=0.5)

            def abort(self):
                stream_opened["aborted"] = True

        class FakeSd:
            OutputStream = FakeOutputStream

            def stop(self):
                pass

        p = Player(enabled=True)
        p.enabled = True
        p._sd = FakeSd()
        p._backend = "sounddevice"

        def chunk_gen():
            yield np.full(1024, 0.2, dtype=np.float32), 24000
            second_started.set()
            yield np.full(1024, 0.3, dtype=np.float32), 24000

        started_cb = {"called": False}
        p.play_stream(chunk_gen(), on_start=lambda: started_cb.__setitem__("called", True))
        self.assertTrue(started_cb["called"])
        self.assertEqual(stream_opened["count"], 1)   # 全程只开 1 次流，零咔哒
        self.assertTrue(first_written.is_set())
        self.assertTrue(second_started.is_set())
        self.assertEqual(sum(written), 2048)

    def test_ai_pipeline_streams_local_tts_and_checks_freshness_before_first_chunk(self):
        import numpy as np
        from src.ai_pipeline import AiPipeline, AiResult

        events: list[str] = []

        class FakeStreamingTts:
            supports_streaming = True

            def synth_stream(self, text, *, cancelled=None):
                events.append("synth_1")
                yield np.full(1200, 0.2, dtype=np.float32), 24000
                events.append("synth_2")
                yield np.full(1200, 0.2, dtype=np.float32), 24000

            def synth(self, text):
                raise AssertionError("流式模式下不应走阻塞整句 synth")

        class FakeStreamingPlayer:
            enabled = True
            supports_streaming = True

            def play_stream(self, chunks, *, on_start=None, cancelled=None):
                for idx, (arr, sr) in enumerate(chunks, 1):
                    events.append(f"play_{idx}:{arr.size}@{sr}")
                return 0.1

        pipe = AiPipeline({"ai": {"enabled": True}}, tts=FakeStreamingTts(), player=FakeStreamingPlayer())
        res = AiResult(ok=True, text="第一段，第二段。")
        pipe._maybe_speak(
            res.text,
            res,
            before_play=lambda: (events.append("freshness"), None)[1],
            cancelled=lambda: False,
        )
        # 核心时序断言：第 1 块合成完立刻过 freshness 闸并开播，随后才合成第 2 块
        self.assertEqual(events, ["synth_1", "freshness", "play_1:1200@24000", "synth_2", "play_2:1200@24000"])
        self.assertEqual(res.checks["tts"], "ok(stream)")
        self.assertIn("tts_first_chunk_ms", res.checks)


def test_local_tts_reads_chinese_speed_unit_as_spoken_words():
    from src.tts_engine import normalize_local_tts_text

    for unit in ("公里/小时", "公里 ／ 小时"):
        assert normalize_local_tts_text(f"车速119{unit}。", keep_racing_english=True) == (
            "车速一百一十九公里每小时。"
        )
