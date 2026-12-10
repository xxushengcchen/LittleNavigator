"""前端 UI/UX 精简架构回归测试（8 页结构、无知识库、无旧语音包、无 ducking）。"""
from __future__ import annotations

import pathlib
import unittest

STATIC = pathlib.Path(__file__).resolve().parents[1] / "app" / "static"
HTML = STATIC / "index.html"
JS = STATIC / "app.js"
CSS = STATIC / "app.css"


class StreamlinedUiContractTests(unittest.TestCase):
    def test_eight_pages_present_and_legacy_pages_removed(self):
        html = HTML.read_text(encoding="utf-8")
        for nav_id in ("dash", "log", "stats", "asr", "tts", "ai", "pit", "debug"):
            self.assertIn(f'data-nav="{nav_id}"', html)
            self.assertIn(f'id="ira-panel-{nav_id}"', html)
        for removed in ("knowledge", "pack", "route", "model"):
            self.assertNotIn(f'data-nav="{removed}"', html)
            self.assertNotIn(f'id="ira-panel-{removed}"', html)
        self.assertNotIn("知识库", html)

    def test_css_and_js_have_no_knowledge_base_or_voicepack_remnants(self):
        js = JS.read_text(encoding="utf-8")
        css = CSS.read_text(encoding="utf-8")
        self.assertNotIn("/api/knowledge", js)
        self.assertNotIn("/api/play", js)
        self.assertNotIn("intents_examples.yaml", js)
        self.assertNotIn("SPCC_YELOUT", js)
        self.assertNotIn("ducking", js)
        self.assertNotIn(".kb-grid", css)
        self.assertNotIn(".kb-matrix", css)

    def test_unified_tts_panel_has_local_zipvoice_and_audio_output(self):
        js = JS.read_text(encoding="utf-8")
        self.assertIn("本地离线 ZipVoice", js)
        self.assertIn("data-tts-choice", js)
        self.assertIn("ira-tts-sample", js)
        self.assertIn("ira-vol", js)
        self.assertIn("ira-outdev2", js)
        self.assertIn("/api/ai/tts/test", js)

    def test_close_dialog_is_accessible_and_wired(self):
        js = JS.read_text(encoding="utf-8")
        self.assertIn('role="dialog"', js)
        self.assertIn('aria-modal="true"', js)
        self.assertIn("ln-close-tray", js)
        self.assertIn("ln-close-quit", js)
        self.assertIn("window.__lnClosePrompt", js)
        self.assertIn("openCloseDialog", js)

    def test_chinese_layer_labels_and_saved_url_guard_preserved(self):
        js = JS.read_text(encoding="utf-8")
        for code in ("ai_model", "ai_learn", "car_control", "safety", "segment_full_split"):
            self.assertIn(f"{code}:", js)
        self.assertIn("committedUrl", js)
        self.assertIn("地址还没保存", js)
        self.assertIn("__custom__", js)


if __name__ == "__main__":
    unittest.main()
