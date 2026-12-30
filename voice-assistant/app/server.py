"""语音助手本地服务：把 src/engine.py 包成 HTTP API。

前端就是 UI 定稿稿（app/static/index.html），由浏览器打开。

    python -m app.server                # 按 config.yaml 连真游戏
    python -m app.server --sim          # 模拟遥测，没开游戏也能玩
    python -m app.server --no-browser   # 不自动开浏览器

接口一览（全部 JSON，UTF-8）：
    GET  /api/state                 状态快照（连接/PTT/AI/TTS/遥测/最近问答）
    GET  /api/overlay               游戏内 Overlay：配置摘要 + 实时识别/回答
    POST /api/overlay/toggle        运行时显示/隐藏 Overlay（不改配置）
    POST /api/overlay/layout_mode   进入/退出布局模式（拖动/缩放）
    POST /api/overlay/layout        运行时移动/缩放并写回配置
    GET  /overlay                   游戏内 Overlay 页面（无边框透明窗口用）
    GET  /api/log?limit=50          问答记录 + 未成功清单
    GET  /api/stats                 本场统计
    GET  /api/devices               音频设备清单
    POST /api/ask   {text, play}    预检或执行一句
    POST /api/listen {running}      开/关 PTT 监听
    POST /api/ptt/simulate {seconds, level_only?} 仅本地测电平或转写，不执行
    POST /api/config {patch}        改设定（写 config.local.yaml）
    POST /api/ai/tts/test {text?, local_voice?}   试听语音合成
"""
from __future__ import annotations

import argparse
import collections
import io
import json
import os
import pathlib
import re
import socketserver
import sys
import threading
import time
import webbrowser
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, unquote

ROOT = pathlib.Path(__file__).resolve().parents[1]        # voice-assistant/
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from src import config as cfg_mod           # noqa: E402
from src.engine import Assistant            # noqa: E402
from src.feedback import Feedback           # noqa: E402
from src.http_transport import URL_CREDENTIAL_ERROR, url_contains_credentials  # noqa: E402
from src.listener import PttListener, check_input_device, resolve_vk  # noqa: E402
from src.query_class import classify        # noqa: E402
from src.updates import check_for_update    # noqa: E402

STATIC_DIR = pathlib.Path(__file__).resolve().parent / "static"

# ====================================================================== Overlay
# 游戏内 Overlay 是 v1.5.1 新增的第二窗口（app/desktop.py 创建）。
# 配置项由 src/config.py 的 overlay 段提供；这里再做一层防御式默认值：
# 配置层还没升级（或用户 config.local.yaml 只写了半段）时，
# 接口和窗口都不能因为缺字段而崩。
OVERLAY_DEFAULTS: dict = {
    "enabled": False,
    "opacity": 0.85,          # 0.3–1.0
    "corner": "top-right",    # top-left | top-right | bottom-left | bottom-right
    "margin": 24,
    "width": 720,
    "height": 200,
    "toggle_key": "Ctrl+Alt+O",
    # v1.5.2：绝对坐标（布局模式拖出来的位置）。null = 按 corner+margin 排。
    "x": None,
    "y": None,
}
OVERLAY_CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
OVERLAY_LIVE_STATES = ("idle", "thinking", "answer", "error")
# 布局接口能改的字段：位置 + 尺寸。
OVERLAY_LAYOUT_KEYS = ("x", "y", "width", "height")
# 绝对坐标的硬护栏（与 src/config.py 的 validate 同口径）。
OVERLAY_COORD_LIMIT = 10000


def overlay_settings(cfg: dict | None) -> dict:
    """把配置里的 overlay 段补齐并做类型收敛。"""
    raw = cfg.get("overlay") if isinstance(cfg, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    out = dict(OVERLAY_DEFAULTS)
    for key, default in OVERLAY_DEFAULTS.items():
        if key not in raw:
            continue
        value = raw[key]
        if isinstance(default, bool):
            if isinstance(value, bool):
                out[key] = value
        elif isinstance(default, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            out[key] = float(value) if isinstance(default, float) else int(value)
        elif isinstance(default, str):
            if isinstance(value, str) and value:
                out[key] = value
    if out["corner"] not in OVERLAY_CORNERS:
        out["corner"] = OVERLAY_DEFAULTS["corner"]
    # 只做防崩护栏，真正的取值范围由 src/config.py 的 validate() 负责。
    out["opacity"] = min(1.0, max(0.05, float(out["opacity"])))
    out["margin"] = max(0, min(int(out["margin"]), 512))
    out["width"] = max(240, min(int(out["width"]), 4096))
    out["height"] = max(80, min(int(out["height"]), 2160))
    # 绝对坐标：null（按角落排）或整数。非法的值一律回落到 null，
    # 让窗口按 corner+margin 出现，而不是跑到 −99999 那种看不见的地方。
    for key in ("x", "y"):
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            out[key] = max(-OVERLAY_COORD_LIMIT, min(int(value), OVERLAY_COORD_LIMIT))
        else:
            out[key] = None
    return out


def _version_file() -> pathlib.Path:
    """版本号文件：源码运行在项目根；打包后可能在 exe 旁或 _internal 里。"""
    cands = [cfg_mod.runtime_dir() / "VERSION",
             pathlib.Path(__file__).resolve().parents[1] / "VERSION"]
    for c in cands:
        if c.exists():
            return c
    return cands[-1]


VERSION_FILE = _version_file()


def app_version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


class RingLog(io.TextIOBase):
    """既打到控制台，又留最近 300 行给界面看。"""

    def __init__(self, keep: int = 300):
        self.lines: collections.deque[str] = collections.deque(maxlen=keep)

    def write(self, s: str) -> int:
        try:
            sys.stdout.write(s)
        except UnicodeEncodeError:
            # 控制台编码不兼容（中文 Windows 的 GBK 控制台）时也别把程序写崩
            enc = sys.stdout.encoding or "utf-8"
            sys.stdout.write(s.encode(enc, "replace").decode(enc, "replace"))
        except Exception:  # noqa: BLE001
            pass
        for line in s.splitlines():
            if line.strip():
                self.lines.append(line.rstrip())
        return len(s)

    def flush(self) -> None:
        sys.stdout.flush()

    def tail(self, n: int = 60) -> list[str]:
        return list(self.lines)[-n:]


class Service:
    """应用状态都挂在这里；HTTP handler 只是薄薄一层。"""

    def __init__(self, cfg_path: str | None = None, sim: bool = False,
                 sim_advance: bool = False):
        self.lock = threading.RLock()
        self.listener_lock = threading.RLock()
        self.api_token = secrets.token_urlsafe(32)
        self.log = RingLog()
        self.cfg_path = cfg_path
        self.cfg = cfg_mod.load(cfg_path)
        self.sim = sim or self.cfg["telemetry"]["provider"] == "sim"
        self.asst = Assistant(self.cfg, force_sim=sim, sim_advance=sim_advance,
                                  out=self.log)
        self.asr = None
        self.listener: PttListener | None = None
        self.listener_err: str | None = None
        self.started_at = time.time()
        self.last_ask: dict | None = None
        self.quit_requested = False
        self.desktop_mode = False        # 原生窗口模式（app.desktop 里置 True）
        self.overlay_controller = None   # app.desktop 注入的游戏内 Overlay 窗口控制器
        # 布局模式状态：控制器支持回读时以它为准（见 overlay_layout_mode）。
        self._overlay_layout_mode = False
        self.qa_log = self.asst.qa_log
        self.miss_log = self.asst.miss_log
        self.feedback = Feedback(self.asst.log_dir, app_version())

    # ---------------------------------------------------------------- 语音输入
    def asr_model(self) -> str:
        return self.cfg.get("asr", {}).get("model", "sense-voice")

    def ensure_asr(self):
        if self.asr is not None:
            return self.asr
        from tools.asr_models import load as load_asr

        with self.lock:
            if self.asr is None:
                loaded = load_asr(self.asr_model(),
                                    num_threads=self.cfg.get("asr", {}).get("num_threads", 4),
                                    models_root=cfg_mod.resolve(self.cfg, self.cfg["asr"]["models_dir"]))
                loaded.warmup()
                self.asr = loaded
                tts = getattr(self.asst, "tts", None)
                if getattr(tts, "supports_streaming", False) is True:
                    threading.Thread(
                        target=tts.warmup, name="tts-warmup", daemon=True,
                    ).start()
        return self.asr

    def start_listener_on_launch(self, *, no_listen: bool) -> None:
        if no_listen or not self.cfg["ui"]["auto_listen"]:
            return
        r = self.start_listener()
        print(f"PTT 监听：{'已启动' if r.get('running') else '未启动（' + str(r.get('error')) + '）'}")

    def start_listener(self) -> dict:
        with self.listener_lock:
            return self._start_listener()

    def _start_listener(self) -> dict:
        if self.listener is not None and self.listener.running:
            return {"running": True}
        err = check_input_device(self.cfg.get("ptt", {}).get("input_device"))
        if err:
            self.listener_err = err
            return {"running": False, "error": err}
        try:
            self.ensure_asr()
        except Exception as exc:  # noqa: BLE001
            self.listener_err = f"ASR 载入失败：{exc}"
            return {"running": False, "error": self.listener_err}

        def on_result(text: str, meta: dict) -> None:
            rec = self.asst.ask(text, source="voice", extra=meta)
            self.last_ask = rec
            self._maybe_ai(rec, text, source="voice")

        self.listener = PttListener(self.asr, self.cfg, on_result,
                                    is_busy=self.asst.ptt_output_busy,
                                    on_press=self.asst.begin_user_radio,
                                    capture_context=getattr(self.asst, "capture_context", None),
                                    out=self.log)
        self.listener.start()
        self.listener_err = None
        return {"running": True}

    def _maybe_ai(self, rec: dict, text: str, *, source: str) -> dict:
        """本地预检放行后，锁外转交 AI 比赛工程师 + TTS 合成播报。"""
        if not rec.get("ai_eligible"):
            return rec
        try:
            from src.query_class import QueryKind
            kind = QueryKind(rec.get("kind") or QueryKind.UNKNOWN.value)
            ai_rec = self.asst.ask_ai(text, kind, source=source, extra=rec)
            if self.last_ask is rec:
                self.last_ask = ai_rec
            return ai_rec
        except Exception as exc:       # noqa: BLE001
            reason = "AI 问答失败，请检查模型设置后重试"
            self.log.write(f"{reason}（{type(exc).__name__}）\n")
            failed = {"q": text, "source": source, "ok": False, "layer": "ai_error", "reason": reason}
            if self.last_ask is rec:
                self.last_ask = failed
                self.asst._live(state="error", answer="", error=reason)
            return failed

    def stop_listener(self) -> dict:
        with self.listener_lock:
            if self.listener is not None:
                self.asst.cancel_ai()
                self.asst.player.stop()
                if not self.listener.stop():
                    return {"running": True, "error": "监听正在结束，请稍后重试"}
                self.listener = None
            return {"running": False}

    def close(self):
        self.quit_requested = True
        self.stop_listener()
        self.asst.close()
        from src.wheel import close_input
        close_input()

    def capture_ptt(self,kind,timeout):
        with self.listener_lock:
            running=bool(self.listener and self.listener.running)
            if running and self.stop_listener().get('running'):
                raise ValueError('监听尚未停止，请稍后重试')
            try:
                if kind=='wheel':
                    from src.wheel import get_input
                    return get_input().capture(timeout)
                if kind!='keyboard':raise ValueError('未知输入类型')
                from src.listener import capture_key
                got=capture_key(timeout)
                if not got:raise ValueError('超时未检测到按键')
                return {**got,'binding':None}
            finally:
                if running:self.start_listener()

    def simulate_ptt(self, seconds: float = 2.0, *, level_only: bool = False) -> dict:
        """只测本机输入，不启动监听线程，不向正式提问队列投递。"""
        if (isinstance(seconds, bool) or not isinstance(seconds, (float, int))
                or not 0.3 <= seconds <= 10):
            raise ValueError("录音测试时长必须为 0.3–10 秒")
        with self.listener_lock:
            listener = self.listener
            if self.asst.ptt_output_busy() or self.asst.player.streaming:
                return {"error": "播报结束后再测试麦克风",
                        "running": bool(listener and listener.running)}
            if not listener or not listener.running:
                # 临时实例不需要方向盘或热键，也不注册有副作用的正式回调。
                cfg = {**self.cfg, "ptt": {**self.cfg["ptt"], "binding": None}}
                listener = PttListener(None if level_only else self.ensure_asr(),
                                       cfg, lambda *_: None, is_busy=self.asst.ptt_output_busy,
                                       out=self.log)
            result = listener.test_input(seconds, level_only=level_only)
            return {**result, "running": bool(self.listener and self.listener.running),
                    "simulated_seconds": seconds}

    # ---------------------------------------------------------------- 状态
    def ptt_state(self) -> str:
        if self.asst.busy or getattr(getattr(self.asst, "player", None), "streaming", False) is True:
            return "speaking"
        if self.listener is None:
            return "off"
        return self.listener.state

    def state(self) -> dict:
        from src.wheel import binding_label
        snap = self.asst.snapshot()
        listener_stats = dict(self.listener.stats) if self.listener else None
        return {
            "now": time.strftime("%H:%M:%S"),
            "uptime_s": round(time.time() - self.started_at),
            "sim": self.sim,
            "desktop": self.desktop_mode,
            "app": {"version": app_version(),
                    "feedback_available": Feedback.available(),
                    "author": "xushengchen from Moondrop-Dox Racing"},
            "telemetry": self.asst.snapshot_fields(snap),
            "ptt": {
                "state": self.ptt_state(),
                "running": bool(self.listener and self.listener.running),
                "error": self.listener_err or (self.listener.error if self.listener else None),
                "vk": f"0x{resolve_vk(self.cfg.get('ptt', {}).get('vk', 0xA3)):02X}",
                "binding": self.cfg['ptt'].get('binding'),
                "binding_label": binding_label(self.cfg['ptt'].get('binding'), resolve_vk(self.cfg['ptt']['vk'])),
                "min_hold_ms": self.cfg.get("ptt", {}).get("min_hold_ms", 250),
                "stats": listener_stats,
                "last": (self.listener.last if self.listener else None),
            },
            "asr": {
                "model": self.asr_model(),
                "loaded": self.asr is not None,
                "load_sec": round(getattr(self.asr, "load_sec", 0.0), 2) if self.asr else None,
            },
            "tts": self.asst.tts_status(),
            "car_control": self.asst.car_control_status(),
            "ai": {**self.asst.ai_status(),
                   "last_text": (self.last_ask or {}).get("ai_text"),
                   "last_source": (self.last_ask or {}).get("ai_source")},
            "last": self.last_ask or (self.asst.history[-1] if self.asst.history else None),
            "overlay": self.overlay_state(),
            "config": {**self.asst.config_view(),
                       "ui": {"theme": self.cfg["ui"]["theme"],
                              "auto_listen": self.cfg["ui"]["auto_listen"]},
                       "proactive_radio": {"enabled": self.cfg["proactive_radio"]["enabled"]}},
        }

    # ---------------------------------------------------------------- Overlay
    def overlay_live(self) -> dict:
        """实时识别/回答状态。T1 的 Assistant.live 未就绪时回落到 idle。"""
        live = getattr(self.asst, "live", None)
        live = live if isinstance(live, dict) else {}
        state = live.get("state")
        if state not in OVERLAY_LIVE_STATES:
            state = "idle"

        def text(key: str) -> str:
            value = live.get(key)
            return "" if value is None else str(value)

        return {"heard": text("heard"), "state": state,
                "answer": text("answer"), "error": text("error")}

    def overlay_state(self) -> dict:
        """GET /api/overlay：配置摘要 + 控制器可用性 + 实时状态。"""
        settings = overlay_settings(getattr(self, "cfg", {}))
        controller = getattr(self, "overlay_controller", None)
        summary = {
            "available": controller is not None,
            "enabled": settings["enabled"],
            "opacity": settings["opacity"],
            "corner": settings["corner"],
            "margin": settings["margin"],
            "width": settings["width"],
            "height": settings["height"],
            # v1.5.2：绝对坐标与布局模式，供设置页回填。
            "x": settings["x"],
            "y": settings["y"],
            "layout_mode": self.overlay_layout_mode(),
            "toggle_key": settings["toggle_key"],
            "visible": None,
            "live": self.overlay_live(),
        }
        if controller is not None:
            try:
                summary["visible"] = bool(getattr(controller, "visible", False))
            except Exception:  # noqa: BLE001 - 控制器异常不能拖垮状态接口
                summary["visible"] = None
        return summary

    def overlay_layout_mode(self) -> bool:
        """当前是否处于「布局模式」（可拖动/缩放，关掉点击穿透）。

        优先问控制器（T3 的 OverlayController 会带 `layout_mode` 属性）；
        控制器没有这个属性时回落到本服务记下的最近一次设置，保证
        浏览器模式 / 老控制器下接口仍然可用。
        """
        controller = getattr(self, "overlay_controller", None)
        if controller is not None:
            try:
                value = getattr(controller, "layout_mode", None)
            except Exception:  # noqa: BLE001 - 控制器异常不能拖垮状态接口
                value = None
            if isinstance(value, bool):
                return value
        return bool(getattr(self, "_overlay_layout_mode", False))

    def set_overlay_layout_mode(self, enabled: bool) -> dict:
        """POST /api/overlay/layout_mode：进入/退出 Overlay 布局模式。"""
        enabled = bool(enabled)
        controller = getattr(self, "overlay_controller", None)
        if controller is None:
            return {"ok": False, "available": False, "layout_mode": enabled,
                    "error": "游戏内 Overlay 不可用（浏览器模式或 --no-window）"}
        setter = getattr(controller, "set_layout_mode", None)
        if not callable(setter):
            return {"ok": False, "available": True,
                    "layout_mode": self.overlay_layout_mode(),
                    "error": "当前 Overlay 版本不支持布局模式"}
        try:
            result = setter(enabled)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "available": True,
                    "layout_mode": self.overlay_layout_mode(),
                    "error": f"{type(exc).__name__}: {exc}"}
        effective = result if isinstance(result, bool) else None
        if effective is None:
            try:
                observed = getattr(controller, "layout_mode", None)
            except Exception:  # noqa: BLE001
                observed = None
            effective = observed if isinstance(observed, bool) else enabled
        self._overlay_layout_mode = effective
        return {"ok": True, "available": True, "layout_mode": effective}

    def set_overlay_layout(self, body: dict) -> dict:
        """POST /api/overlay/layout：运行时移动/缩放 Overlay，并写盘保留。

        落盘走 configure（复用它的校验和白名单），把 x/y/width/height 写进
        config.local.yaml；窗口侧由 `_apply_overlay_live` 调
        `controller.set_bounds(...)` 生效（T3 提供，缺失时降级）。
        """
        if not isinstance(body, dict):
            raise ValueError("布局请求必须为 JSON 对象")
        values = {key: body.get(key) for key in OVERLAY_LAYOUT_KEYS if key in body}
        if not values:
            raise ValueError("缺少布局字段（x / y / width / height）")
        saved = self.configure({"overlay": values})
        if not isinstance(saved, dict) or not saved.get("ok"):
            return {"ok": False, "saved": False,
                    "error": (saved or {}).get("error") or "布局保存失败"}
        settings = overlay_settings(getattr(self, "cfg", {}))
        result = {"ok": True, "saved": bool(saved.get("saved")),
                  "x": settings["x"], "y": settings["y"],
                  "width": settings["width"], "height": settings["height"]}
        applied = saved.get("applied_overlay")
        if isinstance(applied, dict) and applied:
            result["applied"] = applied
        return result

    def _overlay_rect_logical(self, controller) -> dict:
        """把原生窗口矩形换算成配置用的逻辑坐标（DPI 已考虑）。"""
        rect = controller.read_window_rect()
        scale = getattr(controller, "_dpi_scale", lambda: 1.0)() or 1.0
        return {
            "x": int(round(rect["left"] / scale)),
            "y": int(round(rect["top"] / scale)),
            "width": int(round(rect["width"] / scale)),
            "height": int(round(rect["height"] / scale)),
        }

    def drag_overlay(self, kind: str) -> dict:
        """POST /api/overlay/drag：原生窗口拖动/缩放。

        页面不再用 screenX 算几何（WebView2 的坐标在移动中不可靠，实测拖不动）；
        直接走 Win32 的 WM_NCLBUTTONDOWN，松手后把实际矩形写回配置。
        """
        controller = getattr(self, "overlay_controller", None)
        if controller is None:
            return {"ok": False, "available": False,
                    "error": "游戏内 Overlay 不可用（浏览器模式或 --no-window）"}
        kind = str(kind or "move")
        if kind not in ("move", "resize"):
            raise ValueError("kind 必须是 move 或 resize")
        begin = getattr(controller,
                        "begin_resize" if kind == "resize" else "begin_move",
                        None)
        if not callable(begin):
            return {"ok": False, "available": True,
                    "error": "当前版本不支持原生拖动"}
        begin()
        rect = self._overlay_rect_logical(controller)
        saved = self.configure({"overlay": rect})
        rect["ok"] = True
        rect["kind"] = kind
        rect["saved"] = bool((saved or {}).get("saved"))
        return rect

    def fit_overlay(self, body: dict) -> dict:
        """POST /api/overlay/fit：按内容高度自动撑高窗口，防止回答溢出。"""
        controller = getattr(self, "overlay_controller", None)
        if controller is None:
            return {"ok": False, "available": False,
                    "error": "游戏内 Overlay 不可用"}
        if not isinstance(body, dict):
            raise ValueError("适配请求必须为 JSON 对象")
        try:
            height = int(body.get("height"))
        except (TypeError, ValueError):
            raise ValueError("height 必须是整数")
        fit = getattr(controller, "fit_height", None)
        if not callable(fit):
            return {"ok": False, "available": True,
                    "error": "当前版本不支持自动适配"}
        rect = self._overlay_rect_logical(controller)
        rect["height"] = max(140, min(400, height))
        fit(rect["height"])
        actual = self._overlay_rect_logical(controller)
        saved = self.configure({"overlay": actual})
        actual["ok"] = True
        actual["saved"] = bool((saved or {}).get("saved"))
        return actual

    def toggle_overlay(self) -> dict:
        """POST /api/overlay/toggle：运行时显示/隐藏，不动配置。"""
        controller = getattr(self, "overlay_controller", None)
        if controller is None:
            return {"ok": False, "available": False,
                    "error": "游戏内 Overlay 不可用（浏览器模式或 --no-window）"}
        try:
            visible = controller.toggle()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "available": True,
                    "error": f"{type(exc).__name__}: {exc}"}
        if visible is None:
            visible = bool(getattr(controller, "visible", False))
        return {"ok": True, "available": True, "visible": bool(visible)}

    def _apply_overlay_live(self, values) -> dict:
        """配置保存后把 Overlay 变更立即推给窗口。"""
        controller = getattr(self, "overlay_controller", None)
        if controller is None or not isinstance(values, dict):
            return {}
        settings = overlay_settings(getattr(self, "cfg", {}))
        applied: dict = {}
        try:
            if "enabled" in values:
                controller.set_enabled(bool(settings["enabled"]))
                applied["enabled"] = settings["enabled"]
            if "opacity" in values:
                controller.set_opacity(settings["opacity"])
                applied["opacity"] = settings["opacity"]
            if "corner" in values:
                controller.set_corner(settings["corner"])
                applied["corner"] = settings["corner"]
            if any(key in values for key in ("x", "y", "width", "height", "margin")):
                # 优先用 set_bounds：布局模式下拖动/缩放更新的是「位置+尺寸」，
                # 只调 set_geometry 会把用户拖出来的坐标丢掉（T3 提供 set_bounds）。
                # x/y 为 null 时仍走 corner+margin 那套，不把 None 塞给窗口。
                set_bounds = getattr(controller, "set_bounds", None)
                has_position = (settings["x"] is not None
                                and settings["y"] is not None)
                if callable(set_bounds) and has_position and any(
                        key in values for key in ("x", "y", "width", "height")):
                    set_bounds(settings["x"], settings["y"],
                               settings["width"], settings["height"])
                    applied["geometry"] = [settings["width"], settings["height"],
                                           settings["margin"]]
                    applied["bounds"] = [settings["x"], settings["y"],
                                         settings["width"], settings["height"]]
                else:
                    set_geometry = getattr(controller, "set_geometry", None)
                    if callable(set_geometry):
                        set_geometry(settings["width"], settings["height"],
                                     settings["margin"])
                        applied["geometry"] = [settings["width"], settings["height"],
                                               settings["margin"]]
        except Exception as exc:  # noqa: BLE001
            applied["error"] = f"{type(exc).__name__}: {exc}"
        return applied

    # ---------------------------------------------------------------- 问答
    def ask(self, text: str, play: bool = False) -> dict:
        with self.lock:
            tr = self.asst.explain(text)
            if play:
                with self.asst.user_radio():
                    rec = self.asst.ask(text)
                    self.last_ask = rec
                    rec = self._maybe_ai(rec, text, source="keyboard")
                tr["playback"] = rec
                if rec.get("kind") == "operation":
                    tr.update({
                        "kind": rec.get("kind"),
                        "cc_action": rec.get("cc_action"),
                        "note": "这句话是进站控制指令，不经过大模型",
                    })
            else:
                self.last_ask = {"q": text, "trace": tr}
            return tr

    # ---------------------------------------------------------------- 日志与统计
    @staticmethod
    def _tail_jsonl(path: pathlib.Path, n: int) -> list[dict]:
        if not path.exists():
            return []
        with path.open(encoding="utf-8", errors="replace") as stream:
            lines = collections.deque(stream, maxlen=max(1, min(n, 1000)))
        out = []
        for line in lines:
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    out.append(item)
            except json.JSONDecodeError:
                continue
        return out

    def log_data(self, limit: int = 80) -> dict:
        qa = self._tail_jsonl(self.qa_log, limit)
        miss = self._tail_jsonl(self.miss_log, limit)
        return {"qa": list(reversed(qa)), "miss": list(reversed(miss)),
                "console": self.log.tail(60)}

    # ------------------------------------------------------------------ AI
    def ai_models(self) -> dict:
        """拉取 OpenAI 兼容服务的模型列表，只用**已保存**的配置。

        审计 S01：以前这里接受 base_url/api_key 覆盖，任何本机页面都能
        让服务拿着存好的 Key 去自己指定的地址，等于把 Key 送给第三方。
        现在覆盖参数在路由层就被 400 掉，这里只读已保存的成对配置。
        """
        from src.llm_engine import list_models

        ai = (getattr(self, "cfg", {}) or {}).get("ai") or {}
        base = ai.get("base_url") or ""
        key = ai.get("api_key") or ""
        if not base or not key:
            return {"ok": False, "models": [],
                    "error": "还没有保存可用的模型地址与密钥"}
        result = list_models(str(base), str(key))
        current = self.cfg.get("ai") or {}
        if any(current.get(k) != ai.get(k) for k in ("provider", "base_url", "api_key")):
            return {"ok": False, "models": [], "error": "模型设置已更改，请重新拉取模型"}
        return result

    def ai_test(self) -> dict:
        """测试大模型连通性：连通性 + 往返延迟。"""
        ai = self.asst.ai
        if ai is None or ai.client is None:
            return {"ok": False, "error": "AI 未配置或未启用"}
        client = ai.client
        result = client.test_connection()
        if ai is not self.asst.ai or client is not ai.client:
            return {"ok": False, "error": "模型设置已更改，请重新测试连接"}
        breaker = getattr(ai, "breaker", None)
        if result.get("ok") and breaker is not None:
            breaker.record(result.get("latency_ms", 0), timed_out=False)
        return result

    def ai_tts_test(self, text: str | None = None, *, local_voice: str | None = None) -> dict:
        """测试语音合成：合成一句并真的播放出来，报告是否出声。"""
        tts = getattr(self.asst, "tts", None)
        if tts is None:
            pipeline = getattr(self.asst, "ai", None)
            tts = getattr(pipeline, "tts", None) if pipeline is not None else None
        if local_voice is not None:
            tts = self.asst.tts_preview(local_voice)
        if tts is None:
            return {"ok": False, "played": False, "error": "语音合成未配置或已关闭"}
        sample = (text or "").strip() or "注意，前方二号弯黄旗，左侧已清空。"
        if len(sample) > 120:
            raise ValueError("试听文本最长 120 字")
        started = time.monotonic()
        try:
            audio = tts.synth(sample)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "played": False, "bytes": 0,
                    "latency_ms": round((time.monotonic() - started) * 1000),
                    "error": str(exc)[:200]}
        latency_ms = round((time.monotonic() - started) * 1000)
        player = getattr(self.asst, "player", None)
        if player is None:
            return {"ok": False, "played": False, "bytes": len(audio or b""),
                    "latency_ms": latency_ms, "error": "播放器不可用"}
        if not getattr(player, "enabled", True):
            return {"ok": False, "played": False, "bytes": len(audio or b""),
                    "latency_ms": latency_ms,
                    "error": "播放已关闭（playback.enabled=false），听不到测试音"}
        try:
            player.play_bytes(audio)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "played": False, "bytes": len(audio or b""),
                    "latency_ms": latency_ms,
                    "error": f"播放失败：{exc}"[:200]}
        return {"ok": True, "played": True, "bytes": len(audio or b""),
                "latency_ms": latency_ms, "text": sample}

    def ai_review(self) -> dict:
        """赛后复盘：列出本场走过模型的问答。"""
        rows = []
        for rec in list(getattr(self.asst, "history", []) or []):
            if not rec.get("ai_text"):
                continue
            rows.append({"id": rec.get("review_id"), "q": rec.get("q"),
                         "answer": rec.get("ai_text"),
                         "source": rec.get("ai_source"),
                         "checks": rec.get("ai_checks") or {},
                         "latency_ms": rec.get("ai_latency_ms")})
        return {"rows": rows[-100:]}

    def ai_review_mark(self, entry_id: str, verdict: str) -> dict:
        """复盘标记。`ok` 入学习库，`bad` 降权，`meh` 只记录。"""
        if verdict not in ("ok", "bad", "meh"):
            raise ValueError("verdict 必须是 ok / bad / meh")
        if not entry_id:
            raise ValueError("缺少条目 id")
        store = self.asst.learn_store()
        if store is None:
            return {"ok": False, "error": "学习库不可用"}
        if verdict == "ok":
            record = (self.asst.learn_candidate(entry_id) or {})
            kind = store.add_from_review(record)
            if (kind == "rejected" and record.get("dynamic") is True
                    and record.get("template") is None):
                extract = getattr(self.asst, "extract_review_template", None)
                if not callable(extract):
                    return {"ok": False, "error": "这条回答缺少可复用模板"}
                template, error = extract(record)
                if template is None:
                    return {"ok": False, "stored_as": "rejected", "error": error}
                kind = store.add_from_review({**record, "template": template})
            # 审计复审：add_from_review 返回 rejected 时条目并没有入库，
            # 旧代码照样回 ok:true，又是一次「假成功」。
            if kind == "rejected":
                # 保留 stored_as 供程序判断，同时 ok=False 让界面如实报错。
                return {"ok": False, "stored_as": kind,
                        "error": "这条回答不能入库（缺少模板或找不到对应问答）"}
            return {"ok": True, "stored_as": kind}
        # 审计 A09：mark() 没命中也会返回 False，旧代码却照样回 ok，
        # 界面显示「已标记」，学习库里什么都没变，自动禁用形同虚设。
        # 审计复审：但“模型回答本来就不在学习库”是正常情况，不能当错误弹给用户；
        # 只有连这条历史记录都找不到时才算无效请求。
        if not store.mark(entry_id, ok=False if verdict == "bad" else None):
            known = any(rec.get("review_id") == entry_id
                        for rec in (getattr(self.asst, "history", []) or []))
            if known:
                return {"ok": True, "stored_as": "ignored",
                        "note": "模型回答不在学习库里，本次标记只记录反馈"}
            return {"ok": False,
                    "error": "这条回答不在复盘记录里，无法标记"}
        return {"ok": True}

    def ai_clear_learn(self) -> dict:
        store = self.asst.learn_store()
        if store is None:
            return {"ok": False, "error": "学习库不可用"}
        store.clear()
        return {"ok": True}

    def export_logs(self) -> dict:
        """仅打包已知诊断记录，环境摘要不包含用户路径、接口或参考音频文本。"""
        import datetime, platform, sys as _sys, zipfile
        log_dir = self.asst.log_dir
        out_dir = log_dir.parent / "日志导出"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = out_dir / f"LittleNavigator-logs-{stamp}.zip"
        ai = self.cfg["ai"]
        tts = ai["tts"]
        note = "\n".join([
            f"导出时间：{datetime.datetime.now().isoformat(timespec='seconds')}",
            f"软件版本：{app_version()}",
            f"语音识别：{self.asr_model()}",
            f"语音合成：{tts['adapter']}，就绪 {self.asst.tts_status().get('ready')}",
            f"启用 AI：{ai['enabled']}，启用进站控制：{self.cfg['car_control']['enabled']}",
            f"Python：{_sys.version.split()[0]}  {platform.platform()}",
        ])
        private = {ai["api_key"], tts["api_key"], tts["prompt_text"], tts["prompt_wav"],
                   tts["model_dir"], ai["base_url"], tts["base_url"]}
        # app.log 按行读取，多行参考稿必须逐行遮盖。
        private.update(line.strip() for line in tts["prompt_text"].splitlines())
        masks = sorted(filter(None, private), key=len, reverse=True)
        user_path = re.compile(
            rf'(?:https?://|[A-Za-z]:[\\/]|\\\\|/(?:Users|home)/|{re.escape(str(pathlib.Path.home()))}/)'
            r'[^\r\n<>|]*', re.I)

        def redact(value):
            # 先解码 JSON 再处理值，转义路径不会漏，短文本也不会破坏键名或分隔符。
            if isinstance(value, dict):
                return {key: redact(item) for key, item in value.items()}
            if isinstance(value, list):
                return [redact(item) for item in value]
            if isinstance(value, str):
                value = user_path.sub("[路径]", value)
                for mask in masks:
                    value = value.replace(mask, "[隐藏]")
                return value
            return value

        def clean_json(text):
            try:
                return json.dumps(redact(json.loads(text)), ensure_ascii=False) + "\n"
            except json.JSONDecodeError:
                # 写入中的半行不作为原始文本透传。
                return ""

        sources = {
            "qa.jsonl": self.qa_log,
            "intent_miss.jsonl": self.miss_log,
            "app.log": log_dir / "app.log",
            "window-smoke.json": log_dir / "window-smoke.json",
            "overlay-smoke.json": log_dir / "overlay-smoke.json",
        }
        count = 0
        with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as z:
            for name, path in sources.items():
                if (not path.is_file() or path.is_symlink()
                        or not path.resolve().is_relative_to(log_dir.resolve())):
                    continue
                with path.open(encoding="utf-8", errors="replace") as src, z.open(name, "w") as dst:
                    if name.endswith(".json"):
                        dst.write(clean_json(src.read()).encode("utf-8"))
                    else:
                        clean = clean_json if name.endswith(".jsonl") else redact
                        for line in src:
                            dst.write(clean(line).encode("utf-8"))
                count += 1
            z.writestr(f"环境-{stamp}.txt", note)
        return {"ok": True, "path": str(target), "size": target.stat().st_size, "files": count}

    def stats(self) -> dict:
        qa = self._tail_jsonl(self.qa_log, 1000)
        # 全量问答日志也包含失败条目。各指标使用相同的最近 1000 次问答。
        miss = [r for r in qa if not r.get("ok", True)]
        layers: dict[str, int] = {}
        latency = []
        for r in qa:
            if not r.get("ok"):
                continue
            val = r.get("ai_latency_ms")
            if val is None:
                val = r.get("first_audio_ms")
            if isinstance(val, (int, float)):
                latency.append(float(val))
        buckets = [0, 0, 0, 0]          # ≤1000 / 1000–2000 / 2000–3000 / >3000 ms
        for v in latency:
            if v <= 1000:
                buckets[0] += 1
            elif v <= 2000:
                buckets[1] += 1
            elif v <= 3000:
                buckets[2] += 1
            else:
                buckets[3] += 1
        for r in qa:
            layer = r.get("layer") or ("ai_model" if r.get("ai_text") else "?")
            layers[layer] = layers.get(layer, 0) + 1
        miss_counter: collections.Counter = collections.Counter()
        for r in miss:
            q = (r.get("q") or "").strip()
            if q:
                miss_counter[q] += 1
        return {
            "total": len(qa), "miss": len(miss),
            "avg_latency_ms": round(sum(latency) / len(latency), 1) if latency else None,
            "avg_first_audio_ms": round(sum(latency) / len(latency), 1) if latency else None,
            "buckets": buckets,
            "layers": layers,
            "top_miss": miss_counter.most_common(12),
        }

    # ---------------------------------------------------------------- 设定
    def devices(self) -> dict:
        ins, outs = [], []
        default = (None, None)
        audio_error = None
        try:
            import sounddevice as sd

            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] > 0:
                    ins.append({"index": i, "name": d["name"]})
                if d["max_output_channels"] > 0:
                    outs.append({"index": i, "name": d["name"]})
            default = sd.default.device
        except (ImportError, OSError, RuntimeError) as exc:
            audio_error = f"PortAudio 设备不可用：{exc}"
        from src.wheel import get_input
        wheels=get_input()
        return {"inputs": ins, "outputs": outs,
                "default_input": default[0], "default_output": default[1],
                "wheels":wheels.devices(),"wheel_error":wheels.error,
                "audio_error": audio_error}

    def configure(self, patch: dict) -> dict:
        """写 config.local.yaml（覆盖层）并尽力热生效。"""
        allowed = {"ui": {"theme", "auto_listen"},
                   "proactive_radio": {"enabled"},
                   "asr": {"model", "num_threads"},
                   "car_control": {"enabled", "verify"},
                   "ai": {"enabled", "provider", "base_url", "model",
                          "api_key", "timeout_s", "max_tokens",
                          "max_answer_chars", "rate_limit_per_min",
                          "tts", "thinking_mode", "llm_first"},
                   "ptt": {"vk", "binding", "min_hold_ms", "max_hold_s", "poll_ms", "input_device"},
                   "playback": {"enabled", "volume", "device"},
                   "overlay": {"enabled", "opacity", "corner", "margin",
                               "width", "height", "toggle_key",
                               "x", "y"}}
        if not isinstance(patch, dict):
            raise ValueError("patch 必须为配置对象")
        for section, values in patch.items():
            if section not in allowed or not isinstance(values, dict) or set(values) - allowed[section]:
                raise ValueError(f"不支持的配置项：{section}")
        for section, key, keys in [("ai", "tts", {"adapter", "base_url", "api_key",
                                                  "model", "voice", "speaker",
                                                  "resource_id", "format",
                                                  "sample_rate", "timeout_s",
                                                  "model_dir", "local_voice", "num_threads",
                                                  "speed", "num_steps",
                                                  "radio_fx",
                                                  "prompt_wav", "prompt_text"})]:
            if key in patch.get(section, {}):
                value = patch[section][key]
                if not isinstance(value, dict) or set(value) - keys:
                    raise ValueError(f"不支持的配置项：{section}.{key}")
        candidate = cfg_mod._merge(self.cfg, patch)
        cfg_mod.validate(candidate)
        # 只拒绝本次提交的地址。旧版含凭据的 URL 不应阻止启动或其他设置保存。
        ai_patch = patch.get("ai", {})
        for service in (ai_patch, ai_patch.get("tts", {})):
            if url_contains_credentials(service.get("base_url", "")):
                raise ValueError(URL_CREDENTIAL_ERROR)
        if "model" in patch.get("asr",{}):
            subdir, names = {
                "sense-voice": ("sense-voice", ["model.int8.onnx","tokens.txt"]),
                "zipformer-ctc": ("zipformer-ctc-zh", ["model.int8.onnx","tokens.txt"]),
                "streaming-zip": ("streaming-zipformer-zh", ["encoder.int8.onnx","decoder.onnx","joiner.int8.onnx","tokens.txt"]),
            }[candidate["asr"]["model"]]
            directory = cfg_mod.resolve(candidate,candidate["asr"]["models_dir"]) / subdir
            if any(not (directory/name).is_file() for name in names):
                raise ValueError(f"该模型尚未安装：{directory}")
        with self.listener_lock:
            result = self._configure(patch)
        # Overlay 是纯界面开关：保存成功后立即推给窗口，无需重启。
        if isinstance(result, dict) and result.get("ok") and "overlay" in patch:
            applied_overlay = self._apply_overlay_live(patch["overlay"])
            if applied_overlay:
                result = {**result, "applied_overlay": applied_overlay}
        return result

    def _configure(self, patch):
        local = pathlib.Path(self.cfg['_local_path'])
        local.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if local.exists():
            data = yaml.safe_load(local.read_text(encoding="utf-8")) or {}
        disk_patch = cfg_mod.without_api_keys(patch)
        data = cfg_mod.without_api_keys(cfg_mod._merge(data, disk_patch))
        # 用要落盘的那份数据合成完整配置并校验；通过后才允许碰磁盘
        # （审计 S07：以前是先写文件、再 reload 才发现非法，坏配置就留在盘上了）。
        # 保存的是覆盖层，运行态却必须和 load() 一样包含基础 YAML。
        # 只把覆盖层交给 compose 会在调音量时丢掉基础配置里的模型、密钥、
        # 设备等设置；磁盘重载又恢复它们，造成磁盘/运行态不一致。
        base_path = pathlib.Path(self.cfg['_path'])
        base_data = {}
        if base_path.is_file():
            base_data = yaml.safe_load(base_path.read_text(encoding='utf-8')) or {}
        candidate = cfg_mod.compose(cfg_mod._merge(base_data, data), self.cfg_path,
                                    read_env=False)
        cfg_mod.bind_session_keys(self.cfg, candidate, patch, data)
        current_ai = self.cfg.get("ai") or {}
        next_ai = candidate["ai"]
        request_ai = patch.get("ai") or {}
        requested_tts = request_ai.get("tts") or {}
        next_tts = next_ai["tts"]
        old_voice = (current_ai.get("tts") or {}).get("local_voice", "naidou")
        if next_tts["adapter"] == "local" and (
            ("local_voice" in requested_tts and next_tts["local_voice"] != old_voice)
            or (next_tts["local_voice"] == "naiwa" and "model_dir" in requested_tts)
        ):
            engine = self.asst._build_tts(candidate)
            status = engine.local_status() if engine else {}
            if not status.get("ready"):
                raise ValueError(status.get("error") or "本地语音模型尚未就绪")
        was_running = bool(self.listener and self.listener.running)
        restart = "ptt" in patch or "asr" in patch
        if restart and self.stop_listener().get("running"):
            return {"ok": False, "error": "监听尚未结束，配置未保存"}
        # 同目录唯一临时文件 + 原子替换：并发保存不会互相覆盖半截文件。
        tmp = local.with_name(f"{local.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                           encoding="utf-8")
            tmp.replace(local)
        except Exception:
            # 磁盘失败发生在安装候选配置之前；内存与旧文件均未提交。
            # 如果为此次保存停了监听，须用原配置恢复，而不是悄悄留在关闭态。
            if restart and was_running:
                try:
                    restored = self.start_listener()
                    if not restored.get('running'):
                        self.listener_err = (restored.get('error') or
                                             '配置未保存，监听恢复失败，请手动重新开启')
                except Exception:
                    self.listener_err = '配置未保存，监听恢复失败，请手动重新开启'
            raise
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        # 热生效
        live = {}
        if "playback" in patch:
            pb = patch["playback"]
            for key, mapped in (("volume", "volume"), ("device", "output_device")):
                if key in pb:
                    live[mapped] = pb[key]
            if "enabled" in pb:
                live["enabled"] = pb["enabled"]
        # 直接安装已经校验过的候选，不再 reload 一遍（reload 失败会让内存
        # 与磁盘不一致，而磁盘此刻已经是对的）。
        candidate["_path"] = self.cfg.get("_path")
        candidate["_root"] = self.cfg.get("_root")
        candidate["_local_path"] = str(local)
        self.cfg = candidate
        switched = {}
        with self.asst._operation_lock:
            self.asst.apply_live(live)
            if "ai" in patch or "car_control" in patch:
                switched = self.asst.reload_switchables(self.cfg)
            else:
                self.asst.cfg = self.cfg

        needs_restart = []
        if "asr" in patch:
            self.asr = None
        result = self.start_listener() if restart and was_running else None
        if result and result.get("error"):
            return {"ok": True, "saved": str(local), "error": result["error"],
                    "restart_hint": [], "applied": switched}
        return {"ok": True, "saved": str(local), "restart_hint": needs_restart,
                "applied": switched}


# ---------------------------------------------------------------------- HTTP

def _token_matches(supplied, expected) -> bool:
    """常数时间比较本机界面凭据，且不对非 ASCII 值抛异常。

    审计 S10：``secrets.compare_digest`` 只接受纯 ASCII ``str``；
    请求头按 latin-1 解码，一旦客户端塞进非 ASCII 字节（例如 ``X-Assistant-Token:
    密钥``），比较会抛 TypeError，异常逃出错误处理变成 500 且打日志。
    这里先统一编码成 bytes 再比较：类型不对一律按不匹配处理。
    """
    if not isinstance(supplied, str) or not isinstance(expected, str):
        return False
    try:
        left = supplied.encode('utf-8', 'surrogateescape')
        right = expected.encode('utf-8', 'surrogateescape')
    except (UnicodeEncodeError, LookupError):
        return False
    return secrets.compare_digest(left, right)


class Handler(BaseHTTPRequestHandler):
    service: Service
    server_version = "iracing-voice-assistant/0.1"

    # 静音默认日志（我们有自己的 RingLog）
    def log_message(self, fmt, *args):  # noqa: ANN001
        pass

    # ---- 工具 ----
    def _json(self, obj, code: int = 200) -> None:
        # 旧配置若含孤立代理项，仍允许打开设置页修正。
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8", errors="replace")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _security_headers(self) -> None:
        """不许别的页面把本机界面套进 iframe。

        服务只监听回环地址，但任何本机网页都能 frame 它；套住之后
        一次误点就能触发改车/改配置。这里只限制嵌入，不加会打断现有
        内联脚本与样式的宽泛 default-src。
        """
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")

    @staticmethod
    def _strict_bool(body: dict, key: str, default=None):
        """JSON 布尔必须是真布尔；字符串 "false" 之前会被 bool() 当成 True。"""
        if key not in body:
            return default
        value = body.get(key)
        if not isinstance(value, bool):
            raise ValueError(f"{key} 必须是布尔值 true/false")
        return value

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > 65536:
            raise ValueError("请求体过大")
        if not n:
            return {}
        try:
            result = json.loads(self.rfile.read(n).decode("utf-8"))
            # json.loads 接受转义后的孤立代理项和非有限数字，不能让它们进入运行态或磁盘。
            json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (ValueError, RecursionError, OverflowError):
            raise ValueError("请求含无效 JSON、字符或数字，请检查后重试。") from None
        if not isinstance(result, dict):
            raise ValueError("请求必须为 JSON 对象")
        return result

    def _file(self, path: pathlib.Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        mime = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
                ".png": "image/png"}.get(path.suffix, "application/octet-stream")
        data = path.read_bytes()
        token_meta = (f'<meta name="assistant-token" '
                      f'content="{self.service.api_token}">').encode()
        if path.suffix == ".html":
            if b'<script src="/static/app.js">' in data:
                if getattr(self.service, "desktop_mode", False):
                    theme = self.service.cfg["ui"]["theme"]
                    # 桌面 WebView 每次启动可能使用新端口，在 theme.js 前恢复偏好。
                    data = data.replace(b"<head>", b"<head>" +
                                        f'<meta name="desktop-theme" content="{theme}">'.encode(), 1)
                data = data.replace(
                    b'<script src="/static/app.js">',
                    token_meta + b'<script src="/static/app.js">')
            elif b'<script src="/static/overlay.js">' in data:
                # Overlay 页面也要能调 POST /api/overlay/layout_mode、/drag、/fit；
                # 之前这里不注入 token，页面内布局拖动请求全是 403（实测拖不动）。
                data = data.replace(
                    b'<script src="/static/overlay.js">',
                    token_meta + b'<script src="/static/overlay.js">')
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(data)

    # ---- 路由 ----
    def do_GET(self) -> None:  # noqa: N802
        if not self._local_request():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                self._file(STATIC_DIR / "index.html")
            elif u.path in ("/overlay", "/overlay/"):
                # 游戏内 Overlay 页面：给桌面端第二个透明窗口用。
                # 纯 GET、只读接口，不注入/不要求 token。
                self._file(STATIC_DIR / "overlay.html")
            elif u.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            elif u.path.startswith("/static/"):
                target = (STATIC_DIR / unquote(u.path[len("/static/"):])).resolve()
                if not target.is_relative_to(STATIC_DIR.resolve()):
                    self.send_error(403)
                else:
                    self._file(target)
            elif u.path == "/api/state":
                self._json(self.service.state())
            elif u.path == "/api/overlay":
                self._json(self.service.overlay_state())
            elif u.path == "/api/log":
                self._json(self.service.log_data(int(q.get("limit", ["80"])[0])))
            elif u.path == "/api/ai/review":
                self._json(self.service.ai_review())
            elif u.path == "/api/ai/models":
                # 模型列表只允许读取**已保存**的配置，而且必须带本机界面凭据。
                # 以前这里是 GET + 可选 base_url/api_key 覆盖：任何本机页面
                # 只需诱导一次请求，就能让服务用存着的 Key 去攻击者指定的地址，
                # 把 Key 送到第三方（审计 S01）。现在改 POST /api/ai/models {},
                # 不允许任何覆盖参数，旧 GET 直接 405 且不做任何外发。
                self._method_not_allowed("POST")
            elif u.path == '/api/export-logs':
                # 导出会写盘、压缩、生成文件——不能由无凭据 GET 触发（S05）。
                self._method_not_allowed("POST")
            elif u.path == "/api/stats":
                self._json(self.service.stats())
            elif u.path == "/api/devices":
                self._json(self.service.devices())
            elif u.path == '/api/wheels':
                from src.wheel import get_input
                wheel=get_input()
                self._json({'wheels':wheel.devices(),'wheel_error':wheel.error})
            else:
                self.send_error(404)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": self._safe_error(exc)}, 500)

    def _safe_error(self, exc: BaseException) -> str:
        """错误文本先脱敏再出门。

        审计 S03：上游报错里可能带着请求头/Key 片段，直接塞进响应
        等于把凭据回显给页面。已知 Key 一律替换掉，长度也截断。
        """
        text = f"{type(exc).__name__}: {exc}"
        try:
            ai = self.service.cfg.get("ai") or {}
            keys = (ai.get("api_key"), (ai.get("tts") or {}).get("api_key"))
        except Exception:  # noqa: BLE001
            keys = ()
        for key in keys:
            if key:
                text = text.replace(key, "***")
        return text[:300]

    def _method_not_allowed(self, allowed: str) -> None:
        """405 + Allow。而且**先回绝再做事**：不能先执行了副作用再说方法不对。"""
        self.send_response(405)
        self.send_header("Allow", allowed)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        body = json.dumps({"error": f"这个方法不支持，请改用 {allowed}"},
                          ensure_ascii=False).encode("utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        if not self._local_request(mutation=True):
            return
        u = urlparse(self.path)
        try:
            body = self._body()
            if u.path == "/api/ask":
                text = str(body.get("text") or "").strip()
                # 超长和为空是两回事，回报的原因必须对得上——
                # 实测提交 1000 个「啊」时返回「text 为空」，用户会以为软件没收到。
                if not text:
                    self._json({"error": "text 为空"}, 400)
                    return
                if len(text) > 512:
                    self._json({"error": "text 过长（最长 512 字符）"}, 400)
                    return
                self._json(self.service.ask(
                    text, play=bool(self._strict_bool(body, "play", False))))
            elif u.path == "/api/listen":
                # 缺字段以前被 bool(None) 当成 False，一次手误就把监听关了；
                # 字符串 "false" 又被当成 True。这里要求显式真布尔（S08）。
                if "running" not in body:
                    raise ValueError("缺少 running")
                running = self._strict_bool(body, "running")
                self._json(self.service.start_listener() if running
                           else self.service.stop_listener())
            elif u.path == "/api/ai/models":
                # 只读已保存配置，不接受任何覆盖参数（S01）。
                if body:
                    raise ValueError("模型列表不接受参数，请先保存配置")
                self._json(self.service.ai_models())
            elif u.path in ("/api/feedback/preview", "/api/feedback/send"):
                ai = self.service.cfg["ai"]
                tts = ai.get("tts", {})
                self._json(self.service.feedback.handle(
                    body, preview=u.path.endswith("/preview"),
                    private=(self.service.api_token, ai.get("api_key"), tts.get("api_key"),
                             ai.get("base_url"), tts.get("base_url"), tts.get("prompt_text"),
                             tts.get("prompt_wav"), tts.get("model_dir"))))
            elif u.path == "/api/updates/check":
                if body:
                    raise ValueError("检查更新不接受自定义参数")
                self._json(check_for_update(app_version()))
            elif u.path == "/api/export-logs":
                if body:
                    raise ValueError("日志导出不接受参数")
                self._json(self.service.export_logs())
            elif u.path == "/api/ptt/simulate":
                self._json(self.service.simulate_ptt(
                    body.get("seconds", 2.0),
                    level_only=self._strict_bool(body, "level_only", False)))
            elif u.path == "/api/ptt/capture":
                from src.listener import capture_key

                timeout = float(body.get("timeout_s") or 6.0)
                if not 0.1 <= timeout <= 10:
                    raise ValueError("采集超时必须为 0.1–10 秒")
                got = self.service.capture_ptt(body.get('kind','keyboard'),timeout)
                self._json(got or {"error": "超时没等到按键"})
            elif u.path == "/api/quit":
                self.service.quit_requested = True
                self._json({"ok": True, "hint": "窗口即将关闭"})
            elif u.path == "/api/overlay/toggle":
                self._json(self.service.toggle_overlay())
            elif u.path == "/api/overlay/layout_mode":
                if "enabled" not in body:
                    raise ValueError("缺少 enabled")
                self._json(self.service.set_overlay_layout_mode(
                    self._strict_bool(body, "enabled")))
            elif u.path == "/api/overlay/layout":
                self._json(self.service.set_overlay_layout(body))
            elif u.path == "/api/overlay/drag":
                self._json(self.service.drag_overlay(body.get("kind")))
            elif u.path == "/api/overlay/fit":
                self._json(self.service.fit_overlay(body))
            elif u.path == "/api/config":
                self._json(self.service.configure(body.get("patch") or {}))
            elif u.path == "/api/ai/test":
                if body:
                    raise ValueError("测试连接只使用已保存的配置，请先保存")
                self._json(self.service.ai_test())
            elif u.path in ("/api/ai/tts/test", "/api/tts/test"):
                raw_text = body.get("text")
                if raw_text is not None and not isinstance(raw_text, str):
                    raise ValueError("text 必须是字符串")
                local_voice = body.get("local_voice")
                if local_voice is not None and local_voice not in cfg_mod.LOCAL_TTS_VOICES:
                    raise ValueError("local_voice 必须是 naidou 或 naiwa")
                if local_voice is None:
                    self._json(self.service.ai_tts_test(raw_text))
                else:
                    self._json(self.service.ai_tts_test(raw_text, local_voice=local_voice))
            elif u.path == "/api/ai/review/mark":
                self._json(self.service.ai_review_mark(
                    str(body.get("id") or ""), body.get("verdict") or ""))
            elif u.path == "/api/ai/learn/clear":
                self._json(self.service.ai_clear_learn())
            else:
                self.send_error(404)
        except (ValueError, TypeError, UnicodeError, KeyError) as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": self._safe_error(exc)}, 500)

    def _local_request(self, mutation=False):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if host not in allowed or (origin and origin != f"http://{host}"):
            self._json({"error": "仅允许当前本机界面访问"}, 403)
            return False
        if mutation and not _token_matches(self.headers.get("X-Assistant-Token", ""), self.service.api_token):
            self._json({"error": "请求缺少有效的本机界面凭据"}, 403)
            return False
        return True


class Server(ThreadingHTTPServer):
    """有界的本机 HTTP 服务。

    审计 S04：ThreadingHTTPServer 默认来一个连接起一个线程、socket 也没有
    读超时。本机任意进程不停开连接就能把线程数堆到耗尽内存，慢速滴字节的
    连接还能把线程永久占住。这里做三件事：
      · 活跃连接数用信号量封顶，取不到槽位直接关连接（不派生线程）；
      · 每个连接设 socket 空闲超时，慢客户端会被断开；
      · 线程收尾（含异常）时归还槽位。
    """

    daemon_threads = True
    allow_reuse_address = True
    max_connections = 32
    request_idle_timeout_s = 5.0

    def __init__(self, *args, **kwargs):
        self._slots = threading.BoundedSemaphore(self.max_connections)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.close()
            except OSError:
                pass
            return
        try:
            request.settimeout(self.request_idle_timeout_s)
        except (OSError, AttributeError):
            # 真实 socket 一定有 settimeout；测试替身可能没有，不影响其余逻辑。
            pass
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--config", default=None)
    ap.add_argument("--sim", action="store_true", help="强制模拟遥测")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--no-listen", action="store_true", help="启动时不自动开 PTT 监听")
    args = ap.parse_args(argv)
    cfg_mod.fix_console_encoding()
    if args.host not in ("127.0.0.1", "localhost"):
        ap.error("服务仅允许监听本机回环地址")

    svc = Service(cfg_path=args.config, sim=args.sim)
    print("=" * 74)
    print("  iRacing 语音问答助手 · 桌面应用")
    print("=" * 74)
    for line in svc.asst.info_lines():
        print(line)
    if svc.asst.tel_warn:
        print(f"⚠ {svc.asst.tel_warn}")
    print(f"播放后端 = {svc.asst.player.backend}")

    svc.start_listener_on_launch(no_listen=args.no_listen)

    Handler.service = svc
    httpd = Server((args.host, args.port), Handler)
    # --port 0 时内核会分配临时端口；必须用实际端口拼 URL，
    # 否则打印/打开的是 http://127.0.0.1:0/（S12）。
    port = httpd.server_address[1]
    url = f"http://{args.host}:{port}/"
    print(f"\n界面：{url}   （Ctrl+C 退出）\n")
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    def watch_quit():
        while not svc.quit_requested:
            time.sleep(0.2)
        httpd.shutdown()
    threading.Thread(target=watch_quit,daemon=True,name="quit-watch").start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n收工。")
    finally:
        svc.close()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
