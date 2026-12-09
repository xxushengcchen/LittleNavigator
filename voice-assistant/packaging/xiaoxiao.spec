# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：iRacing 小小领航员。

程序本体（exe + Python 运行时 + 界面 + 各依赖）打进 dist；
语音包、ASR 模型、配置这些大件由 packaging/build_dist.py 在打包后铺进去，
这样用户能直接看见、替换它们。
"""

import pathlib

from PyInstaller.utils.hooks import collect_all, get_package_paths

VA = pathlib.Path(SPECPATH).resolve().parent          # voice-assistant/

datas = [
    (str(VA / "app" / "static"), "app/static"),       # 界面（HTML/JS）
    (str(VA / "VERSION"), "."),
]

def _collect_license_datas(package_names):
    """把第三方分发自带的 LICENSE/COPYING 收进发行目录 licenses/<pkg>/。

    只在代码文件里 import 包不会自动收集分发元数据；MIT 等许可要求随二进制
    分发时附带版权与许可全文，所以显式按分发文件清单收集。
    """
    import importlib.metadata as md
    entries = []
    for name in package_names:
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        for f in dist.files or []:
            path = str(f)
            if ".dist-info/" in path and (
                    "LICENSE" in path.upper() or "COPYING" in path.upper()):
                entries.append((str(dist.locate_file(f)), f"licenses/{name}"))
    return entries


# pyirsdk（MIT）等依赖自带的许可证必须随安装包落地，不能只留在 site-packages。
datas += _collect_license_datas(("pyirsdk",))

hiddenimports = [
    # 都是运行时才 import 的，PyInstaller 静态分析看不到
    "app.server", "src.config", "src.engine", "src.phrase_match",
    "src.listener", "src.telemetry", "src.numbers", "src.player",
    "src.query_class", "src.ai_pipeline", "src.llm_engine", "src.tts_engine",
    "src.race_context", "src.answer_checks", "src.ai_learn", "src.ai_constants",
    "src.http_transport", "src.car_control", "src.command_match",
    "src.segments", "src.segment_rules",
    "tools.asr_models", "tools.audio_io",
    "irsdk", "yaml",
    "src.wheel", "sdl2", "sdl2dll",
    "sounddevice", "sherpa_onnx", "opencc",
    # 原生窗口（WebView2）
    "app.desktop", "webview", "webview.platforms.edgechromium", "clr", "pythonnet",
]

binaries = []
for pkg in ("sherpa_onnx", "sounddevice", "opencc",
            "webview", "pythonnet", "clr_loader", "sdl2", "sdl2dll"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# pywebview 的冻结路径回退查找 _MEIPASS 根目录，不只查 webview/lib。
# CLR 程序集及三个平台 native 目录均须按 interop_dll_path 的布局提供。
webview_lib = pathlib.Path(get_package_paths('webview')[1]) / 'lib'
for dll in webview_lib.glob('*.dll'):
    datas.append((str(dll), '.'))
for platform in ('win-x64', 'win-x86', 'win-arm64'):
    native_root = webview_lib / 'runtimes' / platform
    if not (native_root / 'native' / 'WebView2Loader.dll').is_file():
        raise FileNotFoundError(native_root)
    datas.append((str(native_root), platform))

a = Analysis(
    [str(VA / "launcher.py")],
    pathex=[str(VA)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PIL", "pytest", "setuptools", "pip"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="小小领航员",
    debug=False,
    strip=False,
    upx=False,
    manifest=str(pathlib.Path(SPECPATH) / "windows.manifest"),
    console=False,                # 原生窗口应用：不要命令行黑框（日志写 logs/app.log）
    icon=str(pathlib.Path(SPECPATH).resolve() / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="小小领航员",
)
