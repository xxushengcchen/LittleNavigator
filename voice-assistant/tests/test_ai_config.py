import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import yaml

from src import config


class AiConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "config.yaml").write_text(yaml.safe_dump({}), encoding="utf-8")

    def load(self):
        return config.load(self.root / "config.yaml")

    def test_defaults_are_disabled_and_local_tts_ready(self):
        cfg = self.load()
        self.assertFalse(cfg["ai"]["enabled"])
        self.assertEqual(cfg["ai"]["tts"]["adapter"], "local")
        self.assertEqual(cfg["ai"]["thinking_mode"], "off")

    def test_timeout_is_clamped_to_hard_max(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"timeout_s": 10}}), encoding="utf-8")
        self.assertEqual(self.load()["ai"]["timeout_s"], 3.0)

    def test_max_answer_chars_is_clamped(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"max_answer_chars": 200}}), encoding="utf-8")
        self.assertEqual(self.load()["ai"]["max_answer_chars"], 60)

    def test_max_tokens_is_clamped(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"max_tokens": 9999}}), encoding="utf-8")
        self.assertEqual(self.load()["ai"]["max_tokens"], 300)

    def test_tts_timeout_is_clamped(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"tts": {"timeout_s": 99}}}), encoding="utf-8")
        self.assertEqual(self.load()["ai"]["tts"]["timeout_s"], 2.5)

    def test_default_timeouts_match_v151(self):
        cfg = self.load()
        self.assertEqual(cfg["ai"]["timeout_s"], 3.0)
        self.assertEqual(cfg["ai"]["tts"]["timeout_s"], 2.5)

    def test_smaller_values_are_kept(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"timeout_s": 0.7, "max_answer_chars": 30}}),
            encoding="utf-8")
        cfg = self.load()
        self.assertEqual(cfg["ai"]["timeout_s"], 0.7)
        self.assertEqual(cfg["ai"]["max_answer_chars"], 30)

    def test_env_key_overrides_file(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"api_key": "fromfile"}}), encoding="utf-8")
        with patch.dict(os.environ, {"LITTLE_NAVIGATOR_AI_KEY": "fromenv"}):
            cfg = self.load()
        self.assertEqual(cfg["ai"]["api_key"], "fromenv")

    def test_env_absent_keeps_file_value(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"api_key": "fromfile"}}), encoding="utf-8")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LITTLE_NAVIGATOR_AI_KEY", None)
            cfg = self.load()
        self.assertEqual(cfg["ai"]["api_key"], "fromfile")

    def test_ai_learn_dir_is_set(self):
        cfg = self.load()
        self.assertIn("_ai_learn_dir", cfg)
        self.assertTrue(cfg["_ai_learn_dir"].endswith("ai_learn"))

    def test_nan_timeout_is_rejected(self):
        (self.root / "config.local.yaml").write_text(
            "ai:\n  timeout_s: .nan\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.load()

    def test_bad_tts_adapter_is_rejected(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"tts": {"adapter": "nope"}}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.load()

    def test_legacy_keys_in_local_override_do_not_crash_load(self):
        """老用户 config.local.yaml 里残留的 voice_pack / intent / ai.mode 不报错。"""
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({
                "voice_pack": {"cooldown": 4},
                "intent": {"voice_strict": True},
                "ai": {"mode": "all", "ack": {"enabled": False}},
            }), encoding="utf-8")
        cfg = self.load()
        self.assertEqual(cfg["ai"]["tts"]["adapter"], "local")

    def test_overlay_defaults(self):
        ov = self.load()["overlay"]
        self.assertFalse(ov["enabled"])
        self.assertEqual(ov["opacity"], 0.85)
        self.assertEqual(ov["corner"], "top-right")
        self.assertEqual(ov["margin"], 24)
        self.assertEqual(ov["width"], 720)
        self.assertEqual(ov["height"], 200)
        self.assertEqual(ov["toggle_key"], "Ctrl+Alt+O")

    def test_overlay_accepts_custom_values(self):
        (self.root / "config.local.yaml").write_text(yaml.safe_dump({"overlay": {
            "enabled": True, "opacity": 0.5, "corner": "bottom-left",
            "margin": 0, "width": 480, "height": 400,
            "toggle_key": "F9"}}), encoding="utf-8")
        ov = self.load()["overlay"]
        self.assertTrue(ov["enabled"])
        self.assertEqual(ov["opacity"], 0.5)
        self.assertEqual(ov["corner"], "bottom-left")
        self.assertEqual(ov["width"], 480)
        self.assertEqual(ov["height"], 400)

    def test_overlay_bad_corner_is_rejected(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"overlay": {"corner": "center"}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.load()

    def test_overlay_opacity_range_is_enforced(self):
        for bad in (0.19, 1.5, float("nan")):
            with self.subTest(opacity=bad):
                (self.root / "config.local.yaml").write_text(
                    yaml.safe_dump({"overlay": {"opacity": bad}}),
                    encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.load()

    def test_overlay_size_must_be_integer_in_range(self):
        for key, bad in (("width", 100), ("height", 100), ("margin", 401),
                         ("width", 720.5)):
            with self.subTest(key=key, value=bad):
                (self.root / "config.local.yaml").write_text(
                    yaml.safe_dump({"overlay": {key: bad}}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.load()

    def test_overlay_toggle_key_must_be_nonempty_string(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"overlay": {"toggle_key": "  "}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.load()


class AiOverrideMergeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "config.yaml").write_text(
            yaml.safe_dump({"ai": {"enabled": True, "thinking_mode": "low"}}),
            encoding="utf-8")
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"api_key": "k"}}), encoding="utf-8")

    def test_deep_merge_keeps_other_keys(self):
        cfg = config.load(self.root / "config.yaml")
        self.assertTrue(cfg["ai"]["enabled"])
        self.assertEqual(cfg["ai"]["thinking_mode"], "low")
        self.assertEqual(cfg["ai"]["api_key"], "k")
        self.assertEqual(cfg["ai"]["max_tokens"], 300)


class ConfigV152Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "config.yaml").write_text(yaml.safe_dump({}), encoding="utf-8")

    def load(self):
        return config.load(self.root / "config.yaml")

    def write_local(self, payload: dict):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump(payload, allow_unicode=True), encoding="utf-8")

    def test_thinking_mode_defaults_off(self):
        self.assertEqual(self.load()["ai"]["thinking_mode"], "off")

    def test_thinking_mode_accepts_low(self):
        self.write_local({"ai": {"thinking_mode": "low"}})
        self.assertEqual(self.load()["ai"]["thinking_mode"], "low")

    def test_bad_thinking_mode_is_rejected(self):
        for bad in ("high", "middle", "OFF", True, None):
            with self.subTest(value=bad):
                self.write_local({"ai": {"thinking_mode": bad}})
                with self.assertRaises(ValueError):
                    self.load()

    def test_overlay_xy_default_to_null(self):
        ov = self.load()["overlay"]
        self.assertIsNone(ov["x"])
        self.assertIsNone(ov["y"])

    def test_overlay_xy_accept_integers(self):
        self.write_local({"overlay": {"x": -120, "y": 4321}})
        ov = self.load()["overlay"]
        self.assertEqual(ov["x"], -120)
        self.assertEqual(ov["y"], 4321)

    def test_overlay_xy_accept_extreme_bounds(self):
        self.write_local({"overlay": {"x": -10000, "y": 10000}})
        ov = self.load()["overlay"]
        self.assertEqual(ov["x"], -10000)
        self.assertEqual(ov["y"], 10000)

    def test_overlay_xy_reject_out_of_range(self):
        for bad in (10001, -10001):
            with self.subTest(value=bad):
                self.write_local({"overlay": {"x": bad}})
                with self.assertRaises(ValueError):
                    self.load()

    def test_overlay_xy_reject_non_integer(self):
        for bad in (12.5, "3", True):
            with self.subTest(value=bad):
                self.write_local({"overlay": {"y": bad}})
                with self.assertRaises(ValueError):
                    self.load()


class LocalTtsConfigTests(unittest.TestCase):
    """本地 sherpa-onnx TTS 适配器配置校验与仓库发行配置核验。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "config.yaml").write_text(yaml.safe_dump({}), encoding="utf-8")

    def load(self):
        return config.load(self.root / "config.yaml")

    def test_local_adapter_is_accepted_with_defaults(self):
        (self.root / "config.local.yaml").write_text(
            yaml.safe_dump({"ai": {"tts": {"adapter": "local"}}}), encoding="utf-8")
        tts = self.load()["ai"]["tts"]
        self.assertEqual(tts["adapter"], "local")
        self.assertEqual(tts["num_threads"], 4)
        self.assertEqual(tts["num_steps"], 4)
        self.assertEqual(tts["speed"], 1.0)

    def test_invalid_local_tts_numbers_are_rejected(self):
        for bad in ({"num_threads": 0}, {"num_threads": True}, {"num_steps": 99},
                    {"speed": 0.2}, {"speed": float("nan")}, {"model_dir": 123}):
            with self.subTest(bad=bad):
                (self.root / "config.local.yaml").write_text(
                    yaml.safe_dump({"ai": {"tts": {"adapter": "local", **bad}}}),
                    encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.load()

    def test_shipped_configs_load_cleanly_without_voice_pack(self):
        for name in ("config.yaml", "config.example.yaml"):
            with self.subTest(name=name):
                path = config.ROOT / name
                raw = yaml.safe_load(path.read_text(encoding="utf-8"))
                self.assertNotIn("voice_pack", raw)
                self.assertNotIn("intent", raw)
                cfg = config.load(path)
                self.assertEqual(cfg["ai"]["tts"]["adapter"], "local")


if __name__ == "__main__":
    unittest.main()
