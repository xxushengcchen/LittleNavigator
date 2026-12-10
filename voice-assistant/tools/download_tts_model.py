"""下载并校验本地离线 ZipVoice-Distill (sherpa-onnx) 语音合成模型。

默认拉取官方开源发布包：
  1. sherpa-onnx-zipvoice-distill-int8-zh-en-emilia.tar.bz2
     （含 encoder.int8.onnx、decoder.int8.onnx、tokens.txt、lexicon.txt、espeak-ng-data/）
  2. vocos_24khz.onnx（24 kHz 神经声码器）

用法：
  python -m tools.download_tts_model
  python -m tools.download_tts_model --check
  python -m tools.download_tts_model --voice naiwa
  python -m tools.download_tts_model --voice naiwa --from-zip path/to/taoyuan_zipvoice_distill_onnx_v750.zip
  python -m tools.download_tts_model --dest path/to/models/tts
  python -m tools.download_tts_model --mirror https://ghfast.top/
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import wave
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ZIPVOICE_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "tts-models/sherpa-onnx-zipvoice-distill-int8-zh-en-emilia.tar.bz2"
)
VOCODER_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "vocoder-models/vocos_24khz.onnx"
)
EN_LEXICON_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "tts-models/lexicon-en-us.txt"
)
NAIWA_REPO = "xxushengcchen/LittleNavigator"
NAIWA_TAG = "tts-taoyuan-cc0-v1"
NAIWA_ASSET = "taoyuan_zipvoice_distill_onnx_v750.zip"
NAIWA_SHA256 = "1ec9404d75df31ceef3963f0214a9fd8cc6caefd4321cb3bd096a57498f21c7a"
NAIWA_FILES = frozenset({
    "encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt", "prompt.wav", "prompt.txt",
})
NAIWA_OPTIONAL_FILES = frozenset({"prompt_short.wav", "prompt_short.txt", "lexicon-racing.txt"})

# 赛车专有英文音标词典（仅补充 lexicon-en-us.txt 缺失或赛事专用读法的词条，绝不覆盖 en-us 原生已准确的品牌/地名）
_RACING_LEXICON: dict[str, str] = {
    # 轻量词界连字符：防止 sherpa-onnx 把 `-` 当 OOV 吞掉导致连续英文缩写（Mercedes-AMG-GT3 / BMW-M四-GT3）粘连漂移
    "-": "-",
    # 赛事缩写与策略术语（en-us 缺失，或如 abs 在 en-us 读作腹肌 /æbz/ 需覆盖为字母拼读）
    "overcut": "o ʊ v ɚ k ˈ ʌ t",
    "slipstream": "s l ˈ ɪ p s t ɹ i ː m",
    "pb": "p i ː b ˈ i ː",
    "tc": "t i ː s ˈ i ː",
    "abs": "e ɪ b i ː ˈ ɛ s",
    "drs": "d i ː ɑ ː ɹ ˈ ɛ s",
    "sr": "ɛ s ˈ ɑ ː ɹ",
    "amg": "e ɪ ɛ m d ʒ ˈ i ː",
    "gt3": "d ʒ i ː t i ː θ ɹ ˈ i ː",
    "gt4": "d ʒ i ː t i ː f ˈ ɔ ː ɹ",
    "gtp": "d ʒ i ː t i ː p ˈ i ː",
    "lmp2": "ɛ l ɛ m p i ː t ˈ u ː",
    "lmp3": "ɛ l ɛ m p i ː θ ɹ ˈ i ː",
    "tcr": "t i ː s i ː ˈ ɑ ː ɹ",
    "f3": "ɛ f θ ɹ ˈ i ː",
    "f4": "ɛ f f ˈ ɔ ː ɹ",
    "fia": "ɛ f a ɪ ˈ e ɪ",
    "m2": "ɛ m t ˈ u ː",
    "m4": "ɛ m f ˈ ɔ ː ɹ",
    "m8": "ɛ m ˈ e ɪ t",
    "v8": "v i ː ˈ e ɪ t",
    "r8": "ɑ ː ɹ ˈ e ɪ t",
    "z06": "z i ː o ʊ s ˈ ɪ k s",
    "mx5": "ɛ m ɛ k s f ˈ a ɪ v",
    "gr86": "d ʒ i ː ɑ ː ɹ e ɪ t i s ˈ ɪ k s",
    "nsx": "ɛ n ɛ s ˈ ɛ k s",
    "sr10": "ɛ s ɑ ː ɹ t ˈ ɛ n",
    "iracing": "a ɪ ɹ ˈ e ɪ s ɪ ŋ",
    "irating": "a ɪ ɹ ˈ e ɪ ɾ ɪ ŋ",
    "indycar": "ˈ ɪ n d i k ɑ ː ɹ",
    "huracan": "h ʊ ɹ ə k ˈ ɑ ː n",
    "ligier": "l i ʒ ˈ e ɪ",
    "p1": "p i ː w ˈ ʌ n",
    "p2": "p i ː t ˈ u ː",
    "p3": "p i ː θ ɹ ˈ i ː",
    "p4": "p i ː f ˈ ɔ ː ɹ",
    "p5": "p i ː f ˈ a ɪ v",
    "p6": "p i ː s ˈ ɪ k s",
    "p7": "p i ː s ˈ ɛ v ə n",
    "p8": "p i ː ˈ e ɪ t",
    "p9": "p i ː n ˈ a ɪ n",
    "p10": "p i ː t ˈ ɛ n",
    # lexicon-en-us.txt 缺失的 iRacing 赛道与标志性弯道
    "eau": "ˈ o ʊ",
    "rouge": "ɹ ˈ u ː ʒ",
    "kemmel": "k ˈ ɛ m ə l",
    "blanchimont": "b l ɑ ː n ʃ i m ˈ ɔ n",
    "pouhon": "p u ː h ˈ ɔ n",
    "monza": "m ˈ ɔ n z ə",
    "ascari": "ɑ ː s k ˈ ɑ ː ɹ i",
    "lesmo": "l ˈ ɛ z m o ʊ",
    "parabolica": "p æ ɹ ə b ˈ ɑ ː l ɪ k ə",
    "suzuka": "s u ː z ˈ u ː k ə",
    "degner": "d ˈ ɛ ɡ n ɚ",
    "nordschleife": "n ˈ ɔ ː ɹ d ʃ l a ɪ f ə",
    "nurburgring": "n ˈ ɜ ː b ɚ ɡ ɹ ɪ ŋ",
    "nürburgring": "n ˈ ɜ ː b ɚ ɡ ɹ ɪ ŋ",
    "karussell": "k ɑ ː ɹ u ː s ˈ ɛ l",
    "flugplatz": "f l ˈ u ː ɡ p l ɑ ː t s",
    "imola": "ˈ i ː m o ʊ l ə",
    "tamburello": "t æ m b ʊ ɹ ˈ ɛ l o ʊ",
    "acque": "ˈ ɑ ː k w e ɪ",
    "minerali": "m ɪ n ə ɹ ˈ ɑ ː l i",
    "rivazza": "ɹ i v ˈ ɑ ː t s ə",
    "maggotts": "m ˈ æ ɡ ə t s",
    "becketts": "b ˈ ɛ k ɪ t s",
    "interlagos": "ɪ n t ɚ l ˈ ɑ ː ɡ o ʊ s",
    "seca": "s ˈ e ɪ k ə",
    "mulsanne": "m u ː l s ˈ æ n",
    "zandvoort": "z ˈ æ n d v ɔ ː ɹ t",
    "hockenheim": "h ˈ ɑ ː k ə n h a ɪ m",
    "mugello": "m u ː d ʒ ˈ ɛ l o ʊ",
    "arrabbiata": "ɑ ː ɹ ɑ ː b i ˈ ɑ ː t ə",
    "portimao": "p ɔ ː ɹ t i m ˈ a ʊ",
    "okayama": "o ʊ k ɑ ː j ˈ ɑ ː m ə",
    "cota": "k ˈ o ʊ t ə",
    "esses": "ˈ ɛ s ɪ z",
}

_CORE_FILES = (
    "encoder.int8.onnx",
    "decoder.int8.onnx",
    "vocos_24khz.onnx",
    "tokens.txt",
    "lexicon.txt",
)


def _apply_mirror(url: str, mirror: str) -> str:
    m = (mirror or "").strip()
    if not m:
        return url
    if not m.endswith("/"):
        m += "/"
    return m + url


def _download_file(url: str, dest: pathlib.Path, label: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "LittleNavigator-TTS-Downloader/1.0"},
    )
    print(f"[下载] {label}\n       {url}", flush=True)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            downloaded = 0
            last_pct = -10
            with tmp.open("wb") as fh:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        if pct >= last_pct + 10 or downloaded == total:
                            last_pct = pct
                            mb = downloaded / (1024 * 1024)
                            tmb = total / (1024 * 1024)
                            print(f"       进度：{pct:3d}% ({mb:.1f} / {tmb:.1f} MiB)", flush=True)
        tmp.replace(dest)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


def _safe_extract_tar_bz2(archive: pathlib.Path, dest_dir: pathlib.Path) -> list[str]:
    """安全解压 tar.bz2，自动剥离顶层单一文件夹，并拒绝路径穿越与符号链接。"""
    dest_resolved = dest_dir.resolve()
    extracted: list[str] = []
    with tarfile.open(archive, "r:bz2") as tf:
        members = tf.getmembers()
        # 判断是否全部成员共享同一个顶层目录
        top_names = {
            pathlib.PurePosixPath(m.name).parts[0]
            for m in members
            if m.name and not m.name.startswith("/") and pathlib.PurePosixPath(m.name).parts
        }
        strip_top = len(top_names) == 1
        for m in members:
            if m.issym() or m.islnk() or m.isdev():
                continue
            parts = pathlib.PurePosixPath(m.name).parts
            if not parts or any(p in ("..", "") for p in parts) or m.name.startswith("/"):
                continue
            rel_parts = parts[1:] if strip_top else parts
            if not rel_parts:
                continue
            target = (dest_dir / pathlib.Path(*rel_parts)).resolve()
            if dest_resolved not in target.parents and target != dest_resolved:
                continue
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(m)
                if src is None:
                    continue
                with src, target.open("wb") as out:
                    shutil.copyfileobj(src, out, length=256 * 1024)
                extracted.append(str(pathlib.Path(*rel_parts)))
    return extracted


def _has_core_weights(dest_dir: pathlib.Path) -> bool:
    return (
        all((dest_dir / name).is_file() for name in _CORE_FILES)
        and (dest_dir / "espeak-ng-data").is_dir()
    )


def _check_status(dest_dir: pathlib.Path) -> tuple[bool, str]:
    """纯标准库校验模型目录完整性，不依赖 numpy/sherpa_onnx。"""
    if not dest_dir.is_dir():
        return False, f"本地 TTS 模型目录不存在：{dest_dir}"
    missing: list[str] = []
    enc = next((n for n in ("encoder.int8.onnx", "encoder.onnx") if (dest_dir / n).is_file()), None)
    dec = next((n for n in ("decoder.int8.onnx", "decoder.onnx") if (dest_dir / n).is_file()), None)
    voc = next((n for n in ("vocos_24khz.onnx", "vocoder.onnx") if (dest_dir / n).is_file()), None)
    if not enc:
        missing.append("encoder.int8.onnx")
    if not dec:
        missing.append("decoder.int8.onnx")
    if not voc:
        missing.append("vocos_24khz.onnx")
    for name in ("tokens.txt", "lexicon.txt"):
        if not (dest_dir / name).is_file():
            missing.append(name)
    if not (dest_dir / "espeak-ng-data").is_dir():
        missing.append("espeak-ng-data/")
    pw = dest_dir / "prompt.wav"
    pt = dest_dir / "prompt.txt"
    if not pw.is_file():
        missing.append("prompt.wav")
    prompt_text = pt.read_text(encoding="utf-8").strip() if pt.is_file() else ""
    if not prompt_text:
        missing.append("prompt.txt")
    if missing:
        return False, "本地 TTS 模型不完整，缺少：" + "、".join(missing)
    return True, (
        f"就绪：{dest_dir}\n"
        f"  encoder : {enc}\n"
        f"  decoder : {dec}\n"
        f"  vocoder : {voc}\n"
        f"  prompt  : prompt.wav ({prompt_text[:28]})"
    )


def _trim_wav(src: pathlib.Path, dst: pathlib.Path, max_seconds: float) -> None:
    """将参考 WAV 安全裁剪到指定秒数（16-bit PCM）。"""
    with wave.open(str(src), "rb") as wf:
        params = wf.getparams()
        n = min(wf.getnframes(), int(wf.getframerate() * max_seconds))
        raw = wf.readframes(n)
    with wave.open(str(dst), "wb") as out:
        out.setparams(params)
        out.writeframes(raw)


def _init_default_prompt(dest_dir: pathlib.Path, *, force: bool = False) -> bool:
    """若缺少 prompt.wav/prompt.txt，则从自带 test_wavs 初始化精简 2.8s 播音女声参考。

    将参考音频控制在 ~2.8 秒（而非完整 6.8 秒）可将 ZipVoice CPU 合成延迟降低约 55%–80%，
    同时避免超短句在高语速下触发 prompt_feat_len 保护。
    """
    pw = dest_dir / "prompt.wav"
    pt = dest_dir / "prompt.txt"
    if not force and pw.is_file() and pt.is_file() and pt.read_text(encoding="utf-8").strip():
        return False
    test_dir = dest_dir / "test_wavs"
    news_wav = test_dir / "news-female.wav"
    if news_wav.is_file():
        _trim_wav(news_wav, pw, 2.80)
        pt.write_text("各位村民，大家新年好！\n", encoding="utf-8")
        print(
            "[初始化] 已使用精简 2.8s 默认播音女声生成 prompt.wav / prompt.txt"
            "（建议自定义人声同样控制在 3–5 秒以获得最低延迟）",
            flush=True,
        )
        return True
    manifest = test_dir / "prompt.txt"
    if not manifest.is_file():
        return False
    entries: dict[str, str] = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or " " not in line:
            continue
        fname, text = line.split(" ", 1)
        entries[fname.strip()] = text.strip()
    for candidate in ("news-female-2.wav", "leijun-1.wav"):
        src_wav = test_dir / candidate
        if src_wav.is_file() and entries.get(candidate):
            shutil.copy2(src_wav, pw)
            pt.write_text(entries[candidate] + "\n", encoding="utf-8")
            print(f"[初始化] 已使用自带参考音色 {candidate} 生成 prompt.wav / prompt.txt", flush=True)
            return True
    return False


def _extract_naiwa(archive: pathlib.Path, destination: pathlib.Path) -> None:
    with archive.open("rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != NAIWA_SHA256:
            raise ValueError("naiwa 压缩包与官方 Release 的 SHA-256 不符")
    members = {}
    with zipfile.ZipFile(archive) as pack:
        for info in pack.infolist():
            path = pathlib.PurePosixPath(info.filename)
            if (info.is_dir() or path.is_absolute() or ".." in path.parts
                    or any("\\" in part or ":" in part for part in path.parts)
                    or path.name not in NAIWA_FILES | NAIWA_OPTIONAL_FILES):
                continue
            if path.name in members or not info.file_size:
                raise ValueError(f"naiwa 模型包含重复或空文件：{path.name}")
            members[path.name] = info
        missing = NAIWA_FILES - members.keys()
        if missing:
            raise ValueError("naiwa 模型包缺少：" + "、".join(sorted(missing)))
        for name, info in members.items():
            with pack.open(info) as source, (destination / name).open("wb") as target:
                shutil.copyfileobj(source, target)


def _install_naiwa(root: pathlib.Path, args: argparse.Namespace) -> int:
    from src.tts_engine import TtsEngine, TtsError

    voice = TtsEngine("local", {"model_dir": str(root), "local_voice": "naiwa"})
    target = root / "naiwa"
    if args.check or (target.is_dir() and not args.force and not args.from_zip):
        status = voice.local_status()
        print(status["error"] or f"naiwa 已就绪：{target}")
        return 0 if status["ready"] else 1
    try:
        root.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.is_junction():
            raise ValueError("naiwa 目标目录不能是链接")
        with tempfile.TemporaryDirectory(prefix=".naiwa-", dir=root) as tmp:
            staging = pathlib.Path(tmp)
            if args.from_zip:
                archive = pathlib.Path(args.from_zip).expanduser().resolve()
            else:
                archive = staging / NAIWA_ASSET
                gh = shutil.which("gh")
                if not gh:
                    raise ValueError("请登录 GitHub CLI 或通过 --from-zip 指定官方模型包")
                subprocess.run(
                    [gh, "release", "download", NAIWA_TAG, "--repo", NAIWA_REPO,
                     "--pattern", NAIWA_ASSET, "--output", str(archive)],
                    check=True,
                )
            model = staging / "model"
            model.mkdir()
            _extract_naiwa(archive, model)
            if args.keep_archive and not args.from_zip:
                shutil.copy2(archive, root / NAIWA_ASSET)
            previous = staging / "previous"
            if target.exists():
                target.rename(previous)
            try:
                model.rename(target)
                voice._local_assets()
            except (OSError, TtsError, ValueError):
                if target.exists():
                    target.rename(model)
                if previous.exists():
                    previous.rename(target)
                raise
        print(f"naiwa 已安装：{target}")
        return 0
    except (OSError, TtsError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        print("需先准备 models/tts 下的 naidou 和共享运行时。私有附件可用已登录的 gh 下载。", file=sys.stderr)
        return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="下载并校验本地 ZipVoice-Distill TTS 模型")
    parser.add_argument(
        "--dest",
        default=str(ROOT.parent / "models" / "tts"),
        help="目标模型目录（默认仓库根目录下的 models/tts）",
    )
    parser.add_argument(
        "--mirror",
        default="",
        help="可选 GitHub 下载加速前缀（例如 https://ghfast.top/）",
    )
    parser.add_argument("--force", action="store_true", help="即使文件已存在也强制重新下载")
    parser.add_argument("--voice", choices=("naidou", "naiwa"), default="naidou",
                        help="naidou 为原有模型，naiwa 为独立安装的训练版")
    parser.add_argument("--from-zip", help="已下载的官方 naiwa 压缩包，仅与 --voice naiwa 组合使用")
    parser.add_argument("--check", action="store_true", help="仅检查模型完整性，不下载")
    parser.add_argument("--keep-archive", action="store_true", help="保留原始 tar.bz2 压缩包")
    parser.add_argument("--no-default-prompt", action="store_true", help="不自动初始化默认参考音色")
    args = parser.parse_args(argv)

    dest_dir = pathlib.Path(args.dest).expanduser().resolve()
    if args.voice == "naiwa":
        return _install_naiwa(dest_dir, args)
    if args.from_zip:
        parser.error("--from-zip 需与 --voice naiwa 组合使用")
    if args.check:
        ok, msg = _check_status(dest_dir)
        print(msg)
        return 0 if ok else 1

    dest_dir.mkdir(parents=True, exist_ok=True)

    need_zipvoice = args.force or not (
        (dest_dir / "encoder.int8.onnx").is_file()
        and (dest_dir / "decoder.int8.onnx").is_file()
        and (dest_dir / "tokens.txt").is_file()
        and (dest_dir / "lexicon.txt").is_file()
        and (dest_dir / "espeak-ng-data").is_dir()
    )
    if need_zipvoice:
        archive = dest_dir / "sherpa-onnx-zipvoice-distill-int8-zh-en-emilia.tar.bz2"
        url = _apply_mirror(ZIPVOICE_URL, args.mirror)
        try:
            _download_file(url, archive, "ZipVoice-Distill int8 (zh-en-emilia)")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"[失败] 下载 ZipVoice 模型失败：{exc}", file=sys.stderr)
            return 2
        print(f"[解压] 正在解压到 {dest_dir} ...", flush=True)
        files = _safe_extract_tar_bz2(archive, dest_dir)
        print(f"[完成] 解压了 {len(files)} 个文件", flush=True)
        if not args.keep_archive:
            archive.unlink(missing_ok=True)
    else:
        print(f"[跳过] ZipVoice 核心权重已存在于 {dest_dir}", flush=True)

    vocoder_path = dest_dir / "vocos_24khz.onnx"
    if args.force or not vocoder_path.is_file():
        url = _apply_mirror(VOCODER_URL, args.mirror)
        try:
            _download_file(url, vocoder_path, "Vocos 24kHz 声码器")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"[失败] 下载声码器失败：{exc}", file=sys.stderr)
            return 2
    else:
        print(f"[跳过] 声码器已存在：{vocoder_path}", flush=True)

    en_lex_path = dest_dir / "lexicon-en-us.txt"
    if args.force or not en_lex_path.is_file():
        url = _apply_mirror(EN_LEXICON_URL, args.mirror)
        try:
            _download_file(url, en_lex_path, "英文音标词典 (lexicon-en-us.txt)")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"[警告] 英文音标词典下载失败（不影响中文播报）：{exc}", file=sys.stderr)
    else:
        print(f"[跳过] 英文音标词典已存在：{en_lex_path}", flush=True)

    racing_lex_path = dest_dir / "lexicon-racing.txt"
    if args.force or not racing_lex_path.is_file():
        lines = ["# Compact iRacing English lexicon (clean vowel length, no double-stress pause)"]
        lines.extend(f"{k} || {v}" for k, v in sorted(_RACING_LEXICON.items()))
        racing_lex_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"[完成] 已写入赛车英文词典：{racing_lex_path}", flush=True)

    if not args.no_default_prompt:
        _init_default_prompt(dest_dir)

    ok, msg = _check_status(dest_dir)
    print("\n" + msg)
    if not ok and _has_core_weights(dest_dir):
        print(
            "\n提示：核心模型已下载完整，只需放入 3–8 秒清晰的领航员参考音频：\n"
            f"  1) 16-bit PCM WAV：{dest_dir / 'prompt.wav'}\n"
            f"  2) 对应准确逐字稿：{dest_dir / 'prompt.txt'}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
