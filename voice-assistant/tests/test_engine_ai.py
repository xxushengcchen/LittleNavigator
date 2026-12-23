"""引擎层 AI + 本地离线 TTS + 红线拦截回归测试（无预录语音包架构）。"""
import io
import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from src.ai_pipeline import AiResult
from src.engine import Assistant
from src.query_class import QueryKind


def make_cfg(root: pathlib.Path, ai_enabled: bool = True, **ai) -> dict:
    cfg = {
        "telemetry": {"provider": "sim", "poll_hz": 1,
                      "ring_buffer": {"keep_laps": 5}},
        "playback": {"enabled": False, "volume": 1.0},
        "logging": {"dir": str(root / "logs"),
                    "qa_log": str(root / "logs" / "qa.jsonl"),
                    "miss_log": str(root / "miss.jsonl")},
        "asr": {"model": "sense-voice", "num_threads": 1, "models_dir": "m"},
        "ptt": {"vk": 0xA3, "poll_ms": 10, "min_hold_ms": 250, "max_hold_s": 8},
        "car_control": {"enabled": False, "verify": True},
        "ai": {"enabled": ai_enabled, "thinking_mode": "off",
               "base_url": "http://x", "api_key": "k", "model": "m",
               "timeout_s": 2.0, "max_tokens": 300, "max_answer_chars": 60,
               "rate_limit_per_min": 6,
               "tts": {"adapter": "off"}},
        "_root": str(root), "_local_path": str(root / "l.json"),
        "_ai_learn_dir": str(root / "ai_learn"),
    }
    cfg["ai"].update(ai)
    return cfg


def fake_pack(*_args, **_kwargs):
    return MagicMock()


class AssistantAiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name).resolve()

    def _assistant(self, ai_enabled=True, **ai):
        a = Assistant(make_cfg(self.root, ai_enabled, **ai),
                      no_play=True, out=io.StringIO())
        self.addCleanup(a.close)
        return a

    def test_boots_cleanly_without_any_voice_pack(self):
        a = self._assistant(ai_enabled=False)
        self.assertFalse(hasattr(a, "pack"))
        self.assertFalse(hasattr(a, "picker"))

    def test_ai_disabled_means_no_pipeline(self):
        a = self._assistant(ai_enabled=False)
        self.assertFalse(a.ai_enabled)
        self.assertIsNone(a.ai)

    def test_ai_enabled_builds_pipeline(self):
        a = self._assistant(ai_enabled=True)
        self.assertTrue(a.ai_enabled)
        self.assertIsNotNone(a.ai)

    def test_ai_status_reports_disabled(self):
        a = self._assistant(ai_enabled=False)
        s = a.ai_status()
        self.assertFalse(s["enabled"])
        self.assertFalse(s["available"])

    def test_safety_and_lap_gap_blocked_locally(self):
        a = self._assistant(ai_enabled=True)
        for q in ("为什么给我黑旗", "现在几点了", "前车领先我几圈"):
            with self.subTest(q=q):
                rec = a.ask(q, source="voice")
                self.assertFalse(rec["ok"])
                self.assertFalse(rec.get("ai_eligible", False))
                self.assertEqual(rec["layer"], "safety")

    def test_full_split_refused_locally_even_when_ai_enabled(self):
        a = self._assistant(ai_enabled=True)
        rec = a.ask("报一下全部分段用时", source="voice")
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["layer"], "segment_full_split")
        self.assertFalse(rec.get("ai_eligible", False))

    def test_normal_racing_question_marks_ai_eligible(self):
        a = self._assistant(ai_enabled=True)
        rec = a.ask("我上一圈为什么慢了", source="voice")
        self.assertTrue(rec["ai_eligible"])
        self.assertEqual(rec["layer"], "ai_pending")

    def test_normal_question_when_ai_disabled_gives_clear_error(self):
        a = self._assistant(ai_enabled=False)
        rec = a.ask("我上一圈为什么慢了", source="voice")
        self.assertFalse(rec["ok"])
        self.assertFalse(rec.get("ai_eligible", False))
        self.assertEqual(rec["layer"], "ai_unconfigured")
        self.assertIn("AI 工程师", rec["reason"])

    def test_ask_ai_updates_live_and_logs(self):
        a = self._assistant(ai_enabled=True)
        a.ai.handle = MagicMock(return_value=AiResult(
            ok=True, text="油量还够跑五圈。", source="model",
            checks={"tts": "ok"}, latency_ms=420))
        rec = a.ask_ai("油还够吗", QueryKind.ANALYSIS, source="voice")
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["ai_text"], "油量还够跑五圈。")
        self.assertEqual(rec["layer"], "ai_model")
        self.assertEqual(a.live["state"], "answer")
        self.assertEqual(a.live["answer"], "油量还够跑五圈。")

    def test_local_tts_status_reports_missing_model_cleanly(self):
        a = self._assistant(ai_enabled=False, tts={"adapter": "local"})
        st = a.tts_status()
        self.assertEqual(st["adapter"], "local")
        self.assertFalse(st["ready"])
        self.assertTrue(st["error"])

    def test_explain_returns_three_stage_preview(self):
        a = self._assistant(ai_enabled=True, tts={"adapter": "local"})
        tr = a.explain("我上一圈为什么慢了")
        self.assertEqual(tr["route"], "ai")
        self.assertEqual(tr["precheck"]["state"], "hit")
        self.assertEqual(tr["ai_check"]["state"], "hit")
        self.assertIn("snapshot", tr)

        fuel = a.explain("油还够跑完吗")
        self.assertEqual(fuel["route"], "local_fuel")
        self.assertEqual(fuel["ai_check"]["state"], "skip")
        self.assertIn("够完赛", fuel["precheck"]["detail"])

        tr_cc = a.explain("帮我取消换胎")
        self.assertEqual(tr_cc["route"], "car_control")
        self.assertEqual(tr_cc["ai_check"]["state"], "skip")

        tr_safe = a.explain("为什么给我黑旗")
        self.assertEqual(tr_safe["route"], "safety")
        self.assertEqual(tr_safe["precheck"]["state"], "miss")


if __name__ == "__main__":
    unittest.main()
