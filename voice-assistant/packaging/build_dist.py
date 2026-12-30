"""一键打包：出 exe，再把本地 ASR / TTS 模型与配置铺进发行目录。

    python packaging/build_dist.py               # 完整包（含本地 ASR 与离线 TTS 模型）
    python packaging/build_dist.py --no-assets   # 只出程序本体（体积小，开发自测用）
    python packaging/build_dist.py --zip         # 顺便压成 zip

产物：build/dist/小小领航员/
    小小领航员.exe          双击启动
    config.yaml             设置（相对路径，指向同目录的本地模型）
    models/sense-voice/     本地语音识别模型（SenseVoice）
    models/tts/             本地离线语音合成模型（ZipVoice-Distill，如有）
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import shutil
import subprocess
import sys
import zipfile

# 中文警告/错误统一 UTF-8 输出，避免 Windows 管道下 GBK 解码成乱码。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

VA = pathlib.Path(__file__).resolve().parents[1]        # voice-assistant/
PROJ = VA.parent                                        # iRacing spotter/
PKG = VA / "packaging"
DIST = PROJ / "build" / "dist"
APP_NAME = "小小领航员"
CUE_RELATIVE_PATH = pathlib.Path("assets/audio/radio_cue.wav")
CUE_SHA256 = "10c8146de94e00b9db7e18011cc8c877e7cc2ba8bf898fd634780edcdda6466c"


def check_release_cue(path: pathlib.Path) -> None:
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != CUE_SHA256:
        raise ValueError(f"发行提示音缺失或 SHA-256 不一致：{path}")


class ReleaseConfigError(ValueError):
    """发行配置里发现不该随包发布的内容（内联密钥 / 危险开关）。"""


# 允许出现在“密钥类字段”上的安全占位值（空、null、环境变量引用）。
_SAFE_SECRET_VALUES = frozenset({"", '""', "''", "null", "~", "None"})
_FIELD_LINE = re.compile(r"(?s)^(\s*)([A-Za-z0-9_.-]+)\s*:\s*(.*?)\s*$")
# 只有“字段名本身就是密钥”才拦：max_tokens / token_budget 这类计数不算。
# 审计复审发现 access_key / app_key 这类常见云厂商字段名不在表里，补上；
# 判定同时看“等于”和“以_结尾”，大小写/连字符/点号统一成下划线后再比。
_SECRET_SUFFIXES = ("api_key", "apikey", "secret", "token", "password", "passwd",
                    "access_key", "app_key", "secret_key", "private_key",
                    "credential", "credentials")
_SECRET_WORD = re.compile(r"(?i)(api_?key|access_?key|app_?key|private_?key|secret|token|passwd|password|credential)")
# 这些是“计数/预算/键盘绑定”，名字里带 token/key 但不是密钥。
_NON_SECRET_FIELD = re.compile(
    r"(?i)(max_?tokens?|tokens?_(budget|limit|used)|token_?count|analysis_?key)")


def _is_secret_field(name: str) -> bool:
    low = name.lower().replace("-", "_").replace(".", "_")
    if _NON_SECRET_FIELD.search(low):   # max_tokens / token_budget / 键盘绑定
        return False
    if low in _SECRET_SUFFIXES or any(low.endswith("_" + s) for s in _SECRET_SUFFIXES):
        return True
    return bool(_SECRET_WORD.search(low))
_DANGEROUS_SECTIONS = frozenset({"ai", "car_control"})


def sanitize_release_config(text: str) -> tuple[str, list[str]]:
    """发行前把工作区 config.yaml 收敛成安全配置。

    - 内联密钥（api_key/token/secret/password 等非空字面值）直接失败：这类
      值必须走 环境变量或当前会话，不能随安装包分发。
    - ai / car_control 的 enabled 危险开关强制改 false（构建仍继续，但会打印
      警告），避免维护者临时改配置后误发“默认开启改车/AI”的包。
    """
    out: list[str] = []
    warnings: list[str] = []
    leaked: list[str] = []
    section = ""
    child_indent = None   # 只处理该顶层段落的直接子项，不误伤 ack/disambiguate 等嵌套开关
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not line[:1].isspace() and not stripped.startswith("#"):
            section = stripped.split(":", 1)[0].strip() if ":" in stripped else ""
            child_indent = None
        elif stripped and not stripped.startswith("#") and section:
            indent = len(line) - len(line.lstrip(" 	"))
            if child_indent is None:
                child_indent = indent
        m = _FIELD_LINE.match(line)
        if m and _is_secret_field(m.group(2)):
            value = re.sub(r"\s+#.*$", "", m.group(3)).strip()
            if value not in _SAFE_SECRET_VALUES and not value.startswith(("$", "${", "{{")):
                leaked.append(m.group(2))
        if section in _DANGEROUS_SECTIONS:
            # PyYAML 把 yes/on/TRUE/1 都当 true，只认 true/True 会漏；
            # 这里统一按布尔字面量匹配（含大小写）。
            sw = re.match(r"^(\s*)enabled:\s*(?i:true|yes|on|1)\s*(?P<comment>#.*)?$", line)
            if sw and child_indent is not None and len(sw.group(1)) == child_indent:
                # 用命名分组，避免「非捕获组 + 可选注释组」导致组号漂移。
                comment = f"  {sw.group('comment').strip()}" if sw.group('comment') else ""
                out.append(f"{sw.group(1)}enabled: false{comment}")
                warnings.append(f"{section}.enabled 已强制关闭（发行配置不允许默认开启）")
                continue
        out.append(line)
    # 审计复审：上面的逐行处理只是保注释的快速路径，不能作为唯一保证。
    # 这里再用 YAML 解析复核一遍：流式写法（ai: {enabled: true}）、多行
    # 密钥值、别名等都只有解析器才能可靠识别；仍未收敛的强制改掉再输出。
    try:
        import yaml
        parsed = yaml.safe_load("\n".join(out)) or {}
    except Exception:      # noqa: BLE001 - 解析不了就按原文本返回，交给下游报错
        parsed = None
    if isinstance(parsed, dict):
        leftover: list[str] = []

        def walk(node, path: str = "") -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    key_text = str(key)
                    full = f"{path}.{key_text}" if path else key_text
                    if _is_secret_field(key_text) and isinstance(value, str) \
                            and value.strip() not in _SAFE_SECRET_VALUES \
                            and not value.startswith(("$", "${", "{{")):
                        leftover.append(full)
                    walk(value, full)
            elif isinstance(node, list):
                for item in node:
                    walk(item, path)

        walk(parsed)
        if leftover:
            raise ReleaseConfigError(
                "发行配置包含内联密钥：" + ", ".join(sorted(set(leftover)))
                + "。请改用 环境变量或当前会话。")
        changed = False
        for sec in _DANGEROUS_SECTIONS:
            block = parsed.get(sec)
            if isinstance(block, dict) and bool(block.get("enabled")) is True:
                block["enabled"] = False
                changed = True
                warnings.append(f"{sec}.enabled 已强制关闭（发行配置不允许默认开启）")
        if changed:
            out = yaml.safe_dump(parsed, allow_unicode=True, sort_keys=False).splitlines()

    if leaked:
        raise ReleaseConfigError(
            "发行配置含未清空的内联密钥字段：" + "、".join(sorted(set(leaked)))
            + "；请改用 环境变量或当前会话，不要随安装包分发")
    return "\n".join(out), warnings


def run(cmd: list[str], **kw) -> None:
    print(">>", " ".join(str(c) for c in cmd))
    subprocess.run(cmd, check=True, **kw)


def make_config() -> str:
    """把工作区 config.yaml 变成发行版：相对路径 + 安全闸门。"""
    text = (VA / "config.yaml").read_text(encoding="utf-8")
    text, warnings = sanitize_release_config(text)
    for warning in warnings:
        print(f"警告：{warning}", file=sys.stderr)
    text = re.sub(r"(?m)^(\s*models_dir:).*$", r'\1 "models"', text, count=1)
    banner = ("# 发行版配置：相对路径指向本目录下的本地 ASR / TTS 模型。\n"
              "# 界面上修改的配置会写入 config.local.yaml 覆盖默认项。\n")
    return banner + text


def readme() -> str:
    ver = (VA / "VERSION").read_text(encoding="utf-8").strip()
    return fr"""iRacing 小小领航员 v{ver}
制作：xushengchen from Moondrop-Dox Racing
=========================================================

一、启动与第一次使用
默认启动尝试开启监听，会在本机试录约 0.3 秒检查设备。使用 --no-listen 可跳过本次启动监听。
1. 在「语音播报」选择耳机，先调低主音量。选本地离线 ZipVoice，点「合成并试听」。
   用同一句话比较 Estara 和 Vesperis。选好声音后点「保存语音合成设置」。
   自定义参考音仅用于 Estara。Vesperis 使用随模型提供的参考音。
2. 在「语音输入」选择麦克风，点「试录转写 2 秒」后说「只换左侧轮胎」。
   确认文字无误，点「用这段文字预检」。试录和预检都不执行进站指令。
3. 常用比赛问答无需配置大模型。在「文字试问」选择示例，查看本地匹配分和处理方式。
   如需将低分问题交给大模型，可在「AI 工程师」配置并启用模型，保存后测试连接。
4. 进入 iRacing 练习会话并上车，停车核对控制台读数。开启监听，按住右 Ctrl 说「我还剩多少升油」，松开听回答。
   在「语音输入」可改用方向盘按钮，也可以选择下次启动时手动开启监听。
用 --sim 可练习模拟遥测，禁止写入游戏，已配置的云服务仍可能产生真实请求。

二、八个页面
比赛控制台    连接状态、最近回答、油量/名次/后车差距/上一圈、进站勾选读回
问答记录      搜索最近的提问、回答与执行结果，导出诊断日志
诊断统计      响应耗时分布、路径占比与未成功记录
语音输入      SenseVoice 本地识别、麦克风、PTT 绑定与误触阈值（自动保存）
语音播报      本地离线 ZipVoice / 云端 TTS 引擎、试听、主音量与耳机输出
AI 工程师     大模型接入、思考模式、游戏内 Overlay 与赛后复盘学习库
进站控制      语音改车开关、执行回读与只读进站服务示意图
文字试问      预检红线与通道状态，并直接发送测试问答或进站指令

在「工具」里点「反馈问题」，输入 4 至 450 字。确认后会通过 Google 发送描述和自动生成的日志摘要（版本、事件类别和次数档位）。提交前请核对预览，不要填写隐私。不会附加日志原文、录音、配置或比赛数据。关闭窗口不会自动发送。
窗口可调整大小。断线时清空遥测；— 表示未读到，0 是真实零值。
轮胎示意图只是读回，不可点击改车。模拟数据不会冒充真实游戏。

三、AI 工程师与语音播报
默认优先在本地处理普通比赛问答。匹配分低于 55 分时，已启用且可用的大模型会收到问题和相关遥测。
未配置大模型时会提示换个说法。要让播报也留在本机，请选本地离线 ZipVoice 或关闭播报。
选择「全部问答优先走 LLM」后，普通语音和文字问答会优先请求模型。进站操作、试录和预检仍在本地。
从 v2.0.1 或更早版本升级时，请将旧版界面填写的问答密钥重新输入一次，点「保存模型设置」。Windows 会为当前用户加密保存。
切换服务商或接口地址并保存后，原问答密钥会被清除。也可点「清除已保存的密钥」并确认。
界面填写的云端语音密钥仅本次运行有效。
云端问答会将提问和相关遥测发给服务商。云端播报会发送待朗读文字。测试和使用可能计费。
模型有超时、字数和数值来源三道事实校验；遥测读不到或状态变化时会拒答。
语音播报默认使用内置本地离线 sherpa-onnx ZipVoice-Distill（纯 CPU、免 API Key）；
也支持切换豆包或 OpenAI 兼容语音服务，或关闭播报仅显示文字与游戏内 Overlay。
游戏内 Overlay 默认关闭，在「AI 工程师」页开启，可调透明度与布局，用 Ctrl+Alt+O 临时显示/隐藏。

四、语音进站控制（可选，默认关闭）
在「进站控制」启用并保存，然后说「帮我取消换胎」「只换左侧轮胎」
「帮我加10升油」「取消快修」「勾上快修」。
按住说话键说出明确的进站口令，松开就可能改车。文字试问中「执行并播报（更改进站设置）」也会执行。
加油仅接受 1 到 120 的整数升。局部换胎会重设四轮选择，请逐一核对。
换胎、加油、快修、挡风清洁与清空进站均走本地确定性词表，绝不经过大模型。
不支持轮胎配方、刹车平衡、TC/ABS 或雨刷操作。
语音可能识别错误，建议先在练习赛核对游戏黑框与软件读回。

五、数据和文件
安装版设置/日志/学习库：%LOCALAPPDATA%\LittleNavigator
便携版设置/日志/学习库：程序目录；config.local.yaml 覆盖默认配置。
点左下角「检查更新」查看最新正式版。手动下载并核对同一发布页的 SHA-256 校验清单。
关闭窗口时选「隐藏到系统托盘」会继续运行。升级前请「直接退出」，备份个人数据，再按原范围和位置安装。
升级和卸载保留用户数据。
models/sense-voice 是本地语音识别模型；models/tts 是本地离线语音合成模型。
使用说明、LICENSE、LICENSE-CHANGE.md、ASSETS-LICENSE.md、COMMERCIAL-LICENSE.md、
TRADEMARK.md、INSTALLER-EULA.md、THIRD_PARTY_NOTICES.md 随包提供。
自有源码采用 MITNC-1.0 许可（见 LICENSE）。第三方素材与品牌权利另见 THIRD_PARTY_NOTICES.md 与 ASSETS-LICENSE.md。
不要向公开反馈上传 API Key 或完整个人日志。

六、数据范围
前后车秒差是估计值；冷胎压是设定值，胎温/磨损是进站历史值。
事故点不能判断具体车损；没有可靠圈差就不能用秒差代替。
连接失败检查游戏是否运行；麦克风失败检查 Windows 权限与设备。
修改失败请查看明确错误与游戏读回。反馈时只说明操作和预期结果，不要贴原始日志。

完整使用指南：https://github.com/xxushengcchen/LittleNavigator/blob/main/docs/guide/user-guide.md
项目主页与反馈：https://github.com/xxushengcchen/LittleNavigator
"""


def copy_tree(src: pathlib.Path, dst: pathlib.Path) -> int:
    if not src.exists():
        raise FileNotFoundError(f"缺少发行素材：{src}")
    shutil.copytree(src, dst, dirs_exist_ok=True)
    return sum(1 for _ in dst.rglob("*") if _.is_file())


def check_release_tts_assets(model_root: pathlib.Path, config: str) -> None:
    import yaml

    tts = (yaml.safe_load(config).get("ai") or {}).get("tts") or {}
    if tts.get("adapter") != "local":
        return
    if tts.get("model_dir") or tts.get("prompt_wav") or tts.get("prompt_text"):
        raise ReleaseConfigError("发行版必须使用随包 models/tts 和默认参考音色")
    sys.path.insert(0, str(VA))
    from src.config import LOCAL_TTS_VOICES
    from src.tts_engine import TtsEngine

    for voice in LOCAL_TTS_VOICES:
        engine = TtsEngine("local", {"model_dir": str(model_root), "local_voice": voice})
        assets = engine._local_assets()
        for name in ("phontab", "phondata", "phonindex", "intonations"):
            path = assets["data_dir"] / name
            if not path.is_file() or not path.stat().st_size:
                raise ReleaseConfigError(f"TTS eSpeak 数据缺失：{path}")
        for key in ("encoder", "decoder", "vocoder", "tokens", "lexicon", "prompt_wav"):
            if not assets[key].stat().st_size:
                raise ReleaseConfigError(f"{voice} 模型资产为空：{assets[key]}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-assets", action="store_true", help="不铺模型/语音包（小程序本体）")
    ap.add_argument("--zip", action="store_true", help="最后压成 zip")
    ap.add_argument("--clean", action="store_true", help="先删旧产物")
    ap.add_argument("--check-config-only", action="store_true",
                    help="只校验发行配置安全闸门（内联密钥/危险开关），不构建")
    ap.add_argument("--dist-root", type=pathlib.Path, default=DIST, help="独立发行目录，必须位于本项目 build 目录内")
    args = ap.parse_args()

    if args.check_config_only:
        make_config()
        print("配置检查通过：无内联密钥，ai/car_control 危险开关已强制关闭。")
        return 0

    release_config = make_config()
    check_release_cue(VA / CUE_RELATIVE_PATH)
    tts_src = PROJ / "models" / "tts"
    if not args.no_assets:
        check_release_tts_assets(tts_src, release_config)
    dist = args.dist_root.resolve()
    if not dist.is_relative_to((PROJ / 'build').resolve()) or dist == (PROJ / 'build').resolve():
        raise ValueError('发行目录必须位于本项目 build 的子目录内')
    out_dir = dist / APP_NAME
    if args.clean and out_dir.exists():
        if out_dir.resolve().parent != dist:
            raise ValueError("构建清理路径超出项目发行目录")
        print("清掉旧产物：", out_dir)
        shutil.rmtree(out_dir)
    if not args.no_assets:
        required = [PROJ / "models" / "sense-voice" / "model.int8.onnx",
                    PROJ / "models" / "sense-voice" / "tokens.txt"]
        for asset in required:
            if not asset.is_file():
                raise FileNotFoundError(f"缺少发行素材：{asset}")
    import irsdk  # 确保真实 SDK 依赖存在，不能带着模拟回退发布。

    py = sys.executable
    run([py, "-m", "PyInstaller", "--noconfirm",
         "--distpath", str(dist),
         "--workpath", str(PROJ / "build" / "pyinstaller"),
         str(PKG / "xiaoxiao.spec")], cwd=str(VA))

    check_release_cue(out_dir / "_internal" / CUE_RELATIVE_PATH)

    # ---- 铺配置与本地模型 ----
    (out_dir / "config.yaml").write_text(release_config, encoding="utf-8")
    (out_dir / "使用说明.txt").write_text(readme(), encoding="utf-8")
    shutil.copy2(VA / "VERSION", out_dir / "VERSION")
    for notice in ("LICENSE", "LICENSE-CHANGE.md", "ASSETS-LICENSE.md",
                   "COMMERCIAL-LICENSE.md", "TRADEMARK.md",
                   "INSTALLER-EULA.md", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(PROJ / notice, out_dir / notice)
    # 审计 Q22：ASSETS-LICENSE 指向的素材追溯清单也要随包提供，
    # 否则安装后那个相对链接是断的（用户看不到来源与指纹）。
    provenance = PROJ / "docs" / "assets-provenance.md"
    if not provenance.is_file():
        raise SystemExit(f"缺少必需素材：{provenance}（ASSETS-LICENSE 引用它）")
    (out_dir / "docs").mkdir(parents=True, exist_ok=True)
    shutil.copy2(provenance, out_dir / "docs" / "assets-provenance.md")
    if not args.no_assets:
        print("铺本地 ASR 与离线 TTS 模型…")
        n1 = copy_tree(PROJ / "models" / "sense-voice", out_dir / "models" / "sense-voice")
        tts_out = out_dir / "models" / "tts"
        n_tts = copy_tree(tts_src, tts_out) if tts_src.is_dir() else 0
        check_release_tts_assets(tts_out, release_config)
        print(f"本地 ASR 模型 {n1} 个文件 / 本地 TTS {n_tts} 个文件")

    total = sum(f.stat().st_size for f in out_dir.rglob("*") if f.is_file())
    print(f"\n发行目录：{out_dir}")
    print(f"合计 {total / 1024 / 1024:.0f} MB")

    if args.zip:
        zpath = dist / f"{APP_NAME}_v{(VA / 'VERSION').read_text(encoding='utf-8').strip()}.zip"
        print("压缩中…（几百 MB，要几分钟）")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for f in sorted(out_dir.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(out_dir.parent))
        print(f"zip：{zpath}（{zpath.stat().st_size / 1024 / 1024:.0f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
