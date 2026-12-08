"""键盘问答控制台：用打字代替麦克风验证「文本 → 预检 → AI 工程师 / 进站控制 → TTS 播报」。

    python -m src.console              # 按 config.yaml 的 provider
    python -m src.console --sim        # 强制用模拟遥测
    python -m src.console --no-play    # 不发声，只打印
    python -m src.console --once "油还够吗"
"""
from __future__ import annotations

import argparse
import sys

from . import config as cfg_mod
from .engine import Assistant
from .query_class import QueryKind


def _close_quietly(asst) -> None:
    if asst is None:
        return
    try:
        asst.close()
    except Exception as exc:          # noqa: BLE001
        print(f"⚠ 关闭资源时出错（不影响退出）：{exc}", file=sys.stderr)


def _fmt_snapshot(s) -> str:
    def v(x, unit="", nd=1):
        return "—" if x is None else f"{x:.{nd}f}{unit}"

    return (
        f"  连接={s.connected} 来源={s.source}\n"
        f"  天气 气温={v(s.air_temp,'°C')} 路温={v(s.track_temp,'°C')} "
        f"积水档={s.track_wetness} 天况={s.skies} 降水={v(s.precip,'')} 宣告湿地={s.declared_wet}\n"
        f"  燃油 {v(s.fuel_level,'L',2)}  每圈={v(s.fuel_per_lap,'L',2)}  可跑={v(s.laps_of_fuel,'圈')}\n"
        f"  圈数 当前第{s.lap}圈 剩{s.laps_remain}圈 上圈={v(s.lap_last,'s',3)} 最佳={v(s.lap_best,'s',3)}\n"
        f"  名次 P{s.position}/{s.field_size}  事故点={s.incident_count}  旗语={s.flags}\n"
        f"  差距 前车={v(s.gap_ahead_s,'s')} 后车={v(s.gap_behind_s,'s')}"
    )


def _run_one(asst: Assistant, text: str) -> dict | None:
    rec = asst.ask(text, source="keyboard")
    if isinstance(rec, dict) and rec.get("ai_eligible"):
        kind = QueryKind(rec.get("kind") or QueryKind.UNKNOWN.value)
        rec = asst.ask_ai(text, kind, source="keyboard", extra=rec)
    return rec


def main(argv: list[str] | None = None) -> int:
    cfg_mod.fix_console_encoding()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true", help="强制用模拟遥测")
    ap.add_argument("--no-play", action="store_true", help="不发声")
    ap.add_argument("--config", default=None, help="配置文件路径")
    ap.add_argument("--once", default=None, help="只问一句就退出")
    args = ap.parse_args(argv)

    cfg = cfg_mod.load(args.config)
    print("=" * 74)
    print("  iRacing 小小领航员 · 键盘控制台")
    print("=" * 74)
    asst = Assistant(cfg, no_play=args.no_play, force_sim=args.sim)
    try:
        for line in asst.info_lines():
            print(line)
        if asst.tel_warn:
            print(f"⚠ {asst.tel_warn}")
        print(f"遥测 provider = {cfg['telemetry']['provider']}"
              f"{'（强制 sim）' if args.sim else ''}  →  {type(asst.tel).__name__}")
        print(f"播放后端 = {asst.player.backend}")
        print("输入问题后回车；:snap 看快照，:q 退出")
        print()

        if args.once:
            print(f"> {args.once}")
            _run_one(asst, args.once)
            return 0

        while True:
            try:
                line = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                continue
            if line in (":q", ":quit", "exit", "quit"):
                break
            if line == ":snap":
                print(_fmt_snapshot(asst.snapshot()))
                continue
            _run_one(asst, line)

        print(f"结束。本次问答 {len(asst.history)} 条，日志写在 {asst.qa_log}")
        return 0
    finally:
        _close_quietly(asst)


if __name__ == "__main__":
    sys.exit(main())
