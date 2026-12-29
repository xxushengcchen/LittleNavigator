"""AI 编排层：决定一个问题该不该走模型，以及走完整条链。

这是把前九个模块缝起来的地方，也是档位规则唯一落地的地方。

为什么档位矩阵单独抽成 `should_engage` 纯函数：
    它是安全边界的形状。放在大函数里用一堆 if 判断，改动时没人能一眼看懂
    「什么情况下会调模型」。抽成纯函数后，它可以被穷举测试，也便于在
    引擎里复用同一份判断。
"""
from __future__ import annotations

import threading

import collections
import json
import pathlib
import re
import time

from . import ai_constants as const
from . import answer_checks, http_transport, numbers as numbers_mod, race_context
from .ai_learn import LearnStore, fill_template
from .llm_engine import (AdaptiveBreaker, LlmClient, LlmError,
                         estimate_prompt_tokens)
from .query_class import QueryKind
from .tts_engine import TtsEngine, TtsError

# 「N 秒」这样的时长表述。前置不能是数字/小数点，避免从更长的数字里截一段出来。
_SECONDS_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*秒")


def _fallback_seconds_to_spoken(seconds: float) -> str:
    """T1 的 `numbers.seconds_to_spoken` 不可用时的同口径兜底。

    只在 helper 缺失/签名不兼容时走到这里；格式与契约一致：>=60s → X分Y.Z秒。
    """
    ticks = int(round(float(seconds) * 10))
    whole, frac = divmod(ticks, 10)
    if whole < 60:
        return f"{whole}.{frac}秒"
    minutes, secs = divmod(whole, 60)
    return f"{minutes}分{secs}.{frac}秒"


def spoken_seconds(seconds: float) -> str:
    """把秒数转成口语时长，优先用 T1 的 `numbers.seconds_to_spoken`。"""
    func = getattr(numbers_mod, "seconds_to_spoken", None)
    if callable(func):
        try:
            return func(seconds, 1)
        except (TypeError, ValueError):
            pass
    return _fallback_seconds_to_spoken(seconds)


def rewrite_spoken_durations(text: str) -> str:
    """把 AI 文本里 >=60 秒的时长改写成「X分Y.Z秒」（v1.5.2）。

    为什么必须在校验之后做：answer_checks 的数字闸按「原样引用」核对数字，
    先把 83.512 改写成「1分23.5秒」再去校验，等于自己制造了一个对不上的数。
    所以时序固定为：三道闸通过 → 改写 → 写 Overlay → TTS。
    """
    if not (text or "").strip():
        return text or ""

    def repl(match: re.Match) -> str:
        raw = match.group(1)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return match.group(0)
        if value < 60:
            return match.group(0)
        spoken = spoken_seconds(value)
        return spoken or match.group(0)

    return _SECONDS_RE.sub(repl, text)


class AiResult:
    """一次 AI 处理的结果。字段刻意扁平，便于直接塞进日志与界面状态。"""

    def __init__(self, ok: bool = False, text: str = "", source: str = "refused",
                 reason: str = "", checks: dict | None = None,
                 latency_ms: int = 0, dynamic: bool = False,
                 template: dict | None = None, evidence: dict | None = None):
        self.ok = ok
        self.text = text
        self.source = source          # "learn" | "model" | "refused"
        self.reason = reason
        self.checks = checks or {}
        self.latency_ms = latency_ms
        # 复盘入库用：只有显式静态回答可作为知识；动态或未知回答
        # 缺少模板时仍保留动态标记，由学习库拒绝缓存，不能降成静态。
        self.dynamic = dynamic
        self.template = template
        self.evidence = evidence or {}

    def as_dict(self) -> dict:
        return {"ok": self.ok, "text": self.text, "source": self.source,
                "reason": self.reason, "checks": self.checks,
                "latency_ms": self.latency_ms,
                "dynamic": self.dynamic, "template": self.template,
                "evidence": self.evidence}


def should_engage(kind: QueryKind, mode: str = "all", rule_ok: bool = False,
                  intent: str | None = None,
                  whitelist: list[str] | None = None) -> bool:
    """安全边界判定：这句话该不该交给模型。

    本地预录语音包体系已移除，所有正常赛场问答统一交由 AI 工程师处理；
    仅保留两条不可逾越的本地硬红线：
      · SAFETY    红线，不解释处罚、不聊比赛外的事
      · OPERATION 能力边界，车辆/进站操作走确定性本地控制，绝不经模型
    """
    if kind is QueryKind.SAFETY or kind is QueryKind.OPERATION:
        return False
    return True


class RateGate:
    """进程内 60 秒滑窗限额（审计 A16）。

    配置里一直有 ``ai.rate_limit_per_min``，但生产路径没有任何门禁，
    模型可以被无限调用。这里在真正发请求前原子地占一个额度：
    只统计**真正外发**的调用（学习库命中、未配置 AI、被取消都不扣）。
    0 表示禁用自动外发。状态只在内存，不写用户配置。
    """

    WINDOW_S = 60.0

    def __init__(self, limit_per_min, clock=None):
        self.limit = max(0, int(limit_per_min))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._stamps: collections.deque[float] = collections.deque()

    def acquire(self) -> bool:
        now = self._clock()
        with self._lock:
            if self.limit <= 0:
                return False
            while self._stamps and now - self._stamps[0] >= self.WINDOW_S:
                self._stamps.popleft()
            if len(self._stamps) >= self.limit:
                return False
            self._stamps.append(now)
            return True


class AiPipeline:
    """把分类、学习库、模型、校验、TTS 串成一条链。

    时序约束（来自 spec 第六节）：
      · 学习库命中就不调模型（便宜且数值由模板重算）
      · 模型调用受 LlmClient 的硬截止与单飞约束
      · 三道闸任一不过即降级为「答不了」，不播半句话
    """

    def __init__(self, cfg: dict, store: LearnStore | None = None, out=None,
                 player=None, snapshot_provider=None, on_live=None,
                 on_cancel=None, tts: TtsEngine | None = None):
        import sys

        self.cfg = cfg
        self.out = out or sys.stdout
        ai = (cfg or {}).get("ai", {}) or {}
        self.mode = "all"
        self.whitelist: list[str] = []
        self.max_answer_chars = const.clamp_int(
            ai.get("max_answer_chars", const.MAX_ANSWER_CHARS_HARD),
            const.MAX_ANSWER_CHARS_HARD, "ai.max_answer_chars")
        self.max_input_tokens = const.MAX_INPUT_TOKENS_HARD
        self.rate_limit_per_min = ai.get("rate_limit_per_min", 6)
        self.rate_gate = RateGate(self.rate_limit_per_min)
        self.breaker = AdaptiveBreaker()
        self.store = store
        self.thinking_mode = (ai.get("thinking_mode")
                              if ai.get("thinking_mode") in ("off", "low")
                              else "off")

        self.retired = threading.Event()
        self.client: LlmClient | None = None
        if all(isinstance(ai.get(k), str) and ai[k].strip() for k in ("base_url", "api_key", "model")):
            self.client = LlmClient(
                ai.get("base_url", ""), ai.get("api_key", ""),
                ai.get("model", ""),
                timeout_s=ai.get("timeout_s", const.LLM_DEADLINE_HARD_MAX),
                max_tokens=ai.get("max_tokens", const.MAX_OUTPUT_TOKENS_HARD),
                thinking_mode=self.thinking_mode, cancelled=self.retired.is_set)

        if tts is not None:
            self.tts: TtsEngine | None = tts
        else:
            self.tts = None
            tts_cfg = dict(ai.get("tts") or {})
            adapter = tts_cfg.get("adapter") or "off"
            if adapter != "off":
                if adapter == "local":
                    from . import config as cfg_mod
                    if (cfg or {}).get("_root"):
                        tts_cfg["_root"] = cfg["_root"]
                    asr_models_dir = ((cfg or {}).get("asr") or {}).get("models_dir")
                    if asr_models_dir:
                        tts_cfg["_models_dir"] = str(cfg_mod.resolve(cfg, asr_models_dir))
                try:
                    self.tts = TtsEngine(adapter, tts_cfg)
                except ValueError:
                    self.tts = None
        # 生成出来的音频得有地方去。原先 synth() 的返回值被直接丢弃，
        # 结果「TTS 成功」却什么都没播出来（实测确认）。
        self.player = player
        self.snapshot_provider = snapshot_provider
        # 文案生成后、TTS 出声前通知引擎（Overlay 要在这时就能读到答案）。
        # 刻意做成回调而不是让流水线直接改引擎状态：这一层不认识 Overlay。
        self.on_live = on_live
        # 审计复审 A12：取消发生在 TTS 合成期时 live 已经写了旧答案，
        # 需要一个显式回调让上层把 Overlay 复位（不写旧答案、也不停在“思考中”）。
        self.on_cancel = on_cancel

    # ------------------------------------------------------------------
    @property
    def available(self) -> bool:
        """有没有条件走模型。界面据此显示「未配置」。"""
        return self.client is not None and not self.breaker.should_skip()

    def status(self) -> dict:
        return {"available": self.available,
                "configured": self.client is not None,
                "breaker": self.breaker.state,
                "mode": self.mode,
                "tts": "on" if self.tts else "off"}

    # ------------------------------------------------------------------
    def handle(self, question: str, snap, kind: QueryKind, laps: list[dict],
               rule_ok: bool = False, intent: str | None = None,
               cancelled=None, skip_start_beep: bool = False, skip_learn: bool = False) -> AiResult:
        """走完整条链。任何失败都返回 ok=False，不抛异常给引擎。

        ``cancelled``（审计 A12）：可选的取消探针。AI 被关闭/切换后，在途请求
        仍会返回，旧实现会照常写 live、播 TTS、覆盖 Overlay。传入探针后，
        流水线在写 live / 播放音频之前检查它，一旦取消就整条丢弃：
        不写 Overlay、不合成、不播放、不播固定话术。
        """
        started = time.monotonic()
        captured = getattr(snap, 't', None)
        initial_age = max(0., time.time() - captured) if isinstance(captured, (int, float)) else 0.

        def is_cancelled() -> bool:
            if getattr(self, "retired", None) is not None and self.retired.is_set():
                return True
            if cancelled is None:
                return False
            try:
                return bool(cancelled())
            except Exception:      # noqa: BLE001 - 取消探针是装饰层，坏掉不能中断回答
                return False

        def done(result: AiResult) -> AiResult:
            result.latency_ms = round((time.monotonic() - started) * 1000)
            self._log(question, kind, result)
            return result

        def freshness(*, check_deadline=True) -> str | None:
            age = initial_age + time.monotonic() - started
            if check_deadline and age > const.AI_TOTAL_DEADLINE_HARD_MAX:
                return '回答生成超过实时数据预算'
            if self.snapshot_provider is None:
                return None
            try:
                current = self.snapshot_provider()
                if not current.connected:
                    return '游戏已断开'
                for field in ('session_id', 'connection_epoch', 'on_pit_road', 'in_pit_stall',
                              'fast_repairs_available', 'in_garage'):
                    before, after = getattr(snap, field, None), getattr(current, field, None)
                    if before is not None and after != before:
                        return '比赛或进站状态已经变化'
                before = getattr(snap, 'fuel_level', None)
                after = getattr(current, 'fuel_level', None)
                if isinstance(before, (int, float)) and isinstance(after, (int, float)) and after > before + .5:
                    return '加油后油量已经变化'
            except Exception:
                return '无法确认最新遥测状态'
            return None

        def speak(result: AiResult) -> AiResult:
            result.checks['pre_tts_data_age_s'] = round(initial_age + time.monotonic() - started, 3)
            # 取消检查必须在写 Overlay / 出声之前：旧回答一旦写进 live，
            # 就会覆盖用户当前应该看到的内容（审计 A12）。
            if is_cancelled():
                self._notify_cancel()
                return done(self._mark_cancelled(result))
            stale = freshness()
            if stale:
                self._expire(result, stale, cancelled=is_cancelled)
            else:
                # 圈速口语化必须在三道闸之后、TTS 之前：改写后的文本才是
                # 用户看到/听到的那一份，数字校验仍然只认原始引用。
                result.text = rewrite_spoken_durations(result.text)
                # 先让 Overlay 看到答案，再合成/播报：TTS 是同步阻塞的，
                # 等播完再写等于晚一整句的时长，Overlay 就失去「实时」意义了。
                self._notify_live(result.text)
                self._maybe_speak(result.text, result, before_play=freshness,
                                  cancelled=is_cancelled,
                                  during_play=lambda: freshness(check_deadline=False),
                                  skip_start_beep=skip_start_beep)
                # 审计复审：取消可能发生在 TTS 合成期间，此时 live 已经写了
                # 旧答案；取消后必须把 Overlay 复位，不能停在旧答案/思考中。
            if result.checks.get("cancelled") or is_cancelled():
                self._mark_cancelled(result)
                self._notify_cancel()
            return done(result)

        # 已在取消状态的请求连模型都不该再发（关闭 AI 后才启动的旧任务）。
        if is_cancelled():
            return done(self._mark_cancelled(AiResult()))

        if not should_engage(kind, self.mode, rule_ok, intent, self.whitelist):
            return done(AiResult(reason="当前档位不接管这类问题"))

        # 1) 学习库优先：模板能用当下数值重算，比固定答案可靠
        learned = None if skip_learn else self._from_learn(question, snap, laps, kind)
        if learned is not None:
            return speak(learned)

        # 2) 模型
        if self.client is None:
            return done(AiResult(reason="AI 未配置"))
        if self.breaker.should_skip():
            return done(AiResult(reason="模型连续超时，已暂停。30 秒后可重试，或测试连接恢复。"))

        # A18：system 提示词与问题本身也要计入输入预算。以前只按 ctx 裁剪，
        # 一个很长的问题仍会整条发出去，总量远超上限。超预算就拒答，
        # 不截断问题去猜用户想问什么。
        budget = self.max_input_tokens - estimate_prompt_tokens(question)
        if budget <= 0:
            return done(AiResult(reason='问题太长，超出输入预算'))
        ctx = race_context.build(snap, laps, kind, question)
        ctx = race_context.trim(ctx, budget)
        if race_context.estimate_tokens(ctx) > budget:
            return done(AiResult(reason='上下文与问题合计超出输入预算'))

        # A16：真正外发前占额度；超限不发请求，也不消耗其它重试资源。
        if is_cancelled():
            return done(self._mark_cancelled(AiResult()))
        # 断线或换场时不要把失效遥测发给模型，更不能扣掉本分钟额度。
        stale = freshness() if snap.connected else "游戏已断开"
        if stale:
            return done(AiResult(reason=stale, checks={"freshness": "expired"}))
        if not self.breaker.acquire(self.rate_gate):
            if self.breaker.should_skip():
                return done(AiResult(reason="模型连续超时，30 秒后可重试，或测试连接恢复。"))
            return done(AiResult(reason="问得太频繁了：这一分钟的 AI 额度已经用完，稍后再问"))
        try:
            payload = self.client.ask(ctx, question)
        except http_transport.Cancelled:
            self.breaker.cancel_probe()
            return done(self._mark_cancelled(AiResult()))
        except LlmError as exc:
            cause = exc.__cause__
            timed_out = (isinstance(cause, TimeoutError)
                         or isinstance(getattr(cause, "reason", None), TimeoutError)
                         or "timeout" in str(exc).lower() or "超时" in str(exc))
            self.breaker.record(self.client.last_latency_ms or 0, timed_out)
            return done(AiResult(reason=f"模型调用失败：{exc}"))
        except Exception:
            # 外部客户端的异常也不能令试探永久占用。
            self.breaker.record(0, True)
            raise

        self.breaker.record(self.client.last_latency_ms or 0, False)

        # LlmClient.ask 已经保证返回 dict，但这里再兜一层：
        # 流水线是全链路的汇合点，任何一个坏返回值都不该让整条链崩掉。
        if not isinstance(payload, dict):
            return done(AiResult(reason=f"模型返回格式异常：{type(payload).__name__}"))

        # A15：字段类型先校验再使用。模型返回 answer=123 / refused="false"
        # 这类东西时，后续 .strip() / 真值判断会走错分支，甚至抛异常。
        refused = payload.get("refused")
        if refused is not None and not isinstance(refused, bool):
            return done(AiResult(reason="模型返回格式异常：refused 不是布尔值"))
        if refused:
            reason = payload.get("reason")
            return done(AiResult(reason=(reason.strip()[:120] if isinstance(reason, str)
                                         and reason.strip() else "模型拒绝回答")))
        answer = payload.get("answer")
        if answer is not None and not isinstance(answer, str):
            return done(AiResult(reason="模型返回格式异常：answer 不是字符串"))
        text = (answer or "").strip()
        if not text:
            return done(AiResult(reason="模型没有给出回答"))
        if issue := answer_checks.check_length(answer, self.max_answer_chars):
            return done(AiResult(reason="校验未通过：" + issue, checks={"length": "fail"}))
        if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in answer):
            return done(AiResult(reason="模型回复含无效字符"))
        data_used = payload.get("data_used")
        if data_used is not None and not isinstance(data_used, list):
            return done(AiResult(reason="模型返回格式异常：data_used 不是列表"))
        if data_used and (len(data_used) > 64 or any(
                not isinstance(name, str) or len(name) > 128 for name in data_used)):
            return done(AiResult(reason="模型返回格式异常：数据引用无效"))
        dynamic = payload.get("dynamic")
        if dynamic is not None and not isinstance(dynamic, bool):
            return done(AiResult(reason="模型返回格式异常：dynamic 不是布尔值"))
        template = payload.get("template")
        if template is not None and not isinstance(template, dict):
            return done(AiResult(reason="模型返回格式异常：template 不是对象"))
        confidence = payload.get("confidence")
        if confidence is not None and (isinstance(confidence, bool)
                                       or not isinstance(confidence, (int, float))
                                       or not 0 <= confidence <= 1):
            return done(AiResult(reason="模型返回格式异常：confidence 不是有限数值"))

        ok, checks = answer_checks.run_all(payload, ctx, question,
                                           self.max_answer_chars)
        if not ok:
            return done(AiResult(reason="校验未通过：" + checks.get("reasons", ""),
                                 checks=checks, evidence={'answer': text, 'context': ctx}))

        # 缺失 dynamic 按动态处理，防止赛后把实时结论存成静态知识。
        # 复盘仅在用户手动采纳后使用本次实际送检的上下文生成模板。
        result = AiResult(
            ok=True, text=text, source="model", checks=checks,
            dynamic=dynamic is not False or bool(data_used),
            template=template if dynamic is True else None,
            evidence={"answer": text, "context": ctx, "can_extract_template": dynamic is True})
        return speak(result)

    # ------------------------------------------------------------------
    def _from_learn(self, question: str, snap, laps: list[dict],
                    kind: QueryKind) -> AiResult | None:
        if self.store is None:
            return None
        hit = self.store.match(question)
        if hit is None:
            return None
        kind_name, row = hit
        ctx = race_context.build(snap, laps, kind, question)
        if kind_name == "knowledge":
            text = row.get("a")
            if not isinstance(text, str) or not text.strip():
                return None
            ok, checks = answer_checks.run_all(
                {"answer": text, "data_used": []}, ctx, question, self.max_answer_chars)
            if not ok:
                return None
            return AiResult(ok=True, text=text, source="learn", checks=checks,
                            evidence={"learn_entry_id": row.get("id"),
                                      "learn_kind": "knowledge"})
        filled = fill_template(row.get("template") or {}, ctx)
        if filled is None:
            return None           # 填不出来就退回模型，不要播半句
        # 审计 A07：学习库模板是「以前某次回答」的复现，同样可能编数字、
        # 报长度或说出危险内容。以前它直接返回、完全绕过了三道闸；
        # 现在和模型答案走同一套检查，不通过就退回模型重新回答。
        ok, checks = answer_checks.run_all(
            {"answer": filled, "data_used": []}, ctx, question,
            self.max_answer_chars)
        if not ok:
            return None
        # 再次复盘学习答案时也必须保留原模板，不能将本次填入的
        # 遥测数值重新写成固定知识。
        return AiResult(ok=True, text=filled, source="learn", checks=checks,
                        dynamic=True, template=row.get("template"),
                        evidence={"learn_entry_id": row.get("id"),
                                  "learn_kind": "template"})

    @staticmethod
    def _mark_cancelled(result: AiResult) -> AiResult:
        """把结果标成「已取消」：不留文字、不留模板、不计 breaker。"""
        result.ok = False
        result.source = "refused"
        result.reason = "AI 已关闭或切换，在途回答已取消并丢弃"
        result.text = ""
        result.dynamic = False
        result.template = None
        result.checks = {**result.checks, "cancelled": "yes"}
        if "tts" in result.checks:
            result.checks["tts"] = "cancelled"
        return result

    def _expire(self, result: AiResult, reason: str, *, cancelled=None) -> None:
        if cancelled is not None and cancelled():
            self._mark_cancelled(result)
            return
        result.ok = False
        result.source = 'refused'
        result.reason = reason
        result.text = '数据已经变化，请重新提问。'
        result.dynamic = False
        result.template = None
        result.checks = {**result.checks, 'freshness': 'expired'}
        # 固定提示不引用遥测数值，不把过期回答或模板留给播放/学习路径。
        self._notify_live(result.text)
        self._maybe_speak(result.text, result, cancelled=cancelled)

    def _notify_cancel(self) -> None:
        """把 Overlay 从“思考中/旧答案”复位到“本次回答已取消”。"""
        if self.on_cancel is None:
            return
        try:
            self.on_cancel()
        except Exception:      # noqa: BLE001 - 界面提示失败不能影响主流程
            pass

    def _notify_live(self, text: str) -> None:
        """把「答案已生成、即将出声」告诉引擎（Overlay 数据源）。

        回调异常一律吞掉：Overlay 是装饰层，不该有让答案丢失的能力。
        """
        if self.on_live is None:
            return
        try:
            self.on_live(text)
        except Exception:      # noqa: BLE001
            pass

    def _maybe_speak(self, text: str, result: AiResult, before_play=None,
                      cancelled=None, during_play=None,
                      skip_start_beep: bool = False) -> None:
        """有 TTS 就合成并**播放**；失败只记一笔，文字照常返回。

        刻意捕获 `Exception` 而不只是 `TtsError`：TTS 是可选装饰，
        它出任何问题（编码错误、依赖缺失、适配器内部 bug）都绝不能让
        已经通过校验的文字答案丢掉。

        审计 A12：TTS 合成可能耗时；合成返回后、真正出声前必须再看一次
        取消状态。取消时连固定话术都不播。
        """
        if self.tts is None:
            return
        if self.player is not None and not getattr(self.player, "enabled", True):
            result.checks = {**result.checks, "tts": "disabled"}
            return
        try:
            # 本地离线 ZipVoice 支持分块流式边合成边播：
            # 只要第 1 分块算完（~0.7–0.95s）就立刻做取消/新鲜度闸检查并开流起播，
            # 后续分块在播放窗口内由后台线程并发算完无缝续播，大幅压低首字延迟并避免 6s 过期误杀。
            can_stream = (
                getattr(self.tts, "supports_streaming", False) is True
                and self.player is not None
                and getattr(self.player, "supports_streaming", False) is True
                and callable(getattr(self.player, "play_stream", None))
            )
            if can_stream:
                t_stream = time.monotonic()
                first_ms = None
                stale = None
                started = threading.Event()

                def stop_playing():
                    nonlocal stale
                    if cancelled is not None and cancelled():
                        return True
                    if started.is_set() and during_play is not None and stale is None:
                        stale = during_play()
                    return bool(stale)

                def checked_chunks():
                    nonlocal first_ms, stale
                    options = {"skip_start_beep": True} if skip_start_beep else {}
                    for chunk in self.tts.synth_stream(text, cancelled=stop_playing, **options):
                        if stop_playing():
                            return
                        if first_ms is None:
                            first_ms = round((time.monotonic() - t_stream) * 1000)
                            if before_play is not None:
                                stale = before_play()
                                if stale:
                                    return
                        yield chunk

                def start_playing():
                    nonlocal stale
                    if before_play is not None:
                        stale = before_play()
                    if not stale:
                        started.set()

                try:
                    elapsed = self.player.play_stream(
                        checked_chunks(), on_start=start_playing, cancelled=stop_playing)
                finally:
                    if cancelled is not None and cancelled():
                        self._mark_cancelled(result)
                if result.checks.get("cancelled"):
                    return
                if stale:
                    self._expire(result, stale, cancelled=cancelled)
                    return
                result.checks = {
                    **result.checks,
                    "tts": "ok(stream)" if elapsed and first_ms is not None else "stopped",
                    "tts_first_chunk_ms": first_ms,
                }
                return

            audio = self.tts.synth(text)
            if cancelled is not None and cancelled():
                self._mark_cancelled(result)
                return
            # TTS 本身也可能耗时，必须在声音真正送出前再次检查。
            if before_play is not None:
                stale = before_play()
                if stale:
                    self._expire(result, stale, cancelled=cancelled)
                    return
            # 实测问题：这里原先只检查「合成没报错」，把音频字节丢掉了，
            # 于是界面显示 tts: ok，实际一声没出。必须真的交给播放器。
            played = False
            if audio and self.player is not None:
                self.player.play_bytes(audio)
                played = True
            result.checks = {**result.checks,
                             "tts": "ok" if played else "ok(no-player)"}
        except Exception as exc:       # noqa: BLE001
            if cancelled is not None and cancelled():
                self._mark_cancelled(result)
            else:
                result.checks = {**result.checks, "tts": f"fail: {exc}"[:120]}

    def _log(self, question: str, kind: QueryKind, result: AiResult) -> None:
        try:
            print(f"  AI [{kind.value}] {result.source} "
                  f"{result.latency_ms}ms {result.text or result.reason}",
                  file=self.out)
        except Exception:      # noqa: BLE001
            pass
