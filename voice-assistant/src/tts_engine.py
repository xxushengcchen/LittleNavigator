"""语音合成：把模型生成的文字念出来。

可选层，默认关闭。未配置时行为与「只出文字」完全一致——文字照常显示，
不发声。这一点很重要：TTS 失败不该让用户失去答案。

三种适配器：
  · doubao   火山引擎豆包 v3 单向流式，NDJSON 分段返回 base64 音频
  · openai   OpenAI 兼容 `POST {base_url}/audio/speech`，直接返回二进制
  · local    本地离线 `sherpa-onnx` ZipVoice-Distill（纯 CPU、免 API Key、
             复用现有 sherpa-onnx 依赖，零新增 Python 包）

为什么不 import `scripts/tts_doubao.py`：那个目录在 PyInstaller 打包产物
里不存在（spec 只收 `src/` 与 `app/`）。复制核心解析逻辑，代价是两处维护，
换来打包后能真的跑起来。
"""
from __future__ import annotations

import base64
import io
import json
import pathlib
import re
import sys
import threading
import urllib.error
import urllib.request
import wave

import numpy as np

from . import http_transport
from . import ai_constants as const

_DOUBAO_ENDPOINT = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
_DOUBAO_DONE = 20000000          # 豆包流结束码

_ADAPTERS = ("doubao", "openai", "local", "off")

# 低于这个长度的音频当作失败：多数是服务返回了空壳或错误页
_MIN_AUDIO_BYTES = 512

# 本地 ZipVoice-Distill 峰值防削波上限，避免转 int16 时出现爆音/削波
_LOCAL_MAX_PEAK = 0.92

# 孤立英文赛车口令与缩写在使用中文词表的 ZipVoice 中会被静音跳过或读出怪异重音，
# 在本地 ZipVoice 发声前统一规整为自然流畅的中文赛车口语。
_LOCAL_TEXT_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bclear\s+left\b", re.IGNORECASE), "左侧已清空"),
    (re.compile(r"\bclear\s+right\b", re.IGNORECASE), "右侧已清空"),
    (re.compile(r"\bclear\b", re.IGNORECASE), "已清空"),
    (re.compile(r"\byellow\s+flag\b", re.IGNORECASE), "黄旗"),
    (re.compile(r"\bblue\s+flag\b", re.IGNORECASE), "蓝旗"),
    (re.compile(r"\bwhite\s+flag\b", re.IGNORECASE), "白旗"),
    (re.compile(r"\bgreen\s+flag\b", re.IGNORECASE), "绿旗"),
    (re.compile(r"\bblack\s+flag\b", re.IGNORECASE), "黑旗"),
    (re.compile(r"\bred\s+flag\b", re.IGNORECASE), "红旗"),
    (re.compile(r"\bcheckered\s+flag\b", re.IGNORECASE), "格子旗"),
    (re.compile(r"\bmeatball\s+flag\b", re.IGNORECASE), "肉丸旗"),
    (re.compile(r"\bslow\s+down\b", re.IGNORECASE), "减速罚时"),
    (re.compile(r"\bcar\s+left\b", re.IGNORECASE), "左边有车"),
    (re.compile(r"\bcar\s+right\b", re.IGNORECASE), "右边有车"),
    (re.compile(r"\bthree\s+wide\b", re.IGNORECASE), "三车并排"),
    (re.compile(r"\bbox\s+box\b", re.IGNORECASE), "进站"),
    (re.compile(r"\bsafety\s+car\b", re.IGNORECASE), "安全车"),
    (re.compile(r"\bbrake\s+bias\b", re.IGNORECASE), "刹车平衡"),
    (re.compile(r"\bvsc\b", re.IGNORECASE), "虚拟安全车"),
    (re.compile(r"\bsc\b", re.IGNORECASE), "安全车"),
    (re.compile(r"\bdrs\b", re.IGNORECASE), "减阻尾翼"),
    (re.compile(r"\bers\b", re.IGNORECASE), "能量回收"),
    (re.compile(r"\babs\b", re.IGNORECASE), "防抱死"),
    (re.compile(r"\btc\b", re.IGNORECASE), "牵引力控制"),
    (re.compile(r"\bbb\b", re.IGNORECASE), "刹车平衡"),
    (re.compile(r"\bpb\b", re.IGNORECASE), "个人最快"),
    (re.compile(r"\bsr\b", re.IGNORECASE), "安全分"),
    (re.compile(r"\birating\b", re.IGNORECASE), "积分"),
    (re.compile(r"\bdelta\b", re.IGNORECASE), "圈速差"),
    (re.compile(r"\bpit\b", re.IGNORECASE), "进站"),
    (re.compile(r"\bbox\b", re.IGNORECASE), "进站"),
)

_CN_DIGITS = "零一二三四五六七八九"
_CN_SMALL_UNITS = ("", "十", "百", "千")

# 进程内懒加载缓存：ZipVoice 冷加载约 0.5s，复用已加载实例可避免配置刷新后反复重载。
_LOCAL_CACHE_LOCK = threading.Lock()
_LOCAL_CACHE: dict[tuple, object] = {}


class TtsError(RuntimeError):
    """语音合成失败。调用方据此降级为「只显示文字」。"""


def _section_to_cn(n: int) -> str:
    """将 0..9999 转为中文读法（如 105 -> 一百零五，12 -> 十二）。"""
    if n == 0:
        return ""
    if 10 <= n < 20:
        return "十" + (_CN_DIGITS[n % 10] if n % 10 else "")
    parts: list[str] = []
    zero_pending = False
    for pos in range(3, -1, -1):
        d = (n // (10 ** pos)) % 10
        if d == 0:
            if parts:
                zero_pending = True
        else:
            if zero_pending:
                parts.append("零")
                zero_pending = False
            parts.append(_CN_DIGITS[d] + _CN_SMALL_UNITS[pos])
    return "".join(parts)


def _int_to_cn(n: int) -> str:
    """将非负整数转为标准中文口语读法。"""
    if n == 0:
        return "零"
    if n < 0:
        return "负" + _int_to_cn(-n)
    if n >= 100_000_000:
        yi, rem = divmod(n, 100_000_000)
        head = _int_to_cn(yi) + "亿"
        if rem == 0:
            return head
        sep = "零" if rem < 10_000_000 else ""
        return head + sep + _int_to_cn(rem)
    if n >= 10_000:
        wan, rem = divmod(n, 10_000)
        head = _section_to_cn(wan) + "万"
        if rem == 0:
            return head
        sep = "零" if rem < 1_000 else ""
        tail = ("一" + _section_to_cn(rem)) if (10 <= rem < 20) else _section_to_cn(rem)
        return head + sep + tail
    return _section_to_cn(n)


def _digits_to_cn(digits: str) -> str:
    return "".join(_CN_DIGITS[int(ch)] for ch in digits if "0" <= ch <= "9")


def _num_str_to_cn(raw: str) -> str:
    """将阿拉伯数字（含正负号、小数点）转为中文读法，保证数值口径零误差。"""
    s = raw.strip()
    prefix = ""
    if s.startswith("+"):
        prefix = "加"
        s = s[1:]
    elif s.startswith("-"):
        prefix = "负"
        s = s[1:]
    if "." in s:
        int_part, frac_part = s.split(".", 1)
        int_cn = _int_to_cn(int(int_part)) if int_part else "零"
        frac_cn = _digits_to_cn(frac_part)
        return f"{prefix}{int_cn}点{frac_cn}" if frac_cn else f"{prefix}{int_cn}"
    return prefix + _int_to_cn(int(s))


def normalize_local_tts_text(text: str, *, keep_racing_english: bool = False) -> str:
    """本地离线 ZipVoice 发声前的赛车中文口语化规整（不改写任何数值口径）。

    - `keep_racing_english=False`（仅中文词表兜底）：把英文赛车口令与缩写转为自然中文，避免 OOV 静音跳过；
    - `keep_racing_english=True`（已加载英文/赛车词典）：保留自然英文赛车术语（如 Overcut / PB / TC / P1），
      仅将阿拉伯数字、小数、圈速、百分比与计量单位规整为标准中文口语。
    """
    out = (text or "").strip()
    if not out:
        return ""

    # 1. 常见英文赛车口令与缩写（仅在缺少英文词典时转中文，避免 OOV 吞词）
    if not keep_racing_english:
        for pattern, repl in _LOCAL_TEXT_REPLACEMENTS:
            out = pattern.sub(repl, out)

        # 2. 赛车编号（名次 P4 -> 第四、弯道 T3 -> 三号弯、赛段 S2 -> 第二赛段）
        out = re.sub(
            r"(?<![A-Za-z0-9])P(\d{1,2})(?![A-Za-z0-9])",
            lambda m: f"第{_int_to_cn(int(m.group(1)))}",
            out,
            flags=re.IGNORECASE,
        )
        out = re.sub(
            r"(?<![A-Za-z0-9])T(\d{1,2})(?![A-Za-z0-9])",
            lambda m: f"{_int_to_cn(int(m.group(1)))}号弯",
            out,
            flags=re.IGNORECASE,
        )
        out = re.sub(
            r"(?<![A-Za-z0-9])S([1-3])(?![A-Za-z0-9])",
            lambda m: f"第{_int_to_cn(int(m.group(1)))}赛段",
            out,
            flags=re.IGNORECASE,
        )
    else:
        # 有英文词典时仅转换 T3 -> 三号弯 / S2 -> 第二赛段，保留 P1..P9 / GT3 / LMP2
        out = re.sub(
            r"(?<![A-Za-z0-9])T(\d{1,2})(?![A-Za-z0-9])",
            lambda m: f"{_int_to_cn(int(m.group(1)))}号弯",
            out,
            flags=re.IGNORECASE,
        )
        out = re.sub(
            r"(?<![A-Za-z0-9])S([1-3])(?![A-Za-z0-9])",
            lambda m: f"第{_int_to_cn(int(m.group(1)))}赛段",
            out,
            flags=re.IGNORECASE,
        )

    # 3. 圈速与倒计时（1:41.32 -> 一分四十一秒三二，1:05.08 -> 一分零五秒零八）
    def _repl_laptime(m: re.Match[str]) -> str:
        mins = int(m.group(1))
        sec_str = m.group(2)
        secs = int(sec_str)
        frac = m.group(3)
        sec_cn = (f"零{_int_to_cn(secs)}" if sec_str.startswith("0") and secs < 10 else _int_to_cn(secs))
        return f"{_int_to_cn(mins)}分{sec_cn}秒{_digits_to_cn(frac)}"

    out = re.sub(r"(?<!\d)(\d{1,2}):(\d{2})\.(\d{1,3})(?!\d)", _repl_laptime, out)

    def _repl_clock(m: re.Match[str]) -> str:
        mins = int(m.group(1))
        sec_str = m.group(2)
        secs = int(sec_str)
        sec_cn = (f"零{_int_to_cn(secs)}" if sec_str.startswith("0") and secs < 10 else _int_to_cn(secs))
        return f"{_int_to_cn(mins)}分{sec_cn}秒"

    out = re.sub(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)", _repl_clock, out)

    # 4. 百分比（85% -> 百分之八十五，-3.2% -> 负百分之三点二）
    def _repl_pct(m: re.Match[str]) -> str:
        raw = m.group(1)
        if raw.startswith("-"):
            return "负百分之" + _num_str_to_cn(raw[1:])
        if raw.startswith("+"):
            return "加百分之" + _num_str_to_cn(raw[1:])
        return "百分之" + _num_str_to_cn(raw)

    out = re.sub(r"([+-]?\d+(?:\.\d+)?)\s*%", _repl_pct, out)

    # 5. 紧跟数字的计量单位
    out = re.sub(r"km\s*/\s*h", "公里每小时", out, flags=re.IGNORECASE)
    out = re.sub(r"\bmph\b", "英里每小时", out, flags=re.IGNORECASE)
    out = re.sub(r"\bkpa\b", "千帕", out, flags=re.IGNORECASE)
    out = re.sub(r"\bpsi\b", "胎压", out, flags=re.IGNORECASE)
    out = re.sub(r"\brpm\b", "转", out, flags=re.IGNORECASE)
    out = re.sub(r"(?:℃|°\s*C|°)", "度", out, flags=re.IGNORECASE)
    out = re.sub(r"(\d+(?:\.\d+)?)\s*ms(?![A-Za-z])", r"\1毫秒", out, flags=re.IGNORECASE)
    out = re.sub(r"(\d+(?:\.\d+)?)\s*kg(?![A-Za-z])", r"\1公斤", out, flags=re.IGNORECASE)
    out = re.sub(r"(\d+(?:\.\d+)?)\s*L(?![A-Za-z])", r"\1升", out, flags=re.IGNORECASE)
    out = re.sub(r"(\d+(?:\.\d+)?)\s*s(?![A-Za-z])", r"\1秒", out, flags=re.IGNORECASE)
    out = re.sub(r"(\d+(?:\.\d+)?)\s*m(?![A-Za-z])", r"\1米", out, flags=re.IGNORECASE)

    # 6. 数值区间（3-5 / 3~5 / 3–5 -> 三到五）
    out = re.sub(
        r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)\s*[-~–—]\s*(\d+(?:\.\d+)?)(?![A-Za-z0-9])",
        lambda m: f"{_num_str_to_cn(m.group(1))}到{_num_str_to_cn(m.group(2))}",
        out,
    )

    # 7. 其余独立正负数、小数与整数（不破坏 P4 / GT3 / LMP2 里的编号）
    out = re.sub(
        r"(?<![A-Za-z0-9])([+-]?\d+(?:\.\d+)?)(?![A-Za-z0-9])",
        lambda m: _num_str_to_cn(m.group(1)),
        out,
    )

    # 8. 去掉重复词（如原文已写「黄旗 Yellow Flag」替换后变成「黄旗 黄旗」）
    out = re.sub(
        r"(黄旗|蓝旗|白旗|绿旗|黑旗|红旗|格子旗|肉丸旗|已清空|左侧已清空|右侧已清空|左边有车|右边有车|三车并排|进站|安全车|个人最快)(?:\s*\1)+",
        r"\1",
        out,
    )
    # 消除中文字符之间多余空格，保持播报连贯
    out = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip()


def _default_local_model_dir() -> pathlib.Path:
    """默认本地 TTS 模型目录：打包后 = exe 旁边 models/tts；源码运行 = 项目根 models/tts。"""
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent / "models" / "tts"
    return pathlib.Path(__file__).resolve().parents[2] / "models" / "tts"


def _pick_first_file(directory: pathlib.Path, candidates: tuple[str, ...]) -> pathlib.Path | None:
    for name in candidates:
        p = directory / name
        if p.is_file():
            return p
    return None


def _read_wav_mono_float32(path: pathlib.Path) -> tuple[list[float], int]:
    """读取 16-bit PCM WAV 为单声道 float32 样本列表与采样率。"""
    try:
        with wave.open(str(path), "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            width = wf.getsampwidth()
            raw = wf.readframes(wf.getnframes())
    except (OSError, wave.Error) as exc:
        raise TtsError(f"无法读取本地参考音频 {path.name}：{exc}") from exc
    if width != 2:
        raise TtsError(f"本地参考音频必须为 16-bit PCM WAV：{path.name}")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1).astype(np.float32)
    if data.size == 0:
        raise TtsError(f"本地参考音频为空：{path.name}")
    return data.tolist(), sr


def apply_team_radio_fx(samples, sample_rate: int) -> np.ndarray:
    """纯 NumPy 模拟车队无线电音效（Team Radio DSP，< 2 ms CPU、零新依赖）。

    处理链路：
      1. 320–3300 Hz 余弦过渡带通滤波 + 1.4–2.4 kHz 轻中频穿透增益（清晰穿出引擎声）；
      2. 柔和 tanh 动态压缩/轻过载，模拟车队对讲机质感；
      3. 极轻频带内底噪（-44 dBFS）+ 28 ms 起播电台提示音 + 35 ms 尾音静噪咔哒。
    """
    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    sr = int(sample_rate)
    if x.size == 0 or sr <= 0:
        return x

    # 1. 频域平滑带通（320–3300 Hz）+ 1.4–2.4 kHz 穿透增益
    n = x.size
    freqs = np.fft.rfftfreq(n, d=1.0 / sr)
    spec = np.fft.rfft(x)

    # 高通滚降 180 -> 340 Hz，低通滚降 3100 -> 3600 Hz
    hp = np.clip((freqs - 180.0) / 160.0, 0.0, 1.0)
    hp = 0.5 - 0.5 * np.cos(np.pi * hp)
    lp = np.clip((3600.0 - freqs) / 500.0, 0.0, 1.0)
    lp = 0.5 - 0.5 * np.cos(np.pi * lp)
    # 中频存在感微提（+2.5 dB @ ~1.9 kHz）
    presence = 1.0 + 0.32 * np.exp(-0.5 * ((freqs - 1900.0) / 550.0) ** 2)
    band = (hp * lp * presence).astype(np.float32)

    y = np.fft.irfft(spec * band, n=n).astype(np.float32)

    # 2. 柔和动态压缩 + 轻微无线电饱和
    rms = float(np.sqrt(np.mean(y * y))) if y.size else 0.0
    if rms > 1e-4:
        y = y * (0.16 / rms)
    drive = 1.45
    y = np.tanh(y * drive) / np.tanh(drive)

    # 3. 极轻带限无线电载波纹理（固定种子，确定性可复现）
    rng = np.random.default_rng(2026)
    noise = rng.standard_normal(n).astype(np.float32)
    noise_bp = np.fft.irfft(np.fft.rfft(noise) * (hp * lp).astype(np.float32), n=n).astype(np.float32)
    n_rms = float(np.sqrt(np.mean(noise_bp * noise_bp))) or 1.0
    y = y + noise_bp * (0.006 / n_rms)

    # 4. 起止车队电台 PTT 提示音（28 ms 轻巧短哔）+ 尾部 35 ms 静噪微咔哒
    beep_len = max(1, int(sr * 0.028))
    t_b = np.arange(beep_len, dtype=np.float32) / sr
    env_b = np.sin(np.pi * np.linspace(0.0, 1.0, beep_len, dtype=np.float32)) ** 2
    start_cue = (0.14 * env_b * np.sin(2.0 * np.pi * 1320.0 * t_b)).astype(np.float32)
    gap = np.zeros(max(1, int(sr * 0.025)), dtype=np.float32)

    tail_len = max(1, int(sr * 0.035))
    tail_noise = rng.standard_normal(tail_len).astype(np.float32)
    tail_env = np.linspace(1.0, 0.0, tail_len, dtype=np.float32) ** 1.8
    end_cue = (0.045 * tail_env * tail_noise).astype(np.float32)

    out = np.concatenate([start_cue, gap, y, gap, end_cue]).astype(np.float32)
    peak = float(np.max(np.abs(out)))
    if peak > 0.90:
        out = out * (0.90 / peak)
    return out


def apply_team_radio_wav(wav_bytes: bytes) -> bytes:
    """对 16-bit PCM WAV 字节叠加车队无线电音效；非 WAV 格式原样返回。"""
    if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            width = wf.getsampwidth()
            raw = wf.readframes(wf.getnframes())
    except (OSError, wave.Error):
        return wav_bytes
    if width != 2 or not raw:
        return wav_bytes
    arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1).astype(np.float32)
    processed = apply_team_radio_fx(arr, sr)
    return _samples_to_wav_bytes(processed, sr, max_peak=0.90)


def _samples_to_wav_bytes(samples, sample_rate: int,
                          max_peak: float = _LOCAL_MAX_PEAK) -> bytes:
    """将浮点波形峰值归一（防削波）后编码为内存 16-bit PCM 单声道 WAV 字节。"""
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return b""
    peak = float(np.max(np.abs(arr)))
    if peak > max_peak > 0:
        arr = arr * (max_peak / peak)
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm)
    return buf.getvalue()


def _resolve_local_assets(model_dir: pathlib.Path,
                          prompt_wav_cfg: str = "",
                          prompt_text_cfg: str = "") -> dict:
    """检查本地 ZipVoice-Distill 模型目录完整性并返回解析后的路径。"""
    if not model_dir.is_dir():
        raise TtsError(f"本地 TTS 模型目录不存在：{model_dir}")

    encoder = _pick_first_file(model_dir, ("encoder.int8.onnx", "encoder.onnx"))
    decoder = _pick_first_file(model_dir, ("decoder.int8.onnx", "decoder.onnx"))
    vocoder = _pick_first_file(model_dir, ("vocos_24khz.onnx", "vocoder.onnx"))
    tokens = _pick_first_file(model_dir, ("tokens.txt",))
    lexicon = _pick_first_file(model_dir, ("lexicon.txt",))
    data_dir = model_dir / "espeak-ng-data"

    missing: list[str] = []
    if encoder is None:
        missing.append("encoder.int8.onnx")
    if decoder is None:
        missing.append("decoder.int8.onnx")
    if vocoder is None:
        missing.append("vocos_24khz.onnx")
    if tokens is None:
        missing.append("tokens.txt")
    if lexicon is None:
        missing.append("lexicon.txt")
    if not data_dir.is_dir():
        missing.append("espeak-ng-data/")

    if prompt_wav_cfg:
        pw = pathlib.Path(prompt_wav_cfg)
        prompt_wav = pw if pw.is_absolute() else (model_dir / pw).resolve()
    else:
        prompt_wav = model_dir / "prompt.wav"
    if not prompt_wav.is_file():
        missing.append(prompt_wav.name)

    prompt_text = (prompt_text_cfg or "").strip()
    if not prompt_text:
        pt_file = model_dir / "prompt.txt"
        if pt_file.is_file():
            prompt_text = pt_file.read_text(encoding="utf-8").strip()
    if not prompt_text:
        missing.append("prompt.txt")

    if missing:
        raise TtsError("本地 TTS 模型不完整，缺少：" + "、".join(missing))

    lexicons: list[pathlib.Path] = [lexicon]
    for extra_name in ("lexicon-en-us.txt", "lexicon-racing.txt"):
        extra_p = model_dir / extra_name
        if extra_p.is_file():
            lexicons.append(extra_p)

    return {
        "model_dir": model_dir,
        "encoder": encoder,
        "decoder": decoder,
        "vocoder": vocoder,
        "tokens": tokens,
        "lexicon": lexicon,
        "lexicons": lexicons,
        "has_en_lexicon": len(lexicons) > 1,
        "data_dir": data_dir,
        "prompt_wav": prompt_wav,
        "prompt_text": prompt_text,
    }


def _create_sherpa_zipvoice(assets: dict, num_threads: int):
    """构造 sherpa-onnx ZipVoice OfflineTts 实例（抽成独立函数便于测试替换）。"""
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise TtsError(f"缺少 sherpa-onnx 依赖：{exc}") from exc

    if not hasattr(sherpa_onnx, "OfflineTtsZipvoiceModelConfig"):
        raise TtsError("当前 sherpa-onnx 版本过旧，不支持 ZipVoice，请升级至 >=1.13.6")

    lexicons = assets.get("lexicons") or [assets["lexicon"]]
    lexicon_arg = ",".join(str(p) for p in lexicons)

    cfg = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            zipvoice=sherpa_onnx.OfflineTtsZipvoiceModelConfig(
                tokens=str(assets["tokens"]),
                encoder=str(assets["encoder"]),
                decoder=str(assets["decoder"]),
                vocoder=str(assets["vocoder"]),
                data_dir=str(assets["data_dir"]),
                lexicon=lexicon_arg,
                feat_scale=0.1,
                t_shift=0.5,
                target_rms=0.1,
                guidance_scale=1.0,
            ),
            num_threads=int(num_threads),
            provider="cpu",
            debug=False,
        ),
        max_num_sentences=1,
    )
    return sherpa_onnx.OfflineTts(cfg)


def _get_cached_local_engine(assets: dict, num_threads: int):
    """按模型与参考音指纹缓存 (OfflineTts, prompt_samples, prompt_sr, prompt_text)。"""
    pw: pathlib.Path = assets["prompt_wav"]
    enc: pathlib.Path = assets["encoder"]
    dec: pathlib.Path = assets["decoder"]
    lex_sig = tuple((str(p.resolve()), p.stat().st_mtime_ns) for p in (assets.get("lexicons") or [assets["lexicon"]]))
    key = (
        str(enc.resolve()), enc.stat().st_mtime_ns,
        str(dec.resolve()), dec.stat().st_mtime_ns,
        str(assets["vocoder"].resolve()),
        lex_sig,
        str(pw.resolve()), pw.stat().st_mtime_ns,
        assets["prompt_text"],
        int(num_threads),
    )
    with _LOCAL_CACHE_LOCK:
        cached = _LOCAL_CACHE.get(key)
        if cached is not None:
            return cached
        tts = _create_sherpa_zipvoice(assets, num_threads)
        prompt_samples, prompt_sr = _read_wav_mono_float32(pw)
        bundle = (tts, prompt_samples, prompt_sr, assets["prompt_text"])
        _LOCAL_CACHE.clear()   # 只保留当前一套，避免切换目录时内存常驻多份模型
        _LOCAL_CACHE[key] = bundle
        return bundle


def _post(url: str, body: dict, headers: dict, timeout: float) -> bytes:
    """POST 一次并取回音频字节。

    走 http_transport：不跟随跳转（S02，避免把密钥转发到别的域名）、
    限 8 MiB、按墙钟返回（A13/A14）。
    """
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    try:
        return http_transport.fetch_bytes(
            "POST", url, headers, data, deadline_s=timeout,
            max_bytes=http_transport.DEFAULT_AUDIO_LIMIT)
    except http_transport.HttpFailure as exc:
        raise TtsError(exc.message) from None


def _parse_doubao(raw: bytes) -> bytes:
    """把 NDJSON 流里所有 base64 音频段拼起来。"""
    audio = bytearray()
    for line in raw.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        code = obj.get("code")
        if code == _DOUBAO_DONE:
            break
        if code not in (0, None):
            raise TtsError(f"code={code} {obj.get('message')}")
        chunk = obj.get("data")
        if chunk:
            try:
                audio += base64.b64decode(chunk)
            except (ValueError, TypeError) as exc:
                raise TtsError(f"音频分段解码失败：{exc}") from exc
    return bytes(audio)


def fix_streaming_wav(audio: bytes) -> bytes:
    """修正流式 WAV 的占位长度字段。

    实测豆包返回的 WAV 头里 RIFF 与 data 的长度都是 0xFFFFFFFF（流式占位）。
    Python 的 `wave` 会照单全收，于是 3 万字节的音频被解析成 37 小时——
    `player.py` 按声明长度读会撑爆内存，或播出噪音。

    这里把两个长度字段改成真实值。不是 WAV 就原样返回，不猜。
    """
    if len(audio) < 44 or audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        return audio
    out = bytearray(audio)
    # RIFF 块长度 = 总长 - 8
    if int.from_bytes(out[4:8], "little") == 0xFFFFFFFF:
        out[4:8] = (len(out) - 8).to_bytes(4, "little")
    # 找 data chunk，修正其长度
    pos = 12
    while pos + 8 <= len(out):
        cid = bytes(out[pos:pos + 4])
        size = int.from_bytes(out[pos + 4:pos + 8], "little")
        if cid == b"data":
            if size == 0xFFFFFFFF or size > len(out) - pos - 8:
                out[pos + 4:pos + 8] = (len(out) - pos - 8).to_bytes(4, "little")
            break
        if size == 0xFFFFFFFF or size <= 0:
            break              # 结构异常，不再往下找
        pos += 8 + size + (size & 1)
    return bytes(out)


class TtsEngine:
    """一个可复用的合成器。构造时就校验适配器与凭据，避免调用时才发现没配。"""

    def __init__(self, adapter: str, config: dict):
        if adapter not in _ADAPTERS:
            raise ValueError(f"未知的 TTS 适配器：{adapter}")
        self.adapter = adapter
        self.config = dict(config or {})
        # 合成预算比 LLM 短：它在 LLM 之后跑，总预算 6.0s 里只剩 2.5s
        self.timeout_s = const.clamp(
            self.config.get("timeout_s", const.TTS_DEADLINE_HARD_MAX),
            const.TTS_DEADLINE_HARD_MAX, "ai.tts.timeout_s")
        self._local_lock = threading.Lock()

    # ------------------------------------------------------------------
    def _require(self, *keys: str) -> None:
        missing = [k for k in keys if not self.config.get(k)]
        if missing:
            raise TtsError(f"TTS 缺少配置：{', '.join(missing)}")

    def _local_model_dir(self) -> pathlib.Path:
        raw = str(self.config.get("model_dir") or "").strip()
        if raw:
            p = pathlib.Path(raw)
            if p.is_absolute():
                return p
            base = self.config.get("_root")
            if base:
                return (pathlib.Path(base) / p).resolve()
            return p.resolve()
        models_dir = self.config.get("_models_dir")
        if models_dir:
            return (pathlib.Path(models_dir) / "tts").resolve()
        return _default_local_model_dir()

    def _synth_local(self, text: str) -> bytes:
        model_dir = self._local_model_dir()
        assets = _resolve_local_assets(
            model_dir,
            prompt_wav_cfg=str(self.config.get("prompt_wav") or "").strip(),
            prompt_text_cfg=str(self.config.get("prompt_text") or "").strip(),
        )
        spoken = normalize_local_tts_text(
            text,
            keep_racing_english=bool(assets.get("has_en_lexicon")),
        )
        if not spoken:
            raise TtsError("文本为空")
        num_threads = int(self.config.get("num_threads") or 4)
        speed = float(self.config.get("speed") or 1.0)
        num_steps = int(self.config.get("num_steps") or 4)
        # 实测 ZipVoice 在超短句（<=8 实字，如“已取消换胎。”）叠加 speed>1.0 时
        # 容易出现尾字截断或 num_frames <= prompt_feat_len 返回空音频；短句自动封顶 1.0。
        core_len = len(re.sub(r"[\s，。！？、；：,.!?;:]+", "", spoken))
        eff_speed = min(speed, 1.0) if core_len <= 8 else speed
        try:
            tts, prompt_samples, prompt_sr, prompt_text = _get_cached_local_engine(
                assets, num_threads)
            with self._local_lock:
                audio = tts.generate(
                    spoken,
                    prompt_text=prompt_text,
                    prompt_samples=prompt_samples,
                    sample_rate=prompt_sr,
                    speed=eff_speed,
                    num_steps=num_steps,
                )
                # 若参考音频较长且高语速触发空输出，自动降回 1.0 倍速兜底一次
                if (audio is None or len(audio.samples) == 0) and eff_speed > 1.0:
                    audio = tts.generate(
                        spoken,
                        prompt_text=prompt_text,
                        prompt_samples=prompt_samples,
                        sample_rate=prompt_sr,
                        speed=1.0,
                        num_steps=num_steps,
                    )
        except TtsError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TtsError(f"本地语音合成失败：{exc}") from exc
        return _samples_to_wav_bytes(audio.samples, audio.sample_rate)

    def _synth_doubao(self, text: str) -> bytes:
        self._require("api_key", "speaker")
        audio_params: dict = {
            "format": self.config.get("format", "wav"),
            "sample_rate": self.config.get("sample_rate", 16000),
        }
        if self.config.get("speech_rate") is not None:
            audio_params["speech_rate"] = self.config["speech_rate"]
        req_params: dict = {
            "text": text,
            "speaker": self.config["speaker"],
            "audio_params": audio_params,
        }
        if self.config.get("instruct"):
            req_params["context_texts"] = [self.config["instruct"]]
        body = {"user": {"uid": "little-navigator"}, "req_params": req_params}
        headers = {
            "Content-Type": "application/json",
            "X-Api-Key": self.config["api_key"],
            "X-Api-Resource-Id": self.config.get("resource_id", "seed-tts-2.0"),
        }
        try:
            raw = _post(_DOUBAO_ENDPOINT, body, headers, self.timeout_s)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:      # noqa: BLE001
                pass
            raise TtsError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TtsError(f"请求失败：{exc}") from exc
        return _parse_doubao(raw)

    def _synth_openai(self, text: str) -> bytes:
        self._require("base_url", "api_key")
        base = self.config["base_url"].rstrip("/")
        url = base if base.endswith("/audio/speech") else base + "/audio/speech"
        # 界面把「音色」存进 speaker（那个字段对豆包有意义），
        # OpenAI 兼容协议叫 voice。只读 voice 会让界面填的音色完全不生效
        # （实测：表单填 nova，实际请求仍是默认 alloy）。两个都认，voice 优先。
        voice = (self.config.get("voice") or self.config.get("speaker")
                 or "alloy")
        body = {
            "model": self.config.get("model") or "tts-1",
            "input": text,
            "voice": voice,
            "response_format": self.config.get("response_format") or "wav",
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config['api_key']}",
        }
        try:
            return _post(url, body, headers, self.timeout_s)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:      # noqa: BLE001
                pass
            raise TtsError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TtsError(f"请求失败：{exc}") from exc

    # ------------------------------------------------------------------
    def synth(self, text: str) -> bytes:
        """合成一段文字，返回音频字节。任何失败都抛 TtsError。"""
        if self.adapter == "off":
            raise TtsError("语音合成未启用")
        if not (text or "").strip():
            raise TtsError("文本为空")
        if self.adapter == "doubao":
            audio = self._synth_doubao(text)
        elif self.adapter == "local":
            audio = self._synth_local(text)
        else:
            audio = self._synth_openai(text)
        if len(audio) < _MIN_AUDIO_BYTES:
            raise TtsError(f"音频过短（{len(audio)} 字节），判定为失败")
        audio = fix_streaming_wav(audio)
        if bool(self.config.get("radio_fx")):
            audio = apply_team_radio_wav(audio)
        return audio

    def local_status(self) -> dict:
        """探测本地离线 TTS 模型目录是否完整（不加载模型、不抛异常）。"""
        if self.adapter != "local":
            return {"ready": self.adapter != "off", "model_dir": "", "error": None}
        model_dir = self._local_model_dir()
        try:
            _resolve_local_assets(
                model_dir,
                prompt_wav_cfg=str(self.config.get("prompt_wav") or ""),
                prompt_text_cfg=str(self.config.get("prompt_text") or ""),
            )
            return {"ready": True, "model_dir": str(model_dir), "error": None}
        except TtsError as exc:
            return {"ready": False, "model_dir": str(model_dir), "error": str(exc)}

    def test(self, text: str = "测试语音合成。") -> dict:
        """界面「测试合成」：合成一句短话，报告耗时与结果。"""
        import time

        started = time.monotonic()
        try:
            audio = self.synth(text or "测试语音合成。")
            return {"ok": True, "bytes": len(audio),
                    "latency_ms": round((time.monotonic() - started) * 1000)}
        except Exception as exc:       # noqa: BLE001
            return {"ok": False,
                    "latency_ms": round((time.monotonic() - started) * 1000),
                    "error": str(exc)[:200]}
