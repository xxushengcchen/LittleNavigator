"""配置加载与校验。"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import pathlib
import sys
from typing import Any

import yaml

from . import windows_credentials

# 项目根目录 = src 的上一层（源码运行时）
ROOT = pathlib.Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def fix_console_encoding() -> None:
    """把控制台切到 UTF-8，并给标准输出加 errors=replace 兜底。

    中文 Windows 控制台默认 GBK：程序里打印 ✓ ✗ ⚠ 这类字符会直接抛
    UnicodeEncodeError（打包版实测踩过），任何字符都不该把程序写崩。
    """
    try:
        import ctypes

        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:  # noqa: BLE001
        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass


def runtime_dir() -> pathlib.Path:
    """运行目录：打包后 = exe 所在目录；源码运行时 = 项目根目录。

    打包版把 config.yaml、models/ 放在 exe 旁边，方便用户直接看见或替换模型。
    """
    if is_frozen():
        return pathlib.Path(sys.executable).resolve().parent
    return ROOT


def installed_mode() -> bool:
    return is_frozen() and (runtime_dir() / "installed-mode").is_file()


def data_dir() -> pathlib.Path:
    """安装版资源只读，所有用户数据独立保存；便携版仍用原目录。"""
    if not installed_mode():
        return runtime_dir()
    override = os.environ.get("LITTLE_NAVIGATOR_DATA_DIR")
    base = (pathlib.Path(override) if override
            else pathlib.Path(os.environ.get("LOCALAPPDATA", pathlib.Path.home() / "AppData" / "Local")) / "LittleNavigator")
    if not base.is_absolute():
        raise ValueError("用户数据目录必须为绝对路径")
    return base


def local_config_path(cfg_path=None) -> pathlib.Path:
    if cfg_path is not None:
        return pathlib.Path(cfg_path).resolve().parent / "config.local.yaml"
    return data_dir() / "config.local.yaml"


def migrate_user_data(destination: pathlib.Path) -> None:
    """只迁移旧覆盖层配置，保留原件且不覆盖已有用户数据。"""
    destination.mkdir(parents=True, exist_ok=True)
    old, new = runtime_dir() / "config.local.yaml", destination / "config.local.yaml"
    if old.is_file() and not new.exists() and old.resolve() != new.resolve():
        new.parent.mkdir(parents=True, exist_ok=True)
        previous = yaml.safe_load(old.read_text(encoding="utf-8")) or {}
        new.write_text(yaml.safe_dump(without_api_keys(previous), allow_unicode=True,
                                      sort_keys=False), encoding="utf-8")


DEFAULTS: dict[str, Any] = {
    "ui": {"theme": "system", "auto_listen": True},
    "telemetry": {
        "provider": "irsdk",
        "poll_hz": 60,
        "thread_priority": "below_normal",
        "ring_buffer": {"keep_laps": 20},
        "trend_window_s": 6.0,
    },
    "playback": {
        "enabled": True,
        "device": None,            # null = 系统默认输出
        "volume": 1.0,
    },
    "audio_guard": {"ptt_only": True, "mute_mic_while_playing": True},
    "asr": {
        "model": "sense-voice",        # sense-voice | zipformer-ctc | streaming-zip
        "models_dir": "../models",
        "num_threads": 4,
    },
    "ptt": {
        "binding": None,
        "vk": 0xA3,                    # 右 Ctrl；也可写 "RCONTROL" / "MOUSE5"
        "poll_ms": 10,
        "min_hold_ms": 250,            # 短于这个当误触丢弃
        "max_hold_s": 8.0,             # 最长录一段
        "input_device": None,          # null = 系统默认输入设备
    },
    "logging": {
        "level": "info",
        "dir": "./logs",
        "qa_log": "./logs/qa.jsonl",
        "miss_log": "./logs/intent_miss.jsonl",
    },
    "proactive_radio": {"enabled": True},
    # 语音改车：通过 iRacing 广播消息操作进站服务勾选（默认关闭，纯本地确定性词表）。
    "car_control": {
        "enabled": False,
        "verify": True,        # 发送后回读 PitSvFlags 确认真的生效
    },
    # AI 比赛工程师（大模型理解语义 + 实时遥测回答 + 本地离线/云端 TTS 播报）。
    # Windows 可为当前用户加密保存问答密钥，也可用 LITTLE_NAVIGATOR_AI_KEY。
    "ai": {
        "enabled": False,
        "llm_first": False,
        "thinking_mode": "off",        # off=关闭（默认最快）| low=最低思考强度
        "provider": "custom",          # 仅用于界面预填，不参与运行时逻辑
        "base_url": "",
        "api_key": "",
        "model": "",
        "timeout_s": 3.0,
        "max_tokens": 300,
        "max_answer_chars": 60,
        "rate_limit_per_min": 6,
        "tts": {
            "adapter": "local",        # local | doubao | openai | off
            "base_url": "",
            "api_key": "",
            "model": "",
            "voice": "",
            "speaker": "",             # 豆包音色 ID
            "resource_id": "seed-tts-2.0",
            "format": "wav",
            "sample_rate": 16000,
            "timeout_s": 2.5,
            "model_dir": "",           # local 模型目录，留空默认 <models_dir>/tts
            "local_voice": "naidou",    # naidou | naiwa，只用于 local 适配器
            "num_threads": 4,          # local CPU 线程数（1–16）
            "speed": 1.0,              # local 语速（0.5–2.0）
            "num_steps": 4,            # local 流匹配步数（1–16）
            "radio_fx": False,         # 车队无线电音效（Team Radio 带通滤波与电台提示音）
            "prompt_wav": "",          # local 参考音频，留空默认 model_dir/prompt.wav
            "prompt_text": "",         # local 参考文本，留空默认读 model_dir/prompt.txt
        },
    },
    # 桌面 Overlay 第二窗口（默认关闭）。
    "overlay": {
        "enabled": False,
        "opacity": 0.85,               # 0.2–1.0
        "corner": "top-right",         # top-left | top-right | bottom-left | bottom-right
        "margin": 24,                  # 0–400（与屏幕边缘的距离，像素）
        "width": 720,                  # 480–1200
        "height": 200,                 # 140–400
        "toggle_key": "Ctrl+Alt+O",    # 显示/隐藏快捷键
        "x": None,
        "y": None,
    },
}

# AI 配置的硬上限钳制表：(键路径, 是否整数, 硬上限常量名)
_AI_CLAMPS: tuple[tuple[tuple[str, ...], bool, str], ...] = (
    (("timeout_s",), False, "LLM_DEADLINE_HARD_MAX"),
    (("max_tokens",), True, "MAX_OUTPUT_TOKENS_HARD"),
    (("max_answer_chars",), True, "MAX_ANSWER_CHARS_HARD"),
    (("tts", "timeout_s"), False, "TTS_DEADLINE_HARD_MAX"),
)


def _clamp_ai(cfg: dict) -> None:
    """把 AI 配置的数值项压到硬上限以内，并留痕。"""
    from . import ai_constants as const

    ai = cfg.get("ai")
    if not isinstance(ai, dict):
        return
    for path, is_int, const_name in _AI_CLAMPS:
        node: Any = ai
        for key in path[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            continue
        leaf = path[-1]
        value = node.get(leaf)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        hard = getattr(const, const_name)
        node[leaf] = (const.clamp_int if is_int else const.clamp)(
            value, hard, "ai." + ".".join(path))


def _finite_number(value) -> bool:
    """是不是一个有限实数：排除 bool，int 直接算有限。"""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _merge(base: dict, override: dict) -> dict:
    """合并配置层（深拷贝 base，避免污染 DEFAULTS）。"""
    if not isinstance(base, dict) or not isinstance(override or {}, dict):
        raise ValueError("配置内容必须为对象")
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load(path: str | pathlib.Path | None = None) -> dict:
    """读配置并补齐默认值。"""
    p = (pathlib.Path(path) if path else runtime_dir() / "config.yaml").resolve()
    user = {}
    if p.exists():
        user = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    local = local_config_path(path)
    managed = path is None and installed_mode()
    if managed:
        migrate_user_data(data_dir())
    overrides = {}
    if local.exists():
        overrides = yaml.safe_load(local.read_text(encoding="utf-8")) or {}
        user = _merge(user, overrides)
    cfg = compose(user, path)
    # Only the local override may supply a saved credential, never the shipped YAML.
    local_ai = overrides.get("ai", {})
    if "protected_key" in local_ai:
        ai = cfg["ai"]
        cfg["_ai_key_saved"] = True
        try:
            ai["api_key"] = windows_credentials.unprotect(
                local_ai["protected_key"], _service_id(ai, "provider"))
        except (ValueError, OSError):
            # Never silently try another key after a profile or endpoint change.
            ai["api_key"] = ""
            cfg["_ai_key_unavailable"] = True
    cfg["_path"] = str(p)
    cfg["_root"] = str(p.parent)
    cfg["_local_path"] = str(local)
    return cfg


def without_api_keys(data: dict) -> dict:
    """Strip legacy credentials before loading or persisting user settings."""
    if not isinstance(data, dict):
        raise ValueError("配置内容必须为对象")
    clean = copy.deepcopy(data)
    ai = clean.get("ai")
    if isinstance(ai, dict):
        ai.pop("api_key", None)
        tts = ai.get("tts")
        if isinstance(tts, dict):
            tts.pop("api_key", None)
    return clean


def compose(user: dict, path: str | pathlib.Path | None = None, *,
            read_env: bool = True) -> dict:
    """把用户层合成为一份完整配置并在返回前校验。"""
    cfg = _merge(DEFAULTS, without_api_keys(user))
    if isinstance(cfg.get("ai"), dict):
        cfg["ai"].pop("protected_key", None)
    cfg.pop("_ai_key_saved", None)
    cfg.pop("_ai_key_unavailable", None)
    managed = path is None and installed_mode()
    if managed:
        data = data_dir()
        cfg["logging"]["dir"] = str(data / "logs")
        cfg["logging"]["qa_log"] = str(data / "logs" / "qa.jsonl")
        cfg["logging"]["miss_log"] = str(data / "logs" / "intent_miss.jsonl")
    _clamp_ai(cfg)
    cfg["_ai_learn_dir"] = str(_ai_learn_dir(
        pathlib.Path(path) if path is not None else None))
    validate(cfg)
    if read_env:
        _apply_ai_env(cfg)
    return cfg


_CREDENTIAL_SCOPES = (
    ("provider", "LITTLE_NAVIGATOR_AI_KEY"),
    ("adapter", "LITTLE_NAVIGATOR_TTS_KEY"),
)


def _service_id(service: dict, kind: str) -> str:
    """只标记目的服务，不保存旧 URL、密钥或密钥指纹。"""
    address = service["base_url"].strip().rstrip("/")
    identity = json.dumps([service[kind], address], ensure_ascii=False)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _apply_ai_env(cfg: dict) -> None:
    """只在启动时读取环境密钥。已更换服务的配置须与原目的服务一致。"""
    ai = cfg["ai"]
    for kind, env_name in _CREDENTIAL_SCOPES:
        service = ai if kind == "provider" else ai["tts"]
        key = os.environ.get(env_name)
        if key and ("env_service" not in service or service["env_service"] == _service_id(service, kind)):
            service["api_key"] = key


def bind_session_keys(current: dict, candidate: dict, patch: dict, disk: dict) -> None:
    """只继承同服务密钥。仅显式输入的问答密钥可随本地配置原子保存。"""
    for kind, env_name in _CREDENTIAL_SCOPES:
        path = ("ai",) if kind == "provider" else ("ai", "tts")
        old, new, requested = current, candidate, patch
        for part in path:
            old, new, requested = old[part], new[part], requested.get(part, {})
        old_id = _service_id(old, kind)
        unchanged = old_id == _service_id(new, kind)
        new["api_key"] = requested.get("api_key", old["api_key"] if unchanged else "")
        if kind == "provider":
            if "api_key" in requested or not unchanged:
                disk.get("ai", {}).pop("protected_key", None)
                if windows_credentials.SUPPORTED and new["api_key"]:
                    try:
                        record = windows_credentials.protect(
                            new["api_key"], _service_id(new, kind))
                    except (ValueError, OSError):
                        raise ValueError("Windows 无法加密问答密钥，设置未保存。请检查当前用户账户后重试。") from None
                    disk.setdefault("ai", {})["protected_key"] = record
            elif current.get("_ai_key_unavailable"):
                candidate["_ai_key_unavailable"] = True
            if "protected_key" in disk.get("ai", {}):
                candidate["_ai_key_saved"] = True
        if not unchanged and os.environ.get(env_name) and "env_service" not in new:
            dest = disk
            for part in path:
                dest = dest.setdefault(part, {})
            dest["env_service"] = new["env_service"] = old_id


def _ai_learn_dir(origin: pathlib.Path | None = None) -> pathlib.Path:
    """学习库目录：安装版放用户数据目录，便携版放运行目录。"""
    if origin is not None:
        return origin.parent / "ai_learn"
    return data_dir() / "ai_learn"


def resolve(cfg: dict, rel: str) -> pathlib.Path:
    """把配置里的相对路径解析成绝对路径（相对项目根）。"""
    p = pathlib.Path(rel)
    return p if p.is_absolute() else (pathlib.Path(cfg.get("_root", runtime_dir())) / p).resolve()


def validate(cfg: dict) -> None:
    """配置出错时明确拒绝；避免错误设定写盘后让下次启动崩溃。

    旧版配置里残留的 voice_pack / intent / playback.ducking / ai.mode /
    ai.ack / ai.disambiguate 等已移除字段会被宽容忽略，避免老用户升级报错。
    """
    for section in DEFAULTS:
        if not isinstance(cfg.get(section), dict):
            raise ValueError(f"{section} 必须是配置对象")
    if cfg["ui"].get("theme") not in ("system", "light", "dark"):
        raise ValueError("ui.theme 必须为 system、light 或 dark")
    if not isinstance(cfg["ui"].get("auto_listen"), bool):
        raise ValueError("ui.auto_listen 必须为布尔值")
    if not isinstance(cfg["telemetry"].get("ring_buffer"), dict):
        raise ValueError("telemetry.ring_buffer 必须为对象")
    if not isinstance(cfg["playback"]["enabled"], bool):
        raise ValueError("playback.enabled 必须为布尔值")
    checks = [
        ("playback", "volume", 0, 1),
        ("asr", "num_threads", 1, 16),
        ("ptt", "poll_ms", 1, 1000),
        ("ptt", "min_hold_ms", 50, 8000),
        ("ptt", "max_hold_s", 0.1, 30),
        ("telemetry", "poll_hz", 1, 120),
    ]
    for section, key, lo, hi in checks:
        value = cfg[section][key]
        if not _finite_number(value) or not lo <= value <= hi:
            raise ValueError(f"{section}.{key} 必须在 {lo}–{hi} 范围内")
    if not isinstance(cfg["asr"]["num_threads"], int):
        raise ValueError("asr.num_threads 必须为整数")
    if cfg["ptt"]["min_hold_ms"] >= cfg["ptt"]["max_hold_s"] * 1000:
        raise ValueError("误触阈值必须小于最大录音时长")
    if cfg["telemetry"]["provider"] not in ("sim", "irsdk"):
        raise ValueError("未知遥测来源")
    if cfg["asr"]["model"] not in ("sense-voice", "zipformer-ctc", "streaming-zip"):
        raise ValueError("未知 ASR 模型")
    from .listener import resolve_vk
    binding = cfg["ptt"].get("binding")
    if binding is not None:
        if (not isinstance(binding, dict) or binding.get("type") != "wheel"
                or not isinstance(binding.get("guid"), str) or len(binding["guid"]) != 32):
            raise ValueError("方向盘绑定无效")
        if (isinstance(binding.get("button"), bool) or not isinstance(binding.get("button"), int)
                or not 0 <= binding["button"] < 256):
            raise ValueError("方向盘按钮编号无效")
        for key in ("name", "serial", "path"):
            if key in binding and not isinstance(binding[key], str):
                raise ValueError("方向盘设备标识无效")
    if isinstance(cfg["ptt"]["vk"], bool) or not 1 <= resolve_vk(cfg["ptt"]["vk"]) <= 254:
        raise ValueError("PTT 键码必须在 1–254 范围内")
    keep = cfg["telemetry"]["ring_buffer"]["keep_laps"]
    if isinstance(keep, bool) or not isinstance(keep, int) or not 1 <= keep <= 100:
        raise ValueError("keep_laps 必须为 1–100 的整数")
    for section, key in [("ptt", "input_device"), ("playback", "device")]:
        value = cfg[section].get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, str))
                                  or (isinstance(value, int) and value < 0)):
            raise ValueError(f"{section}.{key} 必须为设备名、非负序号或 null")
    if not isinstance(cfg["proactive_radio"].get("enabled"), bool):
        raise ValueError("proactive_radio.enabled 必须为布尔值")
    _validate_car_control(cfg)
    _validate_overlay(cfg)
    _validate_ai(cfg)


def _validate_car_control(cfg: dict) -> None:
    cc = cfg.get("car_control")
    if not isinstance(cc, dict):
        raise ValueError("car_control 必须是配置对象")
    for key in ("enabled", "verify"):
        if not isinstance(cc.get(key), bool):
            raise ValueError(f"car_control.{key} 必须为布尔值")


_OVERLAY_CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def _validate_overlay(cfg: dict) -> None:
    """Overlay 段校验。"""
    ov = cfg.get("overlay")
    if not isinstance(ov, dict):
        raise ValueError("overlay 必须是配置对象")
    if not isinstance(ov.get("enabled"), bool):
        raise ValueError("overlay.enabled 必须为布尔值")
    opacity = ov.get("opacity")
    if isinstance(opacity, bool) or not isinstance(opacity, (int, float)):
        raise ValueError("overlay.opacity 必须在 0.2–1.0 范围内")
    if isinstance(opacity, float) and not math.isfinite(opacity):
        raise ValueError("overlay.opacity 必须在 0.2–1.0 范围内")
    if not 0.2 <= opacity <= 1.0:
        raise ValueError("overlay.opacity 必须在 0.2–1.0 范围内")
    if ov.get("corner") not in _OVERLAY_CORNERS:
        raise ValueError(f"overlay.corner 必须是 {_OVERLAY_CORNERS} 之一")
    for key, lo, hi in (("margin", 0, 400), ("width", 480, 1200),
                        ("height", 140, 400)):
        value = ov.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise ValueError(f"overlay.{key} 必须为 {lo}–{hi} 的整数")
    toggle = ov.get("toggle_key")
    if not isinstance(toggle, str) or not toggle.strip():
        raise ValueError("overlay.toggle_key 必须为非空字符串")
    for key in ("x", "y"):
        value = ov.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) \
                or not -10000 <= value <= 10000:
            raise ValueError(f"overlay.{key} 必须为 null 或 -10000–10000 的整数")


_TTS_ADAPTERS = ("off", "doubao", "openai", "local")
LOCAL_TTS_VOICES = ("naidou", "naiwa")
THINKING_MODES = ("off", "low")


def _validate_ai(cfg: dict) -> None:
    """AI 与 TTS 段校验。"""
    ai = cfg.get("ai")
    if not isinstance(ai, dict):
        raise ValueError("ai 必须是配置对象")
    if not isinstance(ai.get("enabled"), bool):
        raise ValueError("ai.enabled 必须为布尔值")
    if not isinstance(ai.get("llm_first", False), bool):
        raise ValueError("ai.llm_first 必须为布尔值")
    if ai.get("thinking_mode") not in THINKING_MODES:
        raise ValueError(f"ai.thinking_mode 必须是 {THINKING_MODES} 之一")
    for key in ("provider", "base_url", "api_key", "model"):
        if not isinstance(ai.get(key), str):
            raise ValueError(f"ai.{key} 必须为字符串")
    for key in ("timeout_s", "max_tokens", "max_answer_chars",
                "rate_limit_per_min"):
        value = ai.get(key)
        if not _finite_number(value) or value < 0:
            raise ValueError(f"ai.{key} 必须为非负数")

    tts = ai.get("tts")
    if not isinstance(tts, dict):
        raise ValueError("ai.tts 必须是配置对象")
    if tts.get("adapter") not in _TTS_ADAPTERS:
        raise ValueError(f"ai.tts.adapter 必须是 {_TTS_ADAPTERS} 之一")
    if tts.get("local_voice", "naidou") not in LOCAL_TTS_VOICES:
        raise ValueError("ai.tts.local_voice 必须是 naidou 或 naiwa")
    tts_timeout = tts.get("timeout_s")
    if not _finite_number(tts_timeout) or not 0 < tts_timeout <= 2.5:
        raise ValueError("ai.tts.timeout_s 必须是 0–2.5 之间的有限数")
    sample_rate = tts.get("sample_rate")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) \
            or not 8000 <= sample_rate <= 192000:
        raise ValueError("ai.tts.sample_rate 必须是 8000–192000 的整数")
    for key in ("base_url", "api_key", "model", "voice", "speaker",
                "resource_id", "format", "model_dir", "prompt_wav",
                "prompt_text"):
        if not isinstance(tts.get(key), str):
            raise ValueError(f"ai.tts.{key} 必须为字符串")
    for key in ("num_threads", "num_steps"):
        val = tts.get(key)
        if isinstance(val, bool) or not isinstance(val, int) or not 1 <= val <= 16:
            raise ValueError(f"ai.tts.{key} 必须是 1–16 的整数")
    speed = tts.get("speed")
    if not _finite_number(speed) or not 0.5 <= speed <= 2.0:
        raise ValueError("ai.tts.speed 必须是 0.5–2.0 之间的有限数")
    if not isinstance(tts.get("radio_fx"), bool):
        raise ValueError("ai.tts.radio_fx 必须为布尔值")
