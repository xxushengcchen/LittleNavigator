"""打包入口：双击 exe 走这里。

双击 = 原生窗口版（app.desktop），连真游戏；要模拟遥测：小小领航员.exe --sim
"""
from __future__ import annotations

import multiprocessing
import pathlib
import sys
import traceback

APP_NAME = "iRacing 小小领航员"


def _base_dir() -> pathlib.Path:
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent
    return pathlib.Path(__file__).resolve().parent


def _prepare_streams() -> None:
    """窗口模式下 stdout/stderr 是 None：重定向到日志文件，别让 print 崩。

    同时把控制台切到 UTF-8（源码运行时中文 Windows 控制台是 GBK，
    打印 ✓ ✗ ⚠ 会抛 UnicodeEncodeError）。
    """
    if sys.stdout is not None and sys.stderr is not None:
        try:
            from src.config import fix_console_encoding

            fix_console_encoding()
        except Exception:  # noqa: BLE001
            pass
        return
    from src.config import data_dir
    log_dir = data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    f = open(log_dir / "app.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f


def _fatal(exc: BaseException) -> None:
    try:
        traceback.print_exc()
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            0,
            f"{APP_NAME} 启动失败：\n\n{type(exc).__name__}: {exc}\n\n"
            f"详细日志请查看用户数据目录的 logs/app.log。",
            APP_NAME, 0x10)
    except Exception:  # noqa: BLE001
        pass


def _tts_smoke_test() -> int:
    from src import config
    from src.player import Player
    from src.tts_engine import TtsEngine

    try:
        cfg = config.load()
        settings = dict(cfg["ai"]["tts"], _root=cfg["_root"],
                        _models_dir=str(config.resolve(cfg, cfg["asr"]["models_dir"])))
        player = Player(enabled=False)
        if player.radio_cue is None:
            raise RuntimeError("未找到冻结包提示音")
        cue, cue_rate = player.radio_cue
        if cue_rate != 24000 or cue.shape != (12000,) or not cue.any():
            raise RuntimeError("提示音必须为有效的 24 kHz 500 ms 单声道音频")
        for voice in config.LOCAL_TTS_VOICES:
            tts = TtsEngine("local", {**settings, "local_voice": voice})
            chunks = list(tts.synth_stream("注意，三号弯黄旗，前方慢车。"))
            if len(chunks) < 2 or any(rate != 24000 or not samples.size for samples, rate in chunks):
                raise RuntimeError(f"{voice} 未产生有效的 24 kHz 流式分块")
            print(f"TTS_SMOKE_OK voice={voice} chunks={len(chunks)} cue_rate={cue_rate} cue_frames={len(cue)}")
    except Exception:
        traceback.print_exc()
        return 1
    return 0


def main() -> int:
    multiprocessing.freeze_support()      # 打包后防重复拉起
    try:
        _prepare_streams()
        if sys.argv[1:] == ["--tts-smoke-test"]:
            return _tts_smoke_test()
        from app.desktop import main as desktop_main

        return desktop_main()
    except Exception as exc:  # noqa: BLE001
        _fatal(exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
