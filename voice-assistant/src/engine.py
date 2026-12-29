"""问答与进站控制流水线：问题文本 → 红线/进站预检 → AI 工程师（遥测+校验）→ TTS 播报。

原预录语音包（VoicePack / spmsg.txt / 片段拼装）与短语库路由已移除：
  · 进站改车指令仍 100% 走确定性本地词表（command_match + CarController），绝不经大模型；
  · 安全/能力红线与全量分段规则留在本地拦截；
  · 本地问答目录和燃油、圈速、邻车规则直接查询当前遥测，其余问答交由 AI 比赛工程师，再通过
    本地离线 ZipVoice-Distill（或云端 TTS）合成语音播报。
"""
from __future__ import annotations

import collections
from contextlib import contextmanager
import functools
import json
import math
import pathlib
import re
import sys
import threading
import time
import uuid
from typing import Any, Callable, NamedTuple

from . import car_control, command_match, fuel_qa, qa_confidence, qa_library, race_intent, race_qa
from . import config as cfg_mod
from . import telemetry
from .ai_pipeline import AiPipeline, AiResult, should_engage
from .http_transport import url_contains_credentials
from .local_answer import Answer
from .player import Player
from .proactive_radio import ProactiveRadio
from .query_class import QueryKind, asks_lap_gap, classify
from .segment_rules import is_full_split
from .tts_engine import TtsEngine, TtsError

# 进站控制确定性播报话术（经 TTS 合成或直接显示在界面与 Overlay）
CC_CONFIRM_TEXT: dict[str, str] = {
    "tyre": "已设置换胎。",
    "clear_tires": "已取消换胎。",
    "fuel": "已设置加油。",
    "clear_fuel": "已取消加油。",
    "tearoff": "已勾选清洁挡风。",
    "clear_ws": "已取消清洁挡风。",
    "fast_repair": "已勾选快修。",
    "clear_fr": "已取消快修。",
    "clear": "已清空进站设置。",
}
CC_FAIL_TEXT = "进站修改失败，请看游戏黑框。"
NO_CAR_CONTROL_TEXT = "进站控制未启用。"
UNSUPPORTED_OP_TEXT = "这件事软件做不到，请在游戏里调整。"
SAFETY_REFUSE_TEXT = "这类问题不回答，请专心比赛。"
LAP_GAP_REFUSE_TEXT = "没有可靠圈差，不拿秒差充数。"
EMPTY_HEARD_TEXT = "没听到内容，请按住说话键重说一次。"
FULL_SPLIT_TEXT = "专心开车，杂事交给我就好。"
LOW_CONFIDENCE_TEXT = "暂时答不了，请换个说法。"


class _LocalQuery(NamedTuple):
    layer: str
    intent: str
    label: str
    resolve: Callable[[str, telemetry.Snapshot], Answer]


def _catalog_query(key: str, variant: int = 0) -> _LocalQuery:
    if key.startswith("fuel_"):
        intent = key[5:]
        return _LocalQuery("local_fuel", intent, fuel_qa.LABELS[intent], fuel_qa.answer)
    if key in race_intent.LABELS:
        layer = "local_lap" if key in race_intent.LAP_LABELS else "local_neighbor"
        return _LocalQuery(layer, key, race_intent.LABELS[key], race_qa.answer)
    if key in qa_library.PAIRS:
        label = qa_library.PAIRS[key][0]
    elif key in qa_library.LIMITS:
        label = qa_library.LIMITS[key][0]
    else:
        label = qa_library.LABELS[key]
    return _LocalQuery("local_info", key, label, functools.partial(qa_library.answer, variant=variant))


def _proposal(text: str, previous: str = "") -> qa_confidence.Proposal:
    proposal = qa_confidence.propose(text, previous)
    if proposal.accepted and proposal.method != "catalog":
        # 组合句不能在模型失败时只答一项，或把不同指标误当成同一组读数。
        parts = [p.strip() for p in re.split(r"[，,。？！!?；;\n]|然后|顺便|另外", text) if p.strip()]
        if len(parts) >= 2:
            keys = {item.key for part in parts if re.search("几|多少|哪|多远|多久|如何|怎么", part)
                    and (item := qa_confidence.propose(part)).accepted}
            pair = qa_library.PAIRS.get(proposal.key)
            if proposal.key == "both_fuel" and re.search("续航|还能跑|能跑几圈", text):
                return proposal
            if len(keys) > 1 and (not pair or keys != set(pair[1:3])):
                return qa_confidence.Proposal(method="ambiguous")
    return proposal


def _local_query(text: str, previous: str = "") -> _LocalQuery | None:
    proposal = _proposal(text, previous)
    return _catalog_query(proposal.key, proposal.variant) if proposal.accepted else None


def _format_cc_confirm(action: dict) -> str:
    kind = str(action.get("kind") or "")
    if kind == "fuel" and action.get("litres") is not None:
        litres = action["litres"]
        n = int(round(litres)) if abs(litres - round(litres)) < 1e-6 else litres
        return f"已设置加油{n}升。"
    return CC_CONFIRM_TEXT.get(kind, "已执行进站指令。")


def exclusive(fn):
    @functools.wraps(fn)
    def wrapped(self, *args, **kwargs):
        with self.user_radio(), self._operation_lock:
            previous = self.busy
            self.busy = True
            try:
                return fn(self, *args, **kwargs)
            finally:
                self.busy = previous
    return wrapped


class Assistant:
    _previous_local: qa_library.Previous | None = None
    _question_turn = 0
    _ai_epoch = 0
    _pit_epoch = 0
    _simulated = False

    def __init__(self, cfg: dict, *, no_play: bool = False,
                 force_sim: bool = False, sim_advance: bool = False,
                 out=sys.stdout):
        self.cfg = cfg
        cfg_mod.fix_console_encoding()
        self.out = out
        self.busy = False                      # 播报中 / 处理中，语音入口据此忽略 PTT
        self.live: dict[str, str] = {"heard": "", "state": "idle",
                                     "answer": "", "error": ""}
        self._operation_lock = threading.RLock()
        self._ai_epoch = 0
        self._ai_request_lock = threading.Lock()

        self.tel, self.tel_warn = telemetry.build(
            cfg, force_sim=force_sim, sim_advance=sim_advance)
        self._simulated = force_sim or isinstance(self.tel, telemetry.SimTelemetry)
        self.derive = telemetry.DerivedTracker(
            cfg["telemetry"]["ring_buffer"]["keep_laps"])

        from .listener import resolve_device
        pb = cfg.get("playback", {})
        self.player = Player(
            enabled=pb.get("enabled", True) and not no_play,
            device=resolve_device(pb.get("device")),
            volume=pb.get("volume", 1.0),
            out=out,
        )

        self.log_dir = cfg_mod.resolve(cfg, cfg["logging"]["dir"])
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.qa_log = cfg_mod.resolve(cfg, cfg["logging"]["qa_log"])
        miss_path = (cfg.get("logging") or {}).get("miss_log") or "./logs/intent_miss.jsonl"
        self.miss_log = cfg_mod.resolve(cfg, miss_path)
        self.history = collections.deque(maxlen=500)

        self.sampler = telemetry.TelemetrySampler(
            self.tel, self.derive,
            cfg["telemetry"]["poll_hz"],
            cfg["telemetry"].get("thread_priority"),
        )

        # TTS 独立构造并共享给 AI 流水线：即使未启用大模型，进站确认与试听也能发声。
        self.tts: TtsEngine | None = self._build_tts(cfg)
        self.ai: AiPipeline | None = self._build_ai(cfg)

        try:
            self.car = car_control.CarController(cfg, out=self.out, simulated=self._simulated)
        except Exception as exc:      # noqa: BLE001
            print(f"  ⚠ 改车控制器初始化失败：{exc}", file=self.out)
            self.car = None

        self.radio = ProactiveRadio(self)

    def begin_user_radio(self):
        radio = getattr(self, "radio", None)
        return radio.enter_foreground() if radio is not None else None

    @contextmanager
    def user_radio(self):
        release = self.begin_user_radio()
        try:
            yield
        finally:
            if release is not None:
                release()

    def ptt_output_busy(self) -> bool:
        return self.busy or getattr(self.player, "foreground_streaming", False) is True

    # ------------------------------------------------------------------ TTS / AI
    def _build_tts(self, cfg: dict) -> TtsEngine | None:
        ai_cfg = (cfg or {}).get("ai") or {}
        tts_cfg = dict(ai_cfg.get("tts") or {})
        adapter = tts_cfg.get("adapter") or "off"
        if adapter == "off":
            return None
        if adapter == "local":
            if (cfg or {}).get("_root"):
                tts_cfg["_root"] = cfg["_root"]
            asr_models_dir = ((cfg or {}).get("asr") or {}).get("models_dir")
            if asr_models_dir:
                tts_cfg["_models_dir"] = str(cfg_mod.resolve(cfg, asr_models_dir))
        try:
            return TtsEngine(adapter, tts_cfg)
        except Exception as exc:  # noqa: BLE001
            print(f"  ⚠ 语音合成初始化失败：{exc}", file=self.out)
            return None

    def _build_ai(self, cfg: dict) -> AiPipeline | None:
        """AI 未启用就返回 None，避免构造无用对象与误触发网络。"""
        ai_cfg = (cfg or {}).get("ai") or {}
        if not ai_cfg.get("enabled"):
            return None
        store = None
        learn_dir = cfg.get("_ai_learn_dir")
        if learn_dir:
            try:
                from .ai_learn import LearnStore
                store = LearnStore(learn_dir)
            except Exception:      # noqa: BLE001
                store = None
        try:
            return AiPipeline(
                cfg, store=store, out=self.out, player=self.player,
                snapshot_provider=lambda: self.snapshot(),
                on_live=self._on_ai_answer,
                # _ask_ai 在确认仍是同一轮提问后更新取消状态。
                tts=self.tts,
            )
        except Exception as exc:   # noqa: BLE001
            print(f"  ⚠ AI 初始化失败：{exc}", file=self.out)
            return None

    def tts_status(self) -> dict:
        tts_cfg = ((self.cfg or {}).get("ai") or {}).get("tts") or {}
        adapter = tts_cfg.get("adapter") or "off"
        if adapter == "off":
            return {"adapter": "off", "ready": False, "model_dir": "", "error": None}
        if self.tts is None:
            return {"adapter": adapter, "ready": False, "model_dir": "",
                    "error": "语音合成配置不完整（缺少密钥、音色或服务地址）"}
        if adapter == "local":
            info = self.tts.local_status()
            return {"adapter": "local", **info}
        try:
            self.tts.require_cloud_config()
        except TtsError as exc:
            return {"adapter": adapter, "ready": False, "model_dir": "", "error": str(exc)}
        return {"adapter": adapter, "ready": True, "model_dir": "", "error": None}

    def tts_preview(self, voice: str) -> TtsEngine | None:
        if voice not in cfg_mod.LOCAL_TTS_VOICES:
            raise ValueError("local_voice 必须是 naidou 或 naiwa")
        ai = self.cfg["ai"]
        tts = {**ai["tts"], "adapter": "local", "local_voice": voice}
        return self._build_tts({**self.cfg, "ai": {**ai, "tts": tts}})

    def _refusal_tts(self):
        """拒答永远不调用云端合成。尊重用户的播报开关和本地音色。"""
        tts_cfg = ((self.cfg.get("ai") or {}).get("tts") or {})
        if not getattr(self.player, "enabled", False) or tts_cfg.get("adapter", "off") == "off":
            return None
        if self.tts is not None and self.tts.adapter == "local":
            return self.tts
        voice = tts_cfg.get("local_voice")
        return self.tts_preview(voice if voice in cfg_mod.LOCAL_TTS_VOICES else "naidou")

    def _ai_blocker(self):
        ai = self.ai
        if ai is None:
            return "请先在「AI 工程师」页面配置并启用大模型。"
        if not ai.available:
            return ("模型连续超时，已暂时熔断。30 秒后可重试，或测试连接恢复。"
                    if ai.breaker.should_skip()
                    else "请在「AI 工程师」页面填写完整的接口地址、模型名和 API Key。")
        return None

    def _llm_first(self) -> bool:
        ai = getattr(self, "cfg", {}).get("ai") or {}
        return bool(ai.get("enabled") and ai.get("llm_first"))

    def _local_refusal(self, rec, reason, text=LOW_CONFIDENCE_TEXT, *, layer="ai_unconfigured"):
        rec.update(ok=False, layer=layer, reason=reason, text=text, ai_eligible=False)
        self._live(state="answer", answer=text, error="")
        print(f"  ↩ {text}（{reason}）", file=self.out)
        rec["refusal_spoken"] = self._play_tts(self._refusal_tts(), text)
        self._log(self.miss_log, rec)
        return rec

    # ------------------------------------------------------------------ live
    def _live(self, **fields: str) -> None:
        live = getattr(self, "live", None)
        if isinstance(live, dict):
            live.update(fields)

    def set_heard(self, text: str) -> None:
        self._live(heard=(text or "").strip())

    def _on_ai_cancel(self) -> None:
        self._live(state="idle", answer="", error="AI 已关闭或切换，这条回答已取消")

    def _on_ai_answer(self, text: str) -> None:
        self._live(state="answer", answer=text or "", error="")

    @property
    def ai_enabled(self) -> bool:
        return self.ai is not None

    def reload_switchables(self, cfg: dict) -> dict:
        """按新配置重建 TTS / AI / 改车控制器，让开关保存后立即生效。"""
        before = {"ai": getattr(self, "ai", None) is not None,
                  "tts": getattr(self, "tts", None) is not None,
                  "car": bool(getattr(self, "car", None) and self.car.enabled)}
        old_ai = (self.cfg or {}).get("ai") or {}
        new_ai = (cfg or {}).get("ai") or {}
        ai_changed = old_ai != new_ai
        car_changed = self.cfg.get("car_control") != cfg.get("car_control")
        self.cfg = cfg
        if ai_changed:
            self.cancel_ai()
            if isinstance(self.ai, AiPipeline):
                self.ai.retired.set()
            release = self.begin_user_radio()
            if release is not None:
                release()

            if old_ai.get("tts") != new_ai.get("tts") or not hasattr(self, "tts"):
                self.tts = self._build_tts(cfg)
            previous = self.ai
            replacement = self._build_ai(cfg)
            if previous is not None and replacement is not None:
                if previous.rate_limit_per_min == replacement.rate_limit_per_min:
                    replacement.rate_gate = previous.rate_gate
                if all(old_ai.get(k) == new_ai.get(k)
                       for k in ("provider", "base_url", "model", "api_key")):
                    replacement.breaker = previous.breaker
            self.ai = replacement

        if car_changed or self.car is None:
            if self.car is not None:
                self.car.close()
            try:
                self.car = car_control.CarController(cfg, out=self.out, simulated=self._simulated)
            except Exception as exc:      # noqa: BLE001
                print(f"  ⚠ 改车控制器重建失败：{exc}", file=self.out)
                self.car = None
            self._pit_epoch += 1

        after = {"ai": self.ai is not None,
                 "tts": getattr(self, "tts", None) is not None,
                 "car": bool(self.car and self.car.enabled)}
        return {"before": before, "after": after}

    def learn_store(self):
        return getattr(self.ai, "store", None) if self.ai is not None else None

    def learn_candidate(self, entry_id: str) -> dict | None:
        for rec in reversed(list(self.history)):
            if rec.get("review_id") != entry_id:
                continue
            template = rec.get("ai_template")
            dynamic = bool(rec.get("ai_dynamic"))
            evidence = rec.get("ai_evidence")
            source_id = (evidence.get("learn_entry_id")
                         if isinstance(evidence, dict) else None)
            return {
                "question": rec.get("q"),
                "answer": rec.get("ai_text"),
                "template": template if isinstance(template, dict) else None,
                "dynamic": dynamic,
                "clip_path": rec.get("ai_clip"),
                "review_id": entry_id,
                "context": (evidence.get("context")
                            if isinstance(evidence, dict) and evidence.get("can_extract_template")
                            else None),
                "source_id": source_id if isinstance(source_id, str) else None,
            }
        return None

    def extract_review_template(self, record: dict) -> tuple[dict | None, str]:
        client = getattr(self.ai, "client", None)
        ctx = record.get("context")
        if client is None or not isinstance(ctx, dict):
            return None, "无法生成学习模板，请确认大模型已启用且这条复盘保留了遥测。"

        def cancelled():
            snap = self.snapshot()
            return (client is not getattr(self.ai, "client", None)
                    or (snap.connected and snap.session_type in {"practice", "qualify", "race"}
                        and snap.session_state not in (0, 5, 6))
                    or (getattr(self, "radio", None) is not None and self.radio.foreground_busy()))

        if cancelled():
            return None, "请在赛节结束且无线电空闲时采纳动态回答。"
        template = client.extract_template(record["question"], record["answer"], ctx,
                                           cancelled=cancelled)
        return template, "" if template is not None else "模板生成失败或超时，这条回答未入库。"

    def ai_status(self) -> dict:
        tts_st = self.tts_status()
        ai = self.ai
        if ai is None:
            return {
                "enabled": False,
                "available": False,
                "configured": False,
                "breaker": "closed",
                "tts": tts_st["adapter"],
                "tts_ready": tts_st["ready"],
            }
        return {
            "enabled": True,
            **ai.status(),
            "llm_first": self._llm_first(),
            "tts": tts_st["adapter"],
            "tts_ready": tts_st["ready"],
        }

    # ------------------------------------------------------------------ 问答主入口
    @exclusive
    def ask(self, text: str, *, source: str = "keyboard",
            extra: dict[str, Any] | None = None) -> dict:
        """本地预检、进站控制和只读遥测问答。

        正常赛场问答不在这里阻塞等大模型——标记 `ai_eligible=True` 并尽快
        释放 `_operation_lock`，由上层（Service / voice_app）锁外调 `ask_ai()`，
        这样等待模型期间 PTT 麦克风始终响应。
        """
        p = lambda s: print(s, file=self.out)  # noqa: E731
        extra = dict(extra or {})
        capture = extra.pop("_capture", {})  # 不把临时场次校验信息写入日志。
        clean = (text or "").strip()
        self._question_turn += 1
        previous, self._previous_local = self._previous_local, None
        self.set_heard(clean)
        self._live(state="thinking", answer="", error="")
        rec: dict = {"q": clean, "source": source, **extra}
        if not clean:
            p("  ✗ 识别文本为空")
            rec.update({"ok": False, "layer": "refuse", "kind": QueryKind.UNKNOWN.value,
                        "text": EMPTY_HEARD_TEXT, "reason": EMPTY_HEARD_TEXT})
            self._speak_text(EMPTY_HEARD_TEXT)
            self._log(self.miss_log, rec)
            return rec

        kind = classify(clean, None)
        rec["kind"] = kind.value

        # 1) 全量分段硬边界：底层写死，任何档位/AI 都不能绕过
        if is_full_split(clean):
            rec.update({
                "ok": True,
                "layer": "segment_full_split",
                "text": FULL_SPLIT_TEXT,
                "reason": "分段全量不播报：专心开车",
            })
            self._speak_text(FULL_SPLIT_TEXT)
            self._log(self.qa_log, rec)
            return rec

        # 2) 确定性进站控制：绝不经过大模型
        if kind in (QueryKind.OPERATION, QueryKind.UNKNOWN):
            handled = self._try_car_command(clean, rec, capture)
            if handled is not None:
                return handled

        # 3) 圈差红线：没有可靠圈差，不交给模型用秒差估算
        if asks_lap_gap(clean):
            p(f"  ✗ 红线拦截：{LAP_GAP_REFUSE_TEXT}")
            rec.update({"ok": False, "layer": "safety", "text": LAP_GAP_REFUSE_TEXT,
                        "reason": LAP_GAP_REFUSE_TEXT})
            self._speak_text(LAP_GAP_REFUSE_TEXT)
            self._log(self.miss_log, rec)
            return rec

        # 4) 安全 / 能力边界拦截
        if kind is QueryKind.SAFETY:
            p(f"  ✗ 安全红线：{SAFETY_REFUSE_TEXT}")
            rec.update({"ok": False, "layer": "safety", "text": SAFETY_REFUSE_TEXT,
                        "reason": SAFETY_REFUSE_TEXT})
            self._speak_text(SAFETY_REFUSE_TEXT)
            self._log(self.miss_log, rec)
            return rec

        if kind is QueryKind.OPERATION:
            p(f"  ✗ 能力边界：{UNSUPPORTED_OP_TEXT}")
            rec.update({"ok": False, "layer": "safety", "text": UNSUPPORTED_OP_TEXT,
                        "reason": UNSUPPORTED_OP_TEXT})
            self._speak_text(UNSUPPORTED_OP_TEXT)
            self._log(self.miss_log, rec)
            return rec

        # 5) 模型优先也不能让模型猜缺失、过期或越界的数据。
        # 追问只继承同一输入通道、同一场次的查询类型。所有读数重新取同一帧。
        pending = previous if previous and qa_library.follow_up(clean, previous.key) else None
        current = self.snapshot() if pending else None
        context = pending.key if pending and pending.valid(current, source) else ""
        proposal = _proposal(clean, context)
        rec.update(proposal.trace())
        if current is None and (proposal.accepted or capture):
            current = self.snapshot()
        expired = capture and (
            capture.get("session") != current.session_id or capture.get("connection") != current.connection_epoch
            or time.monotonic() - capture.get("released_at", time.monotonic()) > 5)
        if proposal.accepted:
            query = _catalog_query(proposal.key, proposal.variant)
            snap = current
            if expired:
                result = Answer("这条提问已过期，请重新提问。", "unavailable")
            else:
                result = query.resolve(query.intent, snap)
            if self._llm_first() and result.status == "answered":
                if not (reason := self._ai_blocker()):
                    rec.update(kind=QueryKind.KNOWN.value, _local_variant=proposal.variant)
                    return self._queue_ai(rec)
                rec.update(ai_fallback=True, reason=reason)
            return self._finish_local(rec, query, snap, result)

        # 6) 未达到本地分界点时，仅转交原句，不提供低分猜测或其遥测答案。
        if expired:
            msg = "这条提问已过期，请重新提问。"
            rec.update(ok=False, layer="refuse", reason=msg, text=msg,
                       ai_eligible=False, local_status="unavailable")
            self._live(state="answer", answer=msg, error="")
            self._play_tts(self._refusal_tts(), msg)
            self._log(self.miss_log, rec)
            return rec
        if proposal.method == "clarify":
            rec["local_status"] = "clarify"
            if proposal.key == "fuel_clarify":
                rec["fuel_status"] = "clarify"
        if reason := self._ai_blocker():
            return self._local_refusal(rec, reason)

        return self._queue_ai(rec)

    def _queue_ai(self, rec: dict) -> dict:
        if rec["source"] == "voice":
            cue = getattr(self.player, "radio_cue", None)
            if isinstance(cue, tuple) and self.player.play_cue_async(*cue):
                rec["_skip_start_beep"] = True
        rec.update({"ok": False, "layer": "ai_pending", "ai_eligible": True,
                    "_pending_epoch": self._ai_epoch, "_pending_turn": self._question_turn,
                    "reason": "已转交 AI 比赛工程师处理"})
        self._live(state="thinking", answer="", error="")
        return rec

    def _remember_local(self, rec, snap):
        key = rec.get("local_candidate")
        if key in qa_library.LABELS:
            self._previous_local = qa_library.Previous(
                key, rec["source"], snap.session_id, snap.connection_epoch, time.monotonic())

    def _finish_local(self, rec, query, snap, result):
        rec.update(layer=query.layer, kind=QueryKind.KNOWN.value,
                   intent=rec["local_candidate"], ai_eligible=False,
                   ok=result.status == "answered", text=result.text, local_status=result.status)
        if query.layer == "local_fuel":
            rec["fuel_status"] = result.status
        if rec["ok"]:
            self._remember_local(rec, snap)
        else:
            rec["reason"] = result.text
        self._speak_text(result.text)
        self._log(self.qa_log if rec["ok"] else self.miss_log, rec)
        return rec

    # ------------------------------------------------------------------ 改车
    def car_control_status(self) -> dict:
        if self.car is None:
            return {"enabled": False, "available": False, "verify": False,
                    "error": "未初始化"}
        return self.car.status()

    def _fill_decision(self, rec: dict) -> dict:
        snap = self.snapshot()
        level = getattr(snap, "fuel_level", None)
        pct = getattr(snap, "fuel_pct", None)
        if (not isinstance(level, (int, float)) or isinstance(level, bool)
                or not isinstance(pct, (int, float)) or isinstance(pct, bool)):
            return {"litres": None, "reason": "读不到油箱容量，加满请在黑框里设"}
        if not math.isfinite(level) or not math.isfinite(pct):
            return {"litres": None, "reason": "读不到油箱容量，加满请在黑框里设"}
        if pct <= 0.001 or level < 0:
            return {"litres": None, "reason": "读不到油箱容量，加满请在黑框里设"}
        capacity = level / pct
        need = capacity - level
        rec["cc_fill"] = {"level": round(level, 2), "pct": round(pct, 3),
                          "capacity": round(capacity, 2),
                          "need": round(need, 2)}
        if need <= 0:
            return {"litres": None, "reason": "油箱已经是满的，不用再加"}
        if need < car_control.FUEL_MIN_L:
            return {"litres": None,
                    "reason": "还差不到 1 升，进站广播只能报 1–120 的整数升"}
        if need > car_control.FUEL_MAX_L:
            return {"litres": None,
                    "reason": f"估算还需 {need:.1f} 升，超过单次 120 升上限，请在黑框里设"}
        nearest = round(need)
        if abs(need - nearest) > 1e-6:
            return {"litres": None,
                    "reason": (f"估算还需 {need:.1f} 升；进站广播只收整数升，"
                               f"请说「加 {math.floor(need)} 升」或"
                               f"「加 {math.ceil(need)} 升」")}
        return {"litres": float(nearest), "reason": None}

    def peek_car_command(self, text: str) -> dict | None:
        if not (text or "").strip():
            return None
        try:
            return command_match.match(text)
        except Exception:      # noqa: BLE001
            return None

    def capture_context(self) -> dict:
        """录音开始时记录授权与连接代次。热重载或重连不得复用旧口令。"""
        epoch = self._pit_epoch
        s = self.snapshot()
        return {"session": s.session_id, "connection": s.connection_epoch,
                "authorized": bool(s.connected and self.car and self.car.enabled),
                "epoch": epoch, "captured_at": time.monotonic()}

    def _pit_blocker(self, s, capture=None, *, check_age=True):
        if self.car is None or not self.car.enabled:
            return NO_CAR_CONTROL_TEXT
        if self._simulated or s.source == "sim":
            return "模拟模式只允许预检，不会修改游戏。"
        if not s.connected:
            return "游戏未连接，进站指令未执行。"
        if not s.session_id or None in s.session_id:
            return "无法确认当前场次，请稍后重说进站指令。"
        if capture is not None:
            if not capture.get("authorized") or capture.get("epoch") != self._pit_epoch:
                return "进站授权已变化，请重新下达口令。"
            if (capture.get("session") != s.session_id
                    or capture.get("connection") != s.connection_epoch):
                return "已切换场次或重新连接，旧进站口令已取消。"
            if capture.get("ptt_clipped"):
                return "录音首尾可能被截断，进站指令未执行。按下稍等再说，整句说完再松开。"
            if capture.get("ptt_uncertain"):
                return "两次语音识别的进站操作不一致，未执行。请完整重说一次。"
            released = capture.get("released_at", capture["captured_at"])
            if check_age and time.monotonic() - released > 5.:
                return "进站口令等待超过五秒，已取消，请重说。"
        return None

    def _try_car_command(self, text: str, rec: dict, capture) -> dict | None:
        p = lambda s: print(s, file=self.out)  # noqa: E731
        action = command_match.match(text)
        if action is None:
            return None

        rec.update({"cc_action": dict(action), "kind": "operation", "layer": "car_control"})

        if action["kind"] == "unsupported":
            reason = action.get("reason") or UNSUPPORTED_OP_TEXT
            p(f"  ✗ 改车不支持：{reason}")
            rec.update({"ok": False, "text": reason, "reason": reason})
            self._speak_text(reason)
            self._log(self.miss_log, rec)
            return rec

        # 同步输入使用当前场次。排队的语音若没有采集信息，绝不能补认当前场次。
        if capture == {}:
            capture = self.capture_context()

        def guard():
            return self._pit_blocker(self.snapshot(), capture or {})

        reason = guard()
        if reason:
            p(f"  ✗ {reason}")
            rec.update({"ok": False, "text": reason, "reason": reason})
            self._speak_text(reason)
            self._log(self.miss_log, rec)
            return rec

        if not self.car.available:
            msg = "未连接游戏，改车指令没有发出。"
            p(f"  ✗ {msg}")
            rec.update({"ok": False, "text": msg, "reason": msg})
            self._speak_text(msg)
            self._log(self.miss_log, rec)
            return rec

        if action["kind"] == "fuel":
            if action.get("full"):
                decision = self._fill_decision(rec)
                if decision["litres"] is None:
                    p(f"  ✗ 加满未执行：{decision['reason']}")
                    rec.update({"ok": False, "text": decision["reason"],
                                "reason": decision["reason"]})
                    self._speak_text(decision["reason"])
                    self._log(self.miss_log, rec)
                    return rec
                action["litres"] = decision["litres"]
            rec["cc_action"] = dict(action)

        result = self.car.apply(action, guard=guard)
        rec.update({"cc_sent": result.get("sent"),
                    "cc_error": result.get("error")})
        if not result.get("ok"):
            p(f"  ✗ 改车发送失败：{result.get('error')}")
            rec.update({"ok": False, "text": CC_FAIL_TEXT, "reason": result.get("error")})
            self._speak_text(CC_FAIL_TEXT)
            self._log(self.miss_log, rec)
            return rec

        verified = None
        if self.car.verify:
            verified = self.car.verify_applied(
                action, lambda: self.snapshot().pit_sv_flags,
                read_fuel=lambda: self.snapshot().pit_sv_fuel)
            # 切场后的黑框即使恰好与目标相同，也不能用于确认旧场次。
            changed = self._pit_blocker(self.snapshot(), capture, check_age=False)
            if changed:
                verified = {"verified": False, "reason": changed}
            rec["cc_verified"] = verified
            p(f"  改车回读：{verified}")

        applied = verified is None or verified.get("verified") is True
        if not applied:
            rec.update({"ok": False, "text": CC_FAIL_TEXT, "reason": verified.get("reason")})
            self._speak_text(CC_FAIL_TEXT)
            self._log(self.miss_log, rec)
            return rec

        spoken = _format_cc_confirm(action)
        rec.update({"ok": True, "kind": "operation", "layer": "car_control",
                    "text": spoken, "reason": "已执行改车指令", "cc_applied": applied})
        p(f"  ✓ 改车：{action} → {spoken}")
        self._speak_text(spoken)
        self._log(self.qa_log, rec)
        return rec

    # ------------------------------------------------------------------ AI 路径
    def cancel_ai(self) -> None:
        self._ai_epoch = getattr(self, "_ai_epoch", 0) + 1

    def ask_ai(self, text: str, kind: QueryKind, intent: str | None = None,
               rule_ok: bool = False, *, source: str = "voice",
               extra: dict[str, Any] | None = None) -> dict:
        with self.user_radio():
            if not self._ai_request_lock.acquire(blocking=False):
                reason = "上一条工程师回答尚未结束，请稍后重试"
                self._live(state="error", answer="", error=reason)
                return {"q": text, "ok": False, "layer": "ai_busy", "reason": reason}
            try:
                return self._ask_ai(text, kind, intent, rule_ok, source=source, extra=extra)
            finally:
                self._ai_request_lock.release()

    def _ask_ai(self, text: str, kind: QueryKind, intent: str | None = None,
               rule_ok: bool = False, *, source: str = "voice",
               extra: dict[str, Any] | None = None) -> dict:
        """锁外走 AI 工程师 + TTS 合成播报，等待期间麦克风保持响应。"""
        p = lambda s: print(s, file=self.out)  # noqa: E731
        rec: dict = {"q": text, "source": source, **(extra or {}),
                     "kind": kind.value}
        rec.pop("ai_eligible", None)
        skip_start_beep = rec.pop("_skip_start_beep", False) is True
        pipeline = self.ai
        epoch = rec.pop("_pending_epoch", self._ai_epoch)
        turn = rec.pop("_pending_turn", self._question_turn)
        variant = rec.pop("_local_variant", None)
        handoff = "local_confidence" in rec and rec.get("layer") == "ai_pending"
        if handoff:
            if variant is None and (reason := self._ai_blocker()):
                return self._local_refusal(rec, reason)
            rec.pop("local_status", None)
            rec.pop("fuel_status", None)
        if pipeline is None and variant is None:
            rec.update({"ok": False, "layer": "ai_unconfigured", "reason": "AI 未启用"})
            return rec
        fallback = _catalog_query(rec["local_candidate"], variant) if variant is not None else None

        def ai_cancelled() -> bool:
            return (self.ai is not pipeline or self._ai_epoch != epoch
                    or self._question_turn != turn)

        if not (text or "").strip():
            p("  ✗ 识别文本为空，不请求模型")
            rec.update({"ok": False, "layer": "refuse", "reason": EMPTY_HEARD_TEXT})
            self._live(state="error", answer="", error=EMPTY_HEARD_TEXT)
            self._log(self.miss_log, rec)
            return rec

        snap = None
        failed = False
        try:
            snap = self.snapshot()
            laps = list(getattr(self.derive, "lap_records", []) or [])
            if not ai_cancelled() and pipeline is not None:
                self._live(state="thinking", answer="", error="")
                question = text
                if fallback and rec.get("local_match") == "follow_up":
                    question += f"（追问的是{fallback.label}）"
                result = pipeline.handle(
                    question, snap, kind, laps,
                    rule_ok=rule_ok, intent=intent,
                    cancelled=ai_cancelled,
                    **({"skip_learn": True} if handoff or self._llm_first() else {}),
                    **({"skip_start_beep": True} if skip_start_beep else {}),
                )
            else:
                result = AiResult(reason="AI 已关闭或切换")
        except Exception as exc:   # noqa: BLE001
            # 第三方异常可能包含请求头、密钥或整段响应。
            failed = True
            result = AiResult(reason=f"AI 处理异常（{type(exc).__name__}），请重试")

        if ai_cancelled():
            if self._question_turn == turn:
                self._on_ai_cancel()
            rec.update({
                "ok": False,
                "layer": "ai_cancelled",
                "ai_source": "refused",
                "ai_text": "",
                "ai_checks": {"cancelled": "yes"},
                "reason": "AI 已关闭或切换，在途回答已取消并丢弃",
                "cancelled": True,
            })
            self._log(self.miss_log, rec)
            return rec

        if fallback and snap is not None:
            with self._operation_lock:
                if not ai_cancelled():
                    if result.ok:
                        self._remember_local(rec, snap)
                    elif not result.checks.get("cancelled") and not result.checks.get("freshness"):
                        # 不复用请求前的数值。远端失败后取新帧，并防止跨场次或断线重连。
                        current = self.snapshot()
                        if (snap.session_id == current.session_id
                                and snap.connection_epoch == current.connection_epoch):
                            reading = fallback.resolve(fallback.intent, current)
                            rec.update(ai_fallback=True, reason=result.reason,
                                       ai_latency_ms=result.latency_ms)
                            return self._finish_local(rec, fallback, current, reading)

        evidence = result.evidence if isinstance(result.evidence, dict) else {}
        learned_id = evidence.get("learn_entry_id")
        review_id = (learned_id if isinstance(learned_id, str) and learned_id
                     else uuid.uuid4().hex[:12])
        layer = ("ai_learn" if result.source == "learn"
                 else ("ai_model" if result.ok else "ai_refused"))
        if failed:
            layer = "ai_error"
        rec.update({
            "layer": layer,
            "ai_source": result.source,
            "ai_text": result.text,
            "ai_checks": result.checks,
            "ok": result.ok,
            "ai_latency_ms": result.latency_ms,
            "ai_dynamic": bool(result.dynamic),
            "ai_template": result.template,
            "ai_evidence": result.evidence,
            "review_id": review_id,
        })
        if not result.ok:
            if (self._llm_first() and not result.text and not result.checks.get("cancelled")
                    and not result.checks.get("freshness")):
                return self._local_refusal(rec, result.reason, layer=layer)
            rec["reason"] = result.reason
            self._live(state="error", answer="", error=result.reason)
            p(f"  ✗ AI 未给出可用回答：{result.reason}")
            self._log(self.miss_log, rec)
            return rec

        rec.pop("reason", None)
        self._live(state="answer", answer=result.text or "", error="")
        p(f"  ✎ AI（{result.source}）{result.latency_ms}ms：{result.text}")
        self._log(self.qa_log, rec)
        return rec

    # ------------------------------------------------------------------ 播报辅助
    def _speak_text(self, text: str) -> bool:
        """更新 Overlay 并用当前 TTS（本地 ZipVoice 流式或云端整句）播报一段短句。"""
        clean = (text or "").strip()
        if not clean:
            return False
        print(f"  ↩ 「{clean}」", file=self.out)
        if self.live.get("state") != "error":
            self._live(state="answer", answer=clean, error="")
        return self._play_tts(self.tts, clean)

    def _play_tts(self, engine, clean: str) -> bool:
        if engine is None or not getattr(self.player, "enabled", True):
            return False
        try:
            can_stream = (
                getattr(engine, "supports_streaming", False) is True
                and self.player is not None
                and getattr(self.player, "supports_streaming", False) is True
                and callable(getattr(self.player, "play_stream", None))
            )
            if can_stream:
                self.player.play_stream(engine.synth_stream(clean))
                return True
            audio = engine.synth(clean)
            if audio:
                self.player.play_bytes(audio)
                return True
        except Exception as exc:  # noqa: BLE001
            print(f"  ⚠ 语音合成播报跳过：{exc}", file=self.out)
        return False

    # ------------------------------------------------------------------ 配置视图
    def config_view(self) -> dict:
        """给界面看的配置子集（不含任何密钥）。"""
        c = self.cfg
        return {
            "asr": dict(c.get("asr", {})),
            "ptt": {k: v for k, v in c.get("ptt", {}).items()},
            "playback": {
                "enabled": bool(c["playback"]["enabled"]),
                "device": c["playback"].get("device"),
                "volume": c["playback"].get("volume", 1.0),
            },
            "telemetry": {"provider": c["telemetry"]["provider"]},
            "ai": self.ai_config_view(),
            "car_control": self.car_config_view(),
            "overlay": dict(c.get("overlay") or {}),
        }

    def car_config_view(self) -> dict:
        cf = (self.cfg or {}).get("car_control") or {}
        live = self.car
        return {
            "enabled": bool(live.enabled) if live is not None
                       else bool(cf.get("enabled", False)),
            "verify": bool(cf.get("verify", True)),
            "available": bool(live.available) if live is not None else False,
            "configured": live is not None,
            "error": (live.status().get("error") if live is not None else None),
        }

    def ai_config_view(self) -> dict:
        """AI 与 TTS 配置对外视图：**只有布尔，没有密钥明文**。"""
        from .llm_engine import thinking_supported

        ai = (self.cfg or {}).get("ai") or {}
        tts = ai.get("tts") or {}
        return {
            "enabled": bool(ai.get("enabled")),
            "llm_first": bool(ai.get("llm_first")),
            "thinking_mode": ai.get("thinking_mode") or "off",
            "thinking_supported": thinking_supported(
                ai.get("base_url") or "", ai.get("model") or ""),
            "provider": ai.get("provider"),
            "base_url": "" if url_contains_credentials(ai.get("base_url") or "") else ai.get("base_url") or "",
            "model": ai.get("model") or "",
            "api_key_set": bool(ai.get("api_key")),
            "api_key_saved": bool(self.cfg.get("_ai_key_saved")),
            "api_key_unavailable": bool(self.cfg.get("_ai_key_unavailable")),
            "api_key_persistent": cfg_mod.windows_credentials.SUPPORTED,
            "timeout_s": ai.get("timeout_s"),
            "max_tokens": ai.get("max_tokens"),
            "max_answer_chars": ai.get("max_answer_chars"),
            "tts": {
                "adapter": tts.get("adapter") or "off",
                "base_url": "" if url_contains_credentials(tts.get("base_url") or "") else tts.get("base_url") or "",
                "model": tts.get("model") or "",
                "voice": tts.get("voice") or "",
                "speaker": tts.get("speaker") or "",
                "model_dir": tts.get("model_dir") or "",
                "local_voice": tts.get("local_voice", "naidou"),
                "num_threads": tts.get("num_threads", 4),
                "speed": tts.get("speed", 1.0),
                "num_steps": tts.get("num_steps", 4),
                "radio_fx": bool(tts.get("radio_fx", False)),
                "prompt_wav": tts.get("prompt_wav") or "",
                "prompt_text": tts.get("prompt_text") or "",
                "api_key_set": bool(tts.get("api_key")),
            },
        }

    def apply_live(self, patch: dict) -> None:
        if "volume" in patch:
            self.player.volume = float(patch["volume"])
        if "output_device" in patch:
            from .listener import resolve_device
            self.player.device = resolve_device(patch["output_device"])
        if "enabled" in patch:
            self.player.enabled = bool(patch["enabled"])

    # ------------------------------------------------------------------ 调试预览
    def explain(self, text: str) -> dict:
        """文字试问预检：不调模型、不改车、不发声，展示三段路由预期。"""
        t0 = time.perf_counter()
        clean = (text or "").strip()
        snap = self.snapshot()
        cc = self.peek_car_command(clean)
        previous = self._previous_local
        context = previous.key if previous and previous.valid(snap, "keyboard") else ""
        kind = QueryKind.OPERATION if cc is not None else classify(clean, None)
        blocked = None
        proposal = None
        reason = None

        if not clean:
            pre = {"state": "miss", "label": "输入为空", "detail": EMPTY_HEARD_TEXT}
            route_target = "refuse"
        elif is_full_split(clean):
            pre = {"state": "hit", "label": "全量分段红线", "detail": FULL_SPLIT_TEXT}
            route_target = "segment_full_split"
        elif cc is not None:
            if cc.get("kind") == "unsupported":
                blocked = cc.get("reason") or UNSUPPORTED_OP_TEXT
            else:
                blocked = self._pit_blocker(snap)
                if not blocked and not self.car.available:
                    blocked = "进站控制尚未连接游戏，请稍后重试。"
                if not blocked and cc.get("full"):
                    blocked = self._fill_decision({})["reason"]
            if blocked:
                pre = {"state": "miss", "label": "进站控制不可执行", "detail": blocked}
            else:
                pre = {"state": "hit", "label": f"进站控制 · {cc.get('kind')}",
                       "detail": "确定性本地词表命中，执行后会直接更改游戏进站勾选（不经过 AI）"}
            route_target = "car_control"
        elif asks_lap_gap(clean):
            pre = {"state": "miss", "label": "圈差红线拦截", "detail": LAP_GAP_REFUSE_TEXT}
            route_target = "safety"
        elif kind is QueryKind.SAFETY:
            pre = {"state": "miss", "label": "安全边界拦截", "detail": SAFETY_REFUSE_TEXT}
            route_target = "safety"
        elif kind is QueryKind.OPERATION:
            pre = {"state": "miss", "label": "能力边界拦截", "detail": UNSUPPORTED_OP_TEXT}
            route_target = "safety"
        elif (proposal := _proposal(clean, context)).accepted:
            query = _catalog_query(proposal.key, proposal.variant)
            result = query.resolve(query.intent, snap)
            kind = QueryKind.KNOWN
            pre = {"state": "hit", "label": f"本地 · {query.label}",
                   "detail": result.text}
            route_target = query.layer
            if self._llm_first() and result.status == "answered":
                if blocker := self._ai_blocker():
                    pre["detail"] = f"{blocker} 将使用本地读数。{result.text}"
                else:
                    route_target = "ai"
                    pre = {"state": "hit", "label": "优先交给 AI 工程师",
                           "detail": f"执行时请求模型，失败时重新查询本地{query.label}。"}
        elif reason := self._ai_blocker():
            pre = {"state": "miss", "label": "本地拒答", "detail": LOW_CONFIDENCE_TEXT}
            route_target = "ai_unconfigured"
        else:
            pre = {"state": "hit", "label": "转交 AI 工程师",
                   "detail": "本地匹配分不足，交给模型结合遥测回答，不采用本地猜测。"}
            route_target = "ai"

        # 第二段：AI 工程师状态
        if reason:
            ai_check = {"state": "miss", "label": "AI 未启用" if self.ai is None else "AI 暂不可用",
                        "detail": reason}
        elif route_target != "ai":
            ai_check = {"state": "skip", "label": "不经过模型",
                        "detail": "本地处理，不消耗问答模型额度"}
        else:
            model_name = ((self.cfg.get("ai") or {}).get("model") or "已配置模型")
            ai_check = {"state": "hit", "label": f"就绪 · {model_name}",
                        "detail": "将携带实时遥测上下文请求模型，并校验数值来源与字数上限"}

        # 第三段：语音合成通道
        if reason:
            local = self._refusal_tts()
            tts_st = ({"adapter": "local", **local.local_status()} if local is not None
                      else {"adapter": "off", "ready": False})
        else:
            tts_st = self.tts_status()
        adapter_names = {"local": "本地离线 ZipVoice", "doubao": "豆包云端 TTS",
                         "openai": "OpenAI 兼容 TTS", "off": "仅文字（未开启播报）"}
        if tts_st["adapter"] == "off":
            tts_check = {"state": "skip", "label": adapter_names["off"],
                         "detail": "回答会显示在主界面与 Overlay，不出声"}
        elif tts_st["ready"]:
            tts_check = {"state": "hit",
                         "label": f"{adapter_names.get(tts_st['adapter'], tts_st['adapter'])} · 就绪",
                         "detail": f"模型目录：{tts_st['model_dir']}" if tts_st["model_dir"] else "回答生成后直接经耳机播报"}
        else:
            tts_check = {"state": "miss",
                         "label": f"{adapter_names.get(tts_st['adapter'], tts_st['adapter'])} · 未就绪",
                         "detail": tts_st.get("error") or "请检查语音播报配置"}

        return {
            "text": clean,
            **(proposal.trace() if proposal else {}),
            "kind": kind.value,
            "route": route_target,
            "can_execute": blocked is None,
            "cc_action": cc,
            "precheck": pre,
            "ai_check": ai_check,
            "tts_check": tts_check,
            "intent_ms": round((time.perf_counter() - t0) * 1000, 1),
            "snapshot": self.snapshot_fields(snap),
            "note": blocked or ("预览本身不会调用大模型、改车或播报。" if route_target != "car_control"
                     else "这句话是进站控制指令，点击下方按钮会实际修改游戏进站勾选。"),
        }

    @staticmethod
    def snapshot_fields(s) -> dict:
        return {
            "connected": bool(s.connected), "source": s.source,
            "air_temp": s.air_temp, "track_temp": s.track_temp,
            "track_wetness": s.track_wetness, "skies": s.skies,
            "track_wetness_label": s.wetness_label(),
            "precip": s.precip, "declared_wet": s.declared_wet,
            "fuel_level": s.fuel_level, "fuel_per_lap": s.fuel_per_lap,
            "laps_of_fuel": s.laps_of_fuel,
            "lap": s.lap, "laps_remain": s.laps_remain,
            "lap_last": s.lap_last, "lap_best": s.lap_best,
            "position": s.position, "field_size": s.field_size,
            "incident_count": s.incident_count, "flags": s.flags,
            "gap_ahead_s": s.gap_ahead_s, "gap_behind_s": s.gap_behind_s,
            "gap_behind_trend": s.gap_behind_trend,
            "class_position": s.class_position, "speed_kph": s.speed_kph,
            "lap_current": s.lap_current,
            "relative_humidity": s.relative_humidity,
            "water_temp": s.water_temp, "oil_temp": s.oil_temp,
            "rpm": s.rpm, "gear": s.gear, "voltage": s.voltage,
            "pits_open": s.pits_open, "gap_estimated": s.gap_estimated,
            "tyre_history": s.tyre_history,
            "pit_sv_flags": s.pit_sv_flags, "pit_sv_fuel": s.pit_sv_fuel,
            "fast_repairs_available": s.fast_repairs_available,
            "on_pit_road": s.on_pit_road, "in_pit_stall": s.in_pit_stall,
            "time_remain_s": s.time_remain_s,
        }

    # ------------------------------------------------------------------ 杂项
    def info_lines(self) -> list[str]:
        tts_st = self.tts_status()
        ai_st = self.ai_status()
        lines = [
            f"AI 工程师：{'已启用' if ai_st['enabled'] else '未启用'}"
            f"（{'就绪' if ai_st['available'] else '待配置'}）",
            f"语音合成：{tts_st['adapter']}（{'就绪' if tts_st['ready'] else (tts_st['error'] or '未启用')}）",
        ]
        return lines

    def segments_model(self):
        return getattr(getattr(self, "derive", None), "segments", None)

    def snapshot(self):
        snap = self.sampler.read()
        segments = self.segments_model()
        if segments is not None:
            try:
                snap.segments = segments
            except Exception:      # noqa: BLE001
                pass
        return snap

    def close(self):
        self._ai_epoch = getattr(self, "_ai_epoch", 0) + 1
        if isinstance(getattr(self, "ai", None), AiPipeline):
            self.ai.retired.set()
        radio = getattr(self, "radio", None)
        if radio is not None:
            radio.close()
        else:
            self.player.stop()
        if hasattr(self.player, "wait_idle"):
            self.player.wait_idle()
        self.sampler.close()
        if self.car is not None:
            self.car.close()

    def _log(self, path: pathlib.Path, rec: dict) -> None:
        rec = dict(rec)
        rec["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.history.append(rec)
        if path == self.miss_log:
            self._write_log(self.qa_log, rec)
        self._write_log(path, rec)

    @staticmethod
    def _write_log(path, rec):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            pass
