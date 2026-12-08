"""配置加载。"""
from __future__ import annotations

import pathlib
import sys
import copy
import math
import os
import shutil
from typing import Any

import yaml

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

    打包版把 config.yaml、models/、build/ 都放在 exe 旁边，
    这样用户能直接看见、替换语音包和模型。
    """
    if is_frozen():
        return pathlib.Path(sys.executable).resolve().parent
    return ROOT


def installed_mode() -> bool:
    return is_frozen() and (runtime_dir() / 'installed-mode').is_file()


def data_dir() -> pathlib.Path:
    """安装版资源只读，所有用户数据独立保存；便携版仍用原目录。"""
    if not installed_mode():
        return runtime_dir()
    override = os.environ.get('LITTLE_NAVIGATOR_DATA_DIR')
    base = pathlib.Path(override) if override else pathlib.Path(os.environ.get('LOCALAPPDATA', pathlib.Path.home() / 'AppData' / 'Local')) / 'LittleNavigator'
    if not base.is_absolute():
        raise ValueError('用户数据目录必须为绝对路径')
    return base


def local_config_path(cfg_path=None) -> pathlib.Path:
    if cfg_path is not None:
        return pathlib.Path(cfg_path).resolve().parent / 'config.local.yaml'
    return data_dir() / 'config.local.yaml'


def migrate_user_data(destination: pathlib.Path) -> None:
    """只迁移旧覆盖层和冷却记录，保留原件且不覆盖已有用户数据。"""
    destination.mkdir(parents=True, exist_ok=True)
    for name in ('config.local.yaml', 'state/cooldown.json'):
        old, new = runtime_dir() / name, destination / name
        if old.is_file() and not new.exists() and old.resolve() != new.resolve():
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old, new)

DEFAULTS: dict[str, Any] = {
    "voice_pack": {
        "telemetry_dir": None,
        "dir": "D:/iRacing/sound/spcc/Mandarin-CNTW-Xusheng_Chen",
        "cooldown": 4,
        "state_file": "./state/cooldown.json",
    },
    "telemetry": {
        "provider": "irsdk",
        "poll_hz": 60,
        "thread_priority": "below_normal",
        "ring_buffer": {"keep_laps": 20},
        "trend_window_s": 6.0,
    },
    "intent": {
        "l1_keyword": {"enabled": True},
        "voice_strict": True,
        "l3_llm": {"enabled": False},
        "miss_log": {"enabled": True, "path": "./logs/intent_miss.jsonl"},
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
    "logging": {"level": "info", "dir": "./logs", "qa_log": "./logs/qa.jsonl"},
    # 语音改车：通过 iRacing 广播消息操作进站服务勾选。
    # **默认关闭**。打开后语音说「换胎」「加十升油」会真的改游戏里的进站设置。
    "car_control": {
        "enabled": False,
        "verify": True,        # 发送后回读 PitSvFlags 确认真的生效
    },
    # AI 比赛工程师。默认关闭——不配也能照常使用，行为与接入前完全一致。
    # api_key 刻意不在这里：config.yaml 随安装包分发，密钥走
    # config.local.yaml 或环境变量 LITTLE_NAVIGATOR_AI_KEY。
    "ai": {
        "enabled": False,
        "mode": "whitelist",           # whitelist | analysis_key | full | all
        # 全局停止本地播报（v1.5.2）：仅 all 档生效。开启后规则答案/本地拒绝/
        # 看屏幕提示/AI 失败回退都不出声，只把文字写进 Overlay 与历史；
        # 改车确认与等待语音（ack）保留——它们是操作反馈，不是问答。
        "global_stop_local": True,
        # 思考模式（v1.5.2）：off=关闭（默认，最快）；low=不关闭但思考强度最低。
        # 只对识别得出的服务商下发参数（见 src/llm_engine.py 的 provider 判定）。
        "thinking_mode": "off",
        "provider": "custom",          # 仅用于界面预填，不参与运行时逻辑
        "base_url": "",
        "api_key": "",
        "model": "",
        "timeout_s": 3.0,
        "max_tokens": 300,
        "max_answer_chars": 60,
        "rate_limit_per_min": 6,
        "analysis_key": None,          # {vk: int, binding: dict} 或 None
        # 等待语音：真正请求模型前先播一句「稍等我一下」，填补空场。
        # 素材缺失或播放失败都静默跳过，绝不挡住主流程。
        "ack": {"enabled": True},
        # 意图仲裁（v1.5.5）：本地匹配器低置信度 / 两个意图分数接近时，
        # 让模型只从候选意图里挑一个，再由本地规则回答遥测——模型不接触
        # 遥测数值。默认开启，但 ai.enabled 默认 false，所以不配 AI 不生效。
        # timeout_s：只判一次意图，必须远短于回答预算（0.3–3.0 秒）。
        # min_confidence：低于它视为「没判出来」，上层退回本地处理。
        "disambiguate": {
            "enabled": True,
            "timeout_s": 1.0,
            "min_confidence": 0.6,
        },
        "whitelist_intents": [
            "query_laptime", "query_pit", "query_fuel", "query_gap",
            "query_opponent", "query_weather", "query_damage",
        ],
        "tts": {
            "adapter": "off",          # off | doubao | openai | local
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
            "num_threads": 4,          # local CPU 线程数（1–16）
            "speed": 1.0,              # local 语速（0.5–2.0）
            "num_steps": 4,            # local 流匹配步数（1–16）
            "prompt_wav": "",          # local 参考音频，留空默认 model_dir/prompt.wav
            "prompt_text": "",         # local 参考文本，留空默认读 model_dir/prompt.txt
        },
    },
    # 桌面 Overlay 第二窗口。默认关闭——多一个置顶窗口会挡住游戏画面，
    # 只有用户明确打开才出现。窗口由 app/ 侧消费这些值，src 只负责校验与默认值。
    "overlay": {
        "enabled": False,
        "opacity": 0.85,               # 0.2–1.0
        "corner": "top-right",         # top-left | top-right | bottom-left | bottom-right
        "margin": 24,                  # 0–400（与屏幕边缘的距离，像素）
        "width": 720,                  # 480–1200
        "height": 200,                 # 140–400
        "toggle_key": "Ctrl+Alt+O",    # 显示/隐藏快捷键
        # 绝对坐标（v1.5.2）：null = 按 corner+margin 排；整数 = 用户拖出来的位置。
        "x": None,
        "y": None,
    },
}

# AI 配置的硬上限钳制表：(键路径, 是否整数, 硬上限常量名)
# 放在 load() 合并之后、validate() 之前——用户可以把延迟调更小，调大无效。
# 审查提醒过：ai_constants 若没有生产调用方，硬上限形同虚设。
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
    """是不是一个有限实数：排除 bool，int 直接算有限。

    把 10**400 交给 math.isfinite 会抛 OverflowError，接口层当成 500
    吐出去（审计 S11）。int 本身就是有限值，不必问浮点。
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


def _merge(base: dict, override: dict) -> dict:
    """合并配置层。必须深拷贝 base。

    以前是 dict(base) 浅拷贝，用户没覆盖的嵌套段仍与 DEFAULTS 共享对象；
    _apply_ai_env 再往 cfg["ai"]["api_key"] 写环境变量时，改的就是
    DEFAULTS 本身——下一次 load() 会带上一次的环境密钥（审计 S09）。
    """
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
    """读配置并补齐默认值。

    界面改的设定写进同目录的 config.local.yaml（覆盖层），
    config.yaml 保持人工维护、注释不被程序破坏。
    """
    p = (pathlib.Path(path) if path else runtime_dir() / "config.yaml").resolve()
    user = {}
    if p.exists():
        user = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    local = local_config_path(path)
    managed = path is None and installed_mode()
    if managed:
        migrate_user_data(data_dir())
    if local.exists():
        user = _merge(user, yaml.safe_load(local.read_text(encoding="utf-8")) or {})
    cfg = compose(user, path)
    cfg["_path"] = str(p)
    cfg["_root"] = str(p.parent)
    cfg['_local_path'] = str(local)
    return cfg


def compose(user: dict, path: str | pathlib.Path | None = None) -> dict:
    """把「用户层」合成为一份完整配置并**在返回前校验**。

    load() 与保存配置共用这一条管线：保存时先用它验证要写盘的候选，
    通过了才落盘——避免「先写坏文件、再 reload 报错」把用户配置卡死
    （审计 S07）。返回的字典仍然不含 _path/_root/_local_path，
    由调用方决定（保存流程不需要重读文件）。
    """
    cfg = _merge(DEFAULTS, user)
    managed = path is None and installed_mode()
    if managed:
        # 用户覆盖层不能把可写文件重新定向到只读安装目录。
        data = data_dir()
        cfg['voice_pack']['state_file'] = str(data / 'state' / 'cooldown.json')
        cfg['logging']['dir'] = str(data / 'logs')
        cfg['logging']['qa_log'] = str(data / 'logs' / 'qa.jsonl')
        cfg['intent']['miss_log']['path'] = str(data / 'logs' / 'intent_miss.jsonl')
    _clamp_ai(cfg)
    _apply_ai_env(cfg)
    cfg['_ai_learn_dir'] = str(_ai_learn_dir(
        pathlib.Path(path) if path is not None else None))
    validate(cfg)
    return cfg


def _apply_ai_env(cfg: dict) -> None:
    """环境变量里的密钥优先级最高，方便临时换 key 而不动配置文件。"""
    key = os.environ.get("LITTLE_NAVIGATOR_AI_KEY")
    if key:
        cfg.setdefault("ai", {})["api_key"] = key


def _ai_learn_dir(origin: pathlib.Path | None = None) -> pathlib.Path:
    """学习库目录：安装版放用户数据目录，便携版放运行目录。

    绝不写进安装目录——那里是只读的，而且升级会覆盖。

    审计 A17：显式 ``--config`` 是「换一套配置跑」的意思，但学习库以前
    一律落在共享运行目录，两套配置会互相污染对方的学习数据。现在只要
    配置来自显式路径，学习库就跟着那份配置走（同目录 ai_learn），
    默认路径的行为保持不变。
    """
    if origin is not None:
        return origin.parent / "ai_learn"
    return data_dir() / "ai_learn"


def resolve(cfg: dict, rel: str) -> pathlib.Path:
    """把配置里的相对路径解析成绝对路径（相对项目根）。"""
    p = pathlib.Path(rel)
    return p if p.is_absolute() else (pathlib.Path(cfg.get("_root", runtime_dir())) / p).resolve()


def validate(cfg: dict) -> None:
    """配置出错时明确拒绝；避免错误设定写盘后让下次启动崩溃。"""
    for section in DEFAULTS:
        if not isinstance(cfg.get(section), dict):
            raise ValueError(f"{section} 必须是配置对象")
    # v1.6.0 起 playback.ducking（播报时压低游戏音量）已整体移除：
    # 这里不再校验它，旧配置里的残留键会被原样合并但不读不用——加载不报错。
    for section, key in [("intent", "l1_keyword"),
                         ("intent", "miss_log"), ("telemetry", "ring_buffer")]:
        if not isinstance(cfg[section].get(key), dict):
            raise ValueError(f"{section}.{key} 必须为对象")
    for section, key in [("playback", "enabled"), ("intent", "voice_strict")]:
        if not isinstance(cfg[section][key], bool):
            raise ValueError(f"{section}.{key} 必须为布尔值")
    for section, key in [("intent", "l1_keyword"), ("intent", "miss_log")]:
        if not isinstance(cfg[section][key]["enabled"], bool):
            raise ValueError(f"{section}.{key}.enabled 必须为布尔值")
    checks = [
        ("playback", "volume", 0, 1), ("asr", "num_threads", 1, 16),
        ("ptt", "poll_ms", 1, 1000), ("ptt", "min_hold_ms", 50, 8000),
        ("ptt", "max_hold_s", 0.1, 30), ("telemetry", "poll_hz", 1, 120),
        ("voice_pack", "cooldown", 0, 98),
    ]
    for section, key, lo, hi in checks:
        value = cfg[section][key]
        if not _finite_number(value) or not lo <= value <= hi:
            raise ValueError(f"{section}.{key} 必须在 {lo}–{hi} 范围内")
    for section, key in [("asr", "num_threads"), ("voice_pack", "cooldown")]:
        if not isinstance(cfg[section][key], int):
            raise ValueError(f"{section}.{key} 必须为整数")
    if cfg["ptt"]["min_hold_ms"] >= cfg["ptt"]["max_hold_s"] * 1000:
        raise ValueError("误触阈值必须小于最大录音时长")
    if cfg["telemetry"]["provider"] not in ("sim", "irsdk"):
        raise ValueError("未知遥测来源")
    if cfg["asr"]["model"] not in ("sense-voice", "zipformer-ctc", "streaming-zip"):
        raise ValueError("未知 ASR 模型")
    from .listener import resolve_vk
    binding=cfg['ptt'].get('binding')
    if binding is not None:
        if not isinstance(binding,dict) or binding.get('type')!='wheel' or not isinstance(binding.get('guid'),str) or len(binding['guid'])!=32:
            raise ValueError('方向盘绑定无效')
        if isinstance(binding.get('button'),bool) or not isinstance(binding.get('button'),int) or not 0<=binding['button']<256:
            raise ValueError('方向盘按钮编号无效')
        for key in ('name','serial','path'):
            if key in binding and not isinstance(binding[key],str):raise ValueError('方向盘设备标识无效')
    if isinstance(cfg["ptt"]["vk"], bool) or not 1 <= resolve_vk(cfg["ptt"]["vk"]) <= 254:
        raise ValueError("PTT 键码必须在 1–254 范围内")
    keep = cfg["telemetry"]["ring_buffer"]["keep_laps"]
    if isinstance(keep, bool) or not isinstance(keep, int) or not 1 <= keep <= 100:
        raise ValueError("keep_laps 必须为 1–100 的整数")
    for section, key in [("ptt", "input_device"), ("playback", "device")]:
        value = cfg[section].get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value,(int,str)) or isinstance(value,int) and value<0):
            raise ValueError(f"{section}.{key} 必须为设备名、非负序号或 null")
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


# Overlay 窗口四个角：写错会静默跑到屏幕外，用户以为窗口没出来，所以必须在校验期拒绝。
_OVERLAY_CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")


def _validate_overlay(cfg: dict) -> None:
    """Overlay 段校验。范围与默认值都对应桌面端窗口约束，越界直接拒绝。"""
    ov = cfg.get("overlay")
    if not isinstance(ov, dict):
        raise ValueError("overlay 必须是配置对象")
    if not isinstance(ov.get("enabled"), bool):
        raise ValueError("overlay.enabled 必须为布尔值")
    opacity = ov.get("opacity")
    if isinstance(opacity, bool) or not isinstance(opacity, (int, float)):
        raise ValueError("overlay.opacity 必须在 0.2–1.0 范围内")
    # 先只对 float 调 isfinite：超大 int 传给 math.isfinite 会先转 float 抛
    # OverflowError，那是一个畸形配置，应该走 ValueError 而不是崩在别处。
    if isinstance(opacity, float) and not math.isfinite(opacity):
        raise ValueError("overlay.opacity 必须在 0.2–1.0 范围内")
    if not 0.2 <= opacity <= 1.0:
        raise ValueError("overlay.opacity 必须在 0.2–1.0 范围内")
    if ov.get("corner") not in _OVERLAY_CORNERS:
        raise ValueError(f"overlay.corner 必须是 {_OVERLAY_CORNERS} 之一")
    for key, lo, hi in (("margin", 0, 400), ("width", 480, 1200),
                        ("height", 140, 400)):
        value = ov.get(key)
        # 宽高/边距是像素整数：像素没有小数，浮点值是配置写错而不是要四舍五入。
        if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
            raise ValueError(f"overlay.{key} 必须为 {lo}–{hi} 的整数")
    toggle = ov.get("toggle_key")
    if not isinstance(toggle, str) or not toggle.strip():
        raise ValueError("overlay.toggle_key 必须为非空字符串")
    # 绝对坐标（v1.5.2）：null 表示「按 corner+margin 排」，整数是拖出来的位置。
    # 上限刻意给得宽（±10000）：多屏/超宽屏用户的负坐标是正常的，这里只挡
    # 「明显不是像素」的值（比如误填了 10 万），不假装知道他的屏幕有多大。
    for key in ("x", "y"):
        value = ov.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) \
                or not -10000 <= value <= 10000:
            raise ValueError(f"overlay.{key} 必须为 null 或 -10000–10000 的整数")


_AI_MODES = ("whitelist", "analysis_key", "full", "all")
_TTS_ADAPTERS = ("off", "doubao", "openai", "local")
THINKING_MODES = ("off", "low")


def _validate_ai(cfg: dict) -> None:
    """AI 段校验。风格与既有 validate 一致：不合法就抛，不静默纠正。"""
    ai = cfg.get("ai")
    if not isinstance(ai, dict):
        raise ValueError("ai 必须是配置对象")
    if not isinstance(ai.get("enabled"), bool):
        raise ValueError("ai.enabled 必须为布尔值")
    if not isinstance(ai.get("global_stop_local"), bool):
        raise ValueError("ai.global_stop_local 必须为布尔值")
    if ai.get("thinking_mode") not in THINKING_MODES:
        raise ValueError(f"ai.thinking_mode 必须是 {THINKING_MODES} 之一")
    tts = ai.get("tts")
    if not isinstance(tts, dict):
        raise ValueError("ai.tts 必须是配置对象")
    if tts.get("adapter") not in _TTS_ADAPTERS:
        raise ValueError(f"ai.tts.adapter 必须是 {_TTS_ADAPTERS} 之一")
    # 以前只校验 ai.timeout_s，TTS 自己的超时从未校验：NaN / 负数 / 字符串
    # 都能写进覆盖层，下次启动才炸（审计 S07）。写盘前先挡住。
    tts_timeout = tts.get("timeout_s")
    if not _finite_number(tts_timeout) or not 0 < tts_timeout <= 2.5:
        raise ValueError("ai.tts.timeout_s 必须是 0–2.5 之间的有限数")
    sample_rate = tts.get("sample_rate")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int)             or not 8000 <= sample_rate <= 192000:
        raise ValueError("ai.tts.sample_rate 必须是 8000–192000 的整数")
    if ai.get("mode") not in _AI_MODES:
        raise ValueError(f"ai.mode 必须是 {_AI_MODES} 之一")
    for key in ("base_url", "api_key", "model"):
        if not isinstance(ai.get(key), str):
            raise ValueError(f"ai.{key} 必须为字符串")
    for key in ("timeout_s", "max_tokens", "max_answer_chars",
                "rate_limit_per_min"):
        value = ai.get(key)
        if not _finite_number(value) or value < 0:
            raise ValueError(f"ai.{key} 必须为非负数")
    if not isinstance(ai.get("whitelist_intents"), list) or \
            not all(isinstance(x, str) for x in ai["whitelist_intents"]):
        raise ValueError("ai.whitelist_intents 必须为字符串列表")

    analysis_key = ai.get("analysis_key")
    if analysis_key is not None:
        if not isinstance(analysis_key, dict):
            raise ValueError("ai.analysis_key 必须为对象或 null")
        vk = analysis_key.get("vk")
        if isinstance(vk, bool) or not isinstance(vk, int) or not 1 <= vk <= 254:
            raise ValueError("ai.analysis_key.vk 必须在 1–254 范围内")

    tts = ai.get("tts")
    if not isinstance(tts, dict):
        raise ValueError("ai.tts 必须为配置对象")

    ack = ai.get("ack")
    if not isinstance(ack, dict):
        raise ValueError("ai.ack 必须为配置对象")
    if not isinstance(ack.get("enabled"), bool):
        raise ValueError("ai.ack.enabled 必须为布尔值")

    # 意图仲裁（v1.5.5）：仲裁只判一次意图，预算必须比回答短；
    # min_confidence 是「判不出来」的阈值，0–1 之外没有语义。
    disambiguate = ai.get("disambiguate")
    if not isinstance(disambiguate, dict):
        raise ValueError("ai.disambiguate 必须为配置对象")
    if not isinstance(disambiguate.get("enabled"), bool):
        raise ValueError("ai.disambiguate.enabled 必须为布尔值")
    judge_timeout = disambiguate.get("timeout_s")
    if isinstance(judge_timeout, bool) or not isinstance(judge_timeout, (int, float)) \
            or not 0.3 <= judge_timeout <= 3.0:
        raise ValueError("ai.disambiguate.timeout_s 必须在 0.3–3.0 秒内")
    min_confidence = disambiguate.get("min_confidence")
    if isinstance(min_confidence, bool) \
            or not isinstance(min_confidence, (int, float)) \
            or not 0.0 <= min_confidence <= 1.0:
        raise ValueError("ai.disambiguate.min_confidence 必须在 0–1 之间")
    if tts.get("adapter") not in _TTS_ADAPTERS:
        raise ValueError(f"ai.tts.adapter 必须是 {_TTS_ADAPTERS} 之一")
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


def ai_disambiguate_view(cfg: dict | None) -> dict:
    """AI 意图仲裁的三个**只读**配置值（给 engine.ai_config_view 用）。

    返回键名与 `ai_config_view` 的对外字段一致（`disambiguate_*`），
    调用方直接 `view.update(ai_disambiguate_view(cfg))` 即可。
    只派生布尔/数值，不读取也不包含任何密钥；坏值/缺字段用默认值兜底，
    保证界面永远读得出来（validate 已保证正常路径不会走到兜底）。
    """
    ai = (cfg or {}).get("ai") if isinstance(cfg, dict) else None
    ai = ai if isinstance(ai, dict) else {}
    raw = ai.get("disambiguate")
    raw = raw if isinstance(raw, dict) else {}
    defaults = {"enabled": True, "timeout_s": 1.0, "min_confidence": 0.6}

    def number(key: str) -> float:
        value = raw.get(key, defaults[key])
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return float(defaults[key])
        return float(value)

    enabled = raw.get("enabled")
    return {
        "disambiguate_enabled": enabled if isinstance(enabled, bool)
        else defaults["enabled"],
        "disambiguate_timeout_s": number("timeout_s"),
        "disambiguate_min_confidence": number("min_confidence"),
    }
