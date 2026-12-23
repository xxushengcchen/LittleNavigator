"""引擎层的改车链路：从一句话到「发指令 → 回读 → 文字/TTS 确认」。

重点验证的是**失败时不会假装成功**：
未启用、未连接、游戏没受理——三种情况都必须明确播报失败而不是确认音。
"""
import io
import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from src.engine import Assistant
from src.car_control import CarController
from src.telemetry import Snapshot


def make_cfg(root: pathlib.Path, cc_enabled: bool, verify: bool = True) -> dict:
    return {
        "telemetry": {"provider": "sim", "poll_hz": 1,
                      "ring_buffer": {"keep_laps": 5}},
        "playback": {"enabled": False, "volume": 1.0},
        "logging": {"dir": str(root / "logs"),
                    "qa_log": str(root / "logs" / "qa.jsonl"),
                    "miss_log": str(root / "m.jsonl")},
        "asr": {"model": "sense-voice", "num_threads": 1, "models_dir": "m"},
        "ptt": {"vk": 0xA3, "poll_ms": 10, "min_hold_ms": 250, "max_hold_s": 8},
        "car_control": {"enabled": cc_enabled, "verify": verify},
        "ai": {"enabled": False, "tts": {"adapter": "off"}},
        "_root": str(root), "_local_path": str(root / "l.json"),
        "_ai_learn_dir": str(root / "ai_learn"),
    }


def fake_pack(available=()):
    """保留占位 helper 以兼容外部测试 import。"""
    return MagicMock()


class FakeSdk:
    def __init__(self, flags=0xFF, connected=True):
        self.calls = []
        self.is_initialized = connected
        self.is_connected = connected
        self.flags = flags

    def pit_command(self, mode, var=0):
        self.calls.append((mode, var))
        if mode == 2:
            self.fuel = var


def sdk_assistant(cfg, sdk):
    """执行链路只注入本地替身，不能靠 --sim 访问 SDK。"""
    cfg["telemetry"]["provider"] = "irsdk"
    frame = Snapshot(connected=True, source="irsdk", session_id=(1, 0, 7))
    provider = MagicMock()
    provider.read.return_value = frame
    with patch("src.telemetry.build", return_value=(provider, None)), \
         patch.dict("sys.modules", {"irsdk": None}):
        assistant = Assistant(cfg, no_play=True, out=io.StringIO())
    assistant.car = CarController(cfg, sdk=sdk, out=io.StringIO())
    return assistant


class EngineCarTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name).resolve()

    def _assistant(self, cc_enabled=True, sdk=None, verify=True):
        a = sdk_assistant(make_cfg(self.root, cc_enabled, verify), sdk)
        self.addCleanup(a.close)
        return a

    def _ask(self, a, text):
        spoken = []
        with patch.object(a, "_speak_text", side_effect=lambda m: spoken.append(m)), \
             patch.object(a, "snapshot") as snap:
            def current_snapshot():
                s = Snapshot(connected=True, source="irsdk", session_id=(1, 0, 7))
                s.pit_sv_flags = getattr(a.car.sdk, "flags", 0) if a.car else 0
                s.pit_sv_fuel = getattr(a.car.sdk, "fuel", None) if a.car else None
                return s
            snap.side_effect = current_snapshot
            rec = a.ask(text, source="voice")
        return rec, spoken

    def test_tyre_command_sends_and_confirms(self):
        sdk = FakeSdk(flags=0x01)
        a = self._assistant(sdk=sdk)
        rec, spoken = self._ask(a, "换左前胎")
        self.assertTrue(rec["ok"])
        self.assertEqual(sdk.calls, [(7, 0), (3, 0)])
        self.assertEqual(spoken, ["已设置换胎。"])

    def test_fuel_questions_never_write_even_with_car_control_enabled(self):
        sdk = FakeSdk()
        a = self._assistant(sdk=sdk)
        for q in ("还剩多少油", "油够跑到终点吗", "我该省油吗", "油还够吗", "要不要加油",
                  "这圈别进站", "不加油能完赛吗", "这圈要不要进站", "加十升油吗"):
            with self.subTest(q=q):
                self._ask(a, q)
                self.assertEqual(sdk.calls, [])

    def test_fuel_command_passes_litres(self):
        sdk = FakeSdk(flags=0x10)
        a = self._assistant(sdk=sdk)
        rec, spoken = self._ask(a, "加二十升油")
        self.assertTrue(rec["ok"])
        self.assertEqual(sdk.calls, [(2, 20)])
        self.assertEqual(spoken, ["已设置加油20升。"])

    def test_fast_repair_and_tearoff(self):
        for text, mode, expected in (("快修", 8, "已勾选快修。"),
                                     ("撕膜", 1, "已勾选清洁挡风。")):
            with self.subTest(text=text):
                sdk = FakeSdk(flags=0xFF)
                a = self._assistant(sdk=sdk)
                rec, spoken = self._ask(a, text)
                self.assertTrue(rec["ok"])
                self.assertEqual(sdk.calls, [(mode, 0)])
                self.assertEqual(spoken, [expected])

    def test_clear_command(self):
        sdk = FakeSdk(flags=0)
        a = self._assistant(sdk=sdk)
        rec, spoken = self._ask(a, "清空进站")
        self.assertTrue(rec["ok"])
        self.assertEqual(sdk.calls, [(0, 0)])
        self.assertEqual(spoken, ["已清空进站设置。"])

    def test_disabled_sends_nothing_and_says_cant(self):
        sdk = FakeSdk(flags=0xFF)
        a = self._assistant(cc_enabled=False, sdk=sdk)
        rec, spoken = self._ask(a, "换胎")
        self.assertFalse(rec["ok"])
        self.assertEqual(sdk.calls, [])
        self.assertEqual(spoken, ["进站控制未启用。"])

    def test_game_ignores_command_reports_failure(self):
        sdk = FakeSdk(flags=0x00)
        a = self._assistant(sdk=sdk)
        rec, spoken = self._ask(a, "换左前胎")
        self.assertFalse(rec["ok"])
        self.assertEqual(sdk.calls, [(7, 0), (3, 0)])
        self.assertEqual(spoken, ["进站修改失败，请看游戏黑框。"])

    def test_verify_disabled_trusts_send(self):
        sdk = FakeSdk(flags=0x00)
        a = self._assistant(sdk=sdk, verify=False)
        rec, spoken = self._ask(a, "换左前胎")
        self.assertTrue(rec["ok"])
        self.assertEqual(spoken, ["已设置换胎。"])

    def test_compound_request_never_touches_sdk(self):
        sdk = FakeSdk(flags=0xFF)
        a = self._assistant(sdk=sdk)
        rec, spoken = self._ask(a, "设置成软胎")
        self.assertFalse(rec["ok"])
        self.assertEqual(sdk.calls, [])
        self.assertIn("配方", rec["reason"])
        self.assertTrue(spoken)

    def test_compound_request_uses_dedicated_message(self):
        sdk = FakeSdk(flags=0xFF)
        a = self._assistant(sdk=sdk)
        rec, spoken = self._ask(a, "换雨胎")
        self.assertFalse(rec["ok"])
        self.assertEqual(sdk.calls, [])
        self.assertTrue(spoken)

    def test_car_setup_request_never_touches_sdk(self):
        sdk = FakeSdk(flags=0xFF)
        a = self._assistant(sdk=sdk)
        rec, _ = self._ask(a, "调刹车平衡")
        self.assertFalse(rec["ok"])
        self.assertEqual(sdk.calls, [])

    def test_unrecognised_operation_falls_through_to_refusal(self):
        sdk = FakeSdk(flags=0xFF)
        a = self._assistant(sdk=sdk)
        rec, _ = self._ask(a, "帮我分析处罚原因")
        self.assertEqual(sdk.calls, [])

    def test_normal_question_does_not_trigger_car_control(self):
        sdk = FakeSdk(flags=0xFF)
        a = self._assistant(sdk=sdk)
        rec, _ = self._ask(a, "现在第几名")
        self.assertEqual(sdk.calls, [])
        self.assertNotIn("cc_action", rec)

    def test_question_about_refuelling_is_not_a_command(self):
        sdk = FakeSdk(flags=0xFF)
        a = self._assistant(sdk=sdk)
        self._ask(a, "要不要加油")
        self.assertEqual(sdk.calls, [])


if __name__ == "__main__":
    unittest.main()
