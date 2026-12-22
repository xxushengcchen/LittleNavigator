"""OpenAI 兼容的模型调用层：用户自填 endpoint / key / model。

三条设计约束：

1. **不绑定厂商**。按 OpenAI Chat Completions 协议发请求，用户填自己的
   `base_url` / `api_key` / `model`。国内主流厂商与本地推理大多兼容这一格式。
2. **硬截止**。比赛中 3 秒出不了答案等于没用，所以到点主动放弃，不赌
   「可能马上就回来了」。超时值从 `ai_constants` 钳制，配置只能收紧。
3. **单飞**。同一时刻只允许一个请求在路上；新问题会取消旧请求，
   避免后答的话盖住前一句。

零新依赖：用标准库 `urllib.request`，不引入 httpx/openai。
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request

from . import http_transport

from . import ai_constants as const


class LlmError(RuntimeError):
    """模型调用失败的统一异常。调用方据此降级，不区分底层原因。"""


# ---------------------------------------------------------------- 思考开关（v1.5.2）
# 严格按契约只对「认得出的服务商」下发参数：认不出来就什么都不加，也不报错。
# 认错的代价很实在——往不认识的 OpenAI 兼容服务塞一个它不认的字段，
# 有的服务直接 400，用户只会看到「模型调用失败」，查不出原因。
_THINKING_MODES = ("off", "low")
_OPENAI_MODEL_PREFIXES = ("o1", "o3", "o4", "gpt-5")


def thinking_provider(base_url: str, model: str) -> str:
    """认出思考参数该按哪家协议下发：deepseek / openai / unknown。

    判定只看两个线索，不做网络探测：
      · base_url 里带服务商名（deepseek / openai）
      · model 名带服务商前缀（deepseek… / o1 o3 o4 gpt-5…）
    两家都像时按契约顺序取 DeepSeek（先判）。
    """
    base = (base_url or "").strip().lower()
    name = (model or "").strip().lower()
    if "deepseek" in base or name.startswith("deepseek"):
        return "deepseek"
    if "openai" in base or any(name.startswith(p) for p in _OPENAI_MODEL_PREFIXES):
        return "openai"
    return "unknown"


def thinking_supported(base_url: str, model: str) -> bool:
    """界面提示用：这家服务商能不能保证听懂思考开关。"""
    return thinking_provider(base_url, model) != "unknown"


def thinking_params(base_url: str, model: str, mode: str) -> dict:
    """按服务商与档位生成请求体附加参数。

    | 服务商   | off                          | low                                    |
    |----------|------------------------------|----------------------------------------|
    | DeepSeek | {"thinking": {"type": "disabled"}} | {"thinking": {"type": "enabled"}, "reasoning_effort": "low"} |
    | OpenAI   | （不加）                      | {"reasoning_effort": "low"}            |
    | 其他     | （不加）                      | （不加）                                |

    off 时 DeepSeek 必须显式关：deepseek-reasoner 之类的模型默认就思考，
    「不传」等于没关，延迟原样还在。
    """
    mode = mode if mode in _THINKING_MODES else "off"
    provider = thinking_provider(base_url, model)
    if provider == "deepseek":
        if mode == "off":
            return {"thinking": {"type": "disabled"}}
        return {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}
    if provider == "openai":
        # OpenAI 的 off 就是「什么都不传」：非推理模型本来不思考，
        # 推理模型也没有通用的「关掉」字段，硬塞只可能被 400。
        return {"reasoning_effort": "low"} if mode == "low" else {}
    # 未知服务商：契约要求不加参数、不报错，界面另行提示「不保证支持」。
    return {}


def _post_json(url: str, body: dict, headers: dict, timeout: float, *, cancelled=None) -> dict:
    """一次性 POST 并解析 JSON。抽成模块级函数便于测试替换。

    走 http_transport：不跟随跳转（S02）、限 1 MiB、按墙钟返回（A13/A14）。
    """
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    try:
        raw_bytes = http_transport.fetch_bytes(
            "POST", url, headers, data, deadline_s=timeout,
            max_bytes=http_transport.DEFAULT_JSON_LIMIT, reuse_https=True,
            **({"cancelled": cancelled} if cancelled is not None else {}))
    except http_transport.HttpFailure as exc:
        raise LlmError(exc.message) from None
    raw = raw_bytes.decode("utf-8", "replace")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LlmError(f"响应不是合法 JSON：{raw[:200]}") from exc


class AdaptiveBreaker:
    """连续超时达到阈值就打开熔断，避免用户接了个死服务还一直等。

    刻意不用 p90 之类的滑窗判据：10 次里 2 次慢就关太敏感，
    比赛中有一次网络抖动很常见。只认「连续」超时。
    """

    def __init__(self, threshold: int = 3, *, cooldown_s=30., clock=None):
        self.threshold = threshold
        self._lock = threading.Lock()
        self._clock = clock or time.monotonic
        self._cooldown = cooldown_s
        self._retry_at = 0.
        self._consecutive_timeouts = 0
        self._state = "closed"

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == "open" and self._clock() >= self._retry_at:
                return "half_open"
            return self._state

    def record(self, latency_ms: float, timed_out: bool) -> None:
        with self._lock:
            if timed_out:
                self._consecutive_timeouts += 1
                if self._consecutive_timeouts >= self.threshold:
                    self._state = "open"
                    self._retry_at = self._clock() + self._cooldown
            else:
                self._consecutive_timeouts = 0
                self._state = "closed"

    def should_skip(self) -> bool:
        return self.state in ("open", "probing")

    def acquire(self, rate_gate) -> bool:
        """状态查询不占用试探机会。真正发请求前原子取得额度和试探权。"""
        with self._lock:
            if self._state == "probing" or (
                    self._state == "open" and self._clock() < self._retry_at):
                return False
            if not rate_gate.acquire():
                return False
            if self._state == "open":
                self._state = "probing"
            return True

    def reset_half_open(self) -> None:
        """半开：放行一次试探。成功会经 `record` 自动回到 closed。"""
        with self._lock:
            self._state = "open"
            self._retry_at = self._clock()
            self._consecutive_timeouts = self.threshold - 1


def system_prompt() -> str:
    """系统提示词。抽成函数是为了让输入预算把它的开销算进去。"""
    return (
            "你是 iRacing 比赛工程师。只能基于用户提供的遥测数据回答。"
            "数据里没有的，明确说「现在读不到」，绝不推测。"
            "回答简短口语化，常规回答尽量控制在 15 到 30 字内、绝不超过 60 字，不解释推理过程，直接给结论。"
            "默认用自然中文赛车口语表达（如保时捷、法拉利、斯帕、蒙扎、个人最快、晚进站反超等），"
            "严禁中英叠词重复；仅保留 TC、ABS、DRS、ERS、GT3、LMP2 等高频赛车英文缩写。"
            "遇到黄旗、慢车、事故、并排等紧急提醒，控制在 20 字以内的纯中文极简短句。"
            "不要提供调校或操作指令，不要解释处罚原因。"
            "赛段/分段问题只引用 segments 上下文里的段号与段用时差，"
            "只陈述观察到的差值，不归因刹车点、走线、轮胎或车辆设置，不预测下一圈。"
            "数字必须原样引用上下文里给出的值，不要自己计算或四舍五入；"
            "并且必须使用阿拉伯数字。"
            "\n\n圈速与时长优先引用上下文里的 *_spoken 字段"
            "（如 lap_last_spoken、lap_best_spoken、time_remain_spoken）："
            "它已经是口语化的「分秒」说法，直接原样使用，不要自己把秒换算成分秒，"
            "也不要改写其中的数字。只有没有对应 *_spoken 字段时，才引用原始数值字段。"
            "\n\n赛道干湿以 track_wetness_label 为准，track_wetness=1 不表示湿地。"
            "按当前秒差比较邻车时，较小者更近且优先留意；无趋势数据就不猜谁在逼近。"
            "车速、挡位、温度只报观测值，不推断整车正常。缺少 laps_spare 时只报续航，不断言足以完赛。"
            "只有单圈对比时，不推断多圈节奏是否稳定。"
            "若答案依赖会变化的遥测（包括状态、旗语或数值），dynamic 设为 true；纯知识才为 false。"
            '\n\n只输出 JSON：{"answer": "...", "confidence": 0.0-1.0, '
            '"refused": false, "data_used": ["字段名", ...], "dynamic": true 或 false}'
        )


def estimate_prompt_tokens(question: str) -> int:
    """估算 system 提示与问题本身占用的 token（不含 ctx）。

    审计 A18：以前只按 ctx 大小裁剪，system 提示与问题文本完全不进预算，
    一个很长的问题仍会整条发出去。这里沿用 race_context.estimate_tokens
    的粗估口径（中文 1 字 1 token、ASCII 4 字符 1 token），
    只用于「发不发」的判断，不声称与供应商 tokenizer 精确一致。
    """
    text = (system_prompt() + chr(10) + '遥测上下文：' + chr(10) + '{}' + chr(10) + chr(10) + '问题：' + (question or ""))
    cjk = sum(1 for ch in text if '一' <= ch <= '鿿')
    return cjk + (len(text) - cjk) // 4 + 1

class LlmClient:
    """一个可复用的客户端。线程安全：内部用锁保护单飞与取消标志。"""

    # 意图仲裁的默认预算：它只挑一个候选意图，必须比"回答"快得多，
    # 否则「等它判意图」本身就把用户能接受的延迟吃完了。
    JUDGE_TIMEOUT_DEFAULT = 1.0
    # 仲裁结果最多 80 token：一个 intent 名 + 一个置信度，不需要更多。
    JUDGE_MAX_TOKENS = 80
    # 闸门最多等 50ms：voice 主线不能为了「判意图」排队。
    JUDGE_GATE_WAIT_S = 0.05

    def __init__(self, base_url: str, api_key: str, model: str,
                 timeout_s: float = 2.0, max_tokens: int = 300,
                 thinking_mode: str = "off"):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or ""
        # 配置层已校验；这里再兜一层：坏值按「关闭」处理，绝不因此拒绝发请求。
        self.thinking_mode = (thinking_mode if thinking_mode in _THINKING_MODES
                              else "off")
        # 配置只能收紧：用户写 99 也会被钳到 2.0
        self.timeout_s = const.clamp(timeout_s, const.LLM_DEADLINE_HARD_MAX,
                                     "ai.timeout_s")
        self.max_tokens = const.clamp_int(max_tokens,
                                          const.MAX_OUTPUT_TOKENS_HARD,
                                          "ai.max_tokens")
        self._lock = threading.Lock()
        # 单飞闸门：同一时刻只有一个 ask() 能发请求。见 ask() 的说明。
        self._gate = threading.Lock()
        self.last_latency_ms: float | None = None

    # ------------------------------------------------------------------
    def _endpoint(self) -> str:
        base = self.base_url
        if not base:
            raise LlmError("未配置 base_url")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def _payload(self, ctx: dict, question: str) -> dict:
        system = system_prompt()
        user = "遥测上下文：\n" + json.dumps(ctx, ensure_ascii=False) + \
               "\n\n问题：" + (question or "")
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": self.max_tokens,
            "temperature": 0,
        }
        # 思考开关按服务商下发（契约 §3）：认不出来就原样不加，不报错。
        body.update(thinking_params(self.base_url, self.model,
                                    self.thinking_mode))
        return body

    def ask(self, ctx: dict, question: str) -> dict:
        """发一次请求并返回解析后的 JSON。失败一律抛 LlmError。

        单飞用互斥实现：第二个请求**等**第一个结束（或超时）再发，而不是
        并发跑。原因是 `urlopen` 一旦阻塞，取消标志对它无效——并发只会让两个
        请求同时在路上、互相覆盖 `_inflight`，实测会出现「第二个问题拿到第一个
        的答案」。宁可让新问题等一个已经受限的 ≤2s 窗口，也不能张冠李戴。
        """
        if not self.api_key:
            raise LlmError("未配置 api_key")

        started = time.monotonic()
        timeout = self.timeout_s
        if not self._gate.acquire(blocking=False):
            if not self._gate.acquire(timeout=timeout):
                raise LlmError("上一个请求还没结束")
            timeout -= time.monotonic() - started
        try:
            if timeout <= 0:
                raise LlmError("模型请求等待超时")
            body = self._payload(ctx, question)
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            }
            try:
                data = _post_json(self._endpoint(), body, headers, timeout)
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:200]
                except Exception:      # noqa: BLE001
                    pass
                raise LlmError(f"HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise LlmError(f"请求失败：{exc}") from exc

            try:
                content = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as exc:
                raise LlmError(f"响应结构不符：{str(data)[:200]}") from exc

            try:
                payload = json.loads(content)
            except json.JSONDecodeError as exc:
                raise LlmError(f"模型输出不是合法 JSON：{content[:200]}") from exc
            if not isinstance(payload, dict):
                raise LlmError("模型输出不是 JSON 对象")
            return payload
        finally:
            self.last_latency_ms = (time.monotonic() - started) * 1000
            self._gate.release()

    def _background_text(self, system: str, data: dict, *, max_tokens: int,
                         timeout_s: float, cancelled=None) -> str | None:
        if (not self.api_key or (cancelled is not None and cancelled())
                or not self._gate.acquire(blocking=False)):
            return None
        try:
            if cancelled is not None and cancelled():
                return None
            body = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
                ],
                "max_tokens": max_tokens,
                "temperature": 0,
                **thinking_params(self.base_url, self.model, "off"),
            }
            headers = {"Content-Type": "application/json",
                       "Authorization": f"Bearer {self.api_key}"}
            if cancelled is None:
                result = _post_json(self._endpoint(), body, headers, timeout_s)
            else:
                result = _post_json(self._endpoint(), body, headers, timeout_s,
                                    cancelled=cancelled)
            text = result["choices"][0]["message"]["content"]
            if isinstance(text, str) and not (cancelled and cancelled()):
                return text.strip() or None
        except (LlmError, OSError, ValueError, TypeError, KeyError, IndexError,
                http_transport.Cancelled):
            return None
        finally:
            self._gate.release()
        return None

    def extract_template(self, question: str, answer: str, ctx: dict,
                         *, cancelled=None) -> dict | None:
        from .ai_learn import validate_template

        raw = self._background_text(
            '把已验收的赛场回答改写成可重算的条件模板。只输出 JSON：'
            '{"params":["字段名"],"rules":[{"when":"true","say":"含 {字段名} 的短句"}]}。'
            'params 与占位符必须来自遥测中的真实字段。不得把本次动态遥测数值硬编码进话术。'
            'when 仅支持 true 或「字段 比较符 数字或字段」右侧可乘一个数字。必须有 true 兜底。',
            {"question": question, "answer": answer, "context": ctx},
            max_tokens=300, timeout_s=self.timeout_s, cancelled=cancelled)
        if raw is None:
            return None
        raw = raw.strip()
        fence = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", raw,
                             flags=re.IGNORECASE | re.DOTALL)
        try:
            template = json.loads(fence[1] if fence else raw)
        except ValueError:
            return None
        return (template if isinstance(template, dict)
                and validate_template(template) is None else None)

    def greet_ready(self, session_type: str, track_name: str,
                    *, cancelled=None) -> str | None:
        return self._background_text(
            "为小小领航员生成一句 8 至 18 字的自然中文就位问候，仅输出正文。"
            "不要给驾驶指令、不要捏造比赛事实、不要使用数字。",
            {"session_type": session_type, "track_name": track_name},
            max_tokens=40, timeout_s=3.0, cancelled=cancelled)

    def race_radio(self, event: str, ctx: dict, *, cancelled=None) -> str | None:
        return self._background_text(
            "你是小小领航员。根据事件和遥测写一句 20 至 38 字的自然中文无线电播报。"
            "半程汇报状态并鼓励，完赛按成绩庆祝或安慰。仅输出正文。"
            "只引用已有数据，数字使用阿拉伯数字，原样引用，不推测、不下达驾驶指令。",
            {"event": event, **ctx}, max_tokens=80, timeout_s=2.5, cancelled=cancelled)

    # ------------------------------------------------------------------
    def _judge_payload(self, question: str, candidates: list) -> dict:
        """意图仲裁请求体：只有候选清单 + 问题，**不含任何遥测数据**。

        刻意不复用 `_payload`：回答模板里带着「引用 lap_last_spoken / 给
        template」这类指令，混进来只会让模型开始写答案。仲裁只做分类，
        system 里把「只输出 intent+confidence、不许回答数据」说死。
        """
        system = (
            "你是意图分类器。只判断用户这句话属于哪个候选意图。"
            '只输出 JSON：{"intent": "候选之一", "confidence": 0.0-1.0}。'
            "只能从候选列表给出的 intent 里选一个；"
            "不要回答遥测数据，不要解释理由，不要输出其它任何文字。"
        )
        user = ("候选意图：\n"
                + json.dumps(candidates, ensure_ascii=False)
                + "\n\n用户问题：" + (question or ""))
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": self.JUDGE_MAX_TOKENS,
            "temperature": 0,
        }

    def judge_intent(self, question: str, candidates: list,
                     timeout_s: float = JUDGE_TIMEOUT_DEFAULT) -> dict:
        """让模型只从候选意图里选一个（v1.5.5 意图仲裁）。

        契约边界（故意做窄）：
          · 不传遥测上下文，不要求答案，只回 `{"intent", "confidence"}`；
          · 不校验 intent 是否合法——候选白名单由上层（engine）负责，
            这里只保证「拿回来的东西是个 dict」；
          · 单飞闸门只等 50ms：voice 主线不能为了判意图排队，抢不到就
            明确失败，让上层退回本地低置信度处理；
          · 超时 / HTTP 错 / 非法 JSON / 非 dict 一律抛 LlmError。
        """
        if not self.api_key:
            raise LlmError("未配置 api_key")
        # 配置层已限制 0.3–3.0；这里再兜一层硬上限，杜绝 nan/超大值传到 urlopen。
        timeout = const.clamp(timeout_s, const.LLM_DEADLINE_HARD_MAX,
                              "ai.disambiguate.timeout_s")
        timeout = max(0.05, float(timeout))

        acquired = self._gate.acquire(timeout=self.JUDGE_GATE_WAIT_S)
        if not acquired:
            raise LlmError("上一个请求还没结束")
        started = time.monotonic()
        try:
            body = self._judge_payload(question, candidates)
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            }
            try:
                data = _post_json(self._endpoint(), body, headers, timeout)
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:200]
                except Exception:      # noqa: BLE001
                    pass
                raise LlmError(f"HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise LlmError(f"请求失败：{exc}") from exc

            if not isinstance(data, dict):
                raise LlmError(f"响应结构不符：{str(data)[:200]}")
            try:
                content = data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError) as exc:
                raise LlmError(f"响应结构不符：{str(data)[:200]}") from exc
            if not isinstance(content, str):
                raise LlmError(f"响应 content 不是文本：{type(content).__name__}")

            try:
                payload = json.loads(content)
            except json.JSONDecodeError as exc:
                raise LlmError(f"模型输出不是合法 JSON：{content[:200]}") from exc
            if not isinstance(payload, dict):
                raise LlmError("模型输出不是 JSON 对象")
            return payload
        finally:
            self.last_latency_ms = (time.monotonic() - started) * 1000
            self._gate.release()

    # ------------------------------------------------------------------
    def test_connection(self) -> dict:
        """界面「测试连接」：报连通性、往返延迟、是否支持 JSON。

        刻意复用最短请求：它测的是「用户接的这东西到底能不能用」，
        不是模型质量。
        """
        started = time.monotonic()
        try:
            body = {
                "model": self.model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
                "temperature": 0,
            }
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            }
            _post_json(self._endpoint(), body, headers, self.timeout_s)
            return {"ok": True, "latency_ms": round((time.monotonic() - started) * 1000)}
        except Exception as exc:       # noqa: BLE001
            return {"ok": False, "latency_ms": round((time.monotonic() - started) * 1000),
                    "error": str(exc)[:200]}


# ---------------------------------------------------------------- 模型列表（v1.6.0）
# 设置页「拉取模型」：调 OpenAI 兼容的 GET {base}/models。
# 刻意不走 LlmClient：那条链路是比赛问答用的，带熔断/单飞/3 秒硬截止；
# 列模型是配置期操作，可以慢一点，也不该占用/干扰问答预算。
MODELS_TIMEOUT_S = 8.0


def _redact(text: str, secret: str) -> str:
    """把密钥从任何对外文本里抹掉。

    错误信息会拼 HTTP body / 异常文本，服务端有可能回显请求头或 URL。
    宁可把整段替换成 ***，也不赌「它不会回显 key」。
    """
    if not secret:
        return text
    return text.replace(secret, "***")


def _models_url_candidates(base_url: str) -> list[str]:
    """把用户填的 base_url 变成 GET /models 的候选地址（按可能性排序）。

    用户可能填 `https://api.deepseek.com`、`.../v1`、甚至误填完整的
    `.../v1/chat/completions`。先按最可能的形式请求；只有 404 时才换
    `/v1/models` 再试一次——401/403 之类换路径也不会变好。
    """
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return []
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")].rstrip("/")
    if base.endswith("/models"):
        return [base]
    candidates = [base + "/models"]
    if not base.endswith("/v1"):
        candidates.append(base + "/v1/models")
    return candidates


def _get_json(url: str, headers: dict, timeout: float) -> dict:
    """GET 一次并解析 JSON。抽成模块级函数便于测试替换（与 _post_json 同思路）。"""
    try:
        raw_bytes = http_transport.fetch_bytes(
            "GET", url, headers, None, deadline_s=timeout,
            max_bytes=http_transport.DEFAULT_JSON_LIMIT)
    except http_transport.HttpFailure as exc:
        raise LlmError(exc.message) from None
    raw = raw_bytes.decode("utf-8", "replace")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LlmError(f"接口返回的不是合法 JSON：{raw[:160]}") from exc


def _parse_models(payload) -> list[dict]:
    """从各家「模型列表」响应里抽出 [{id, ...}]。

    OpenAI / DeepSeek / 多数兼容服务都是 {"data": [{"id": ...}]}；
    也顺手兼容 {"models": [...]} 与裸 list，避免因为外壳差异误报「不支持」。
    """
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("data")
        if not isinstance(items, list):
            items = payload.get("models")
    else:
        items = None
    if not isinstance(items, list):
        return []
    models: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            model_id = item
        elif isinstance(item, dict):
            model_id = item.get("id") or item.get("name")
        else:
            continue
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        model_id = model_id.strip()
        if model_id in seen:          # 有的服务会把同一模型列两次
            continue
        seen.add(model_id)
        entry: dict = {"id": model_id}
        if isinstance(item, dict):
            owner = item.get("owned_by")
            if isinstance(owner, str) and owner.strip():
                entry["owned_by"] = owner.strip()[:80]
            created = item.get("created")
            if isinstance(created, int) and not isinstance(created, bool):
                entry["created"] = created
        models.append(entry)
    return models


def _http_error_message(exc: urllib.error.HTTPError) -> str:
    """把 HTTP 错误翻译成用户能看懂的中文，并带上该服务的原始片段。"""
    code = exc.code
    hints = {
        401: "API Key 无效或没有权限（HTTP 401），请检查密钥是否正确",
        403: "服务拒绝访问（HTTP 403），请确认 Key 有访问该接口的权限",
        404: "接口不支持模型列表（HTTP 404），可在设置里手动填写模型名",
        405: "接口不支持模型列表（HTTP 405），可在设置里手动填写模型名",
        429: "请求过于频繁（HTTP 429），请稍后再试",
    }
    hint = hints.get(code, f"接口返回错误（HTTP {code}）")
    detail = ""
    try:
        body = exc.read().decode("utf-8", "replace")
        body = " ".join(body.split())
        if body:
            detail = f"；服务返回：{body[:160]}"
    except Exception:      # noqa: BLE001
        detail = ""
    return hint + detail


def list_models(base_url: str, api_key: str,
                timeout: float = MODELS_TIMEOUT_S) -> dict:
    """拉取 OpenAI 兼容的模型列表，永远返回可序列化 dict、永不抛异常。

    成功：{"ok": True, "models": [{"id": "...", ...}, ...]}
    失败：{"ok": False, "error": "中文可读原因"}

    安全边界：返回体与错误信息里都不能出现 api_key（内部再脱敏一次）。
    """
    base = (base_url or "").strip()
    key = (api_key or "").strip()
    if not base:
        return {"ok": False,
                "error": "未配置接口地址（base_url），请先填写并保存接口地址"}
    if any(char in base for char in ("\n", "\r", " ")):
        return {"ok": False, "error": "接口地址包含空白字符，请检查"}
    if not key:
        return {"ok": False,
                "error": "未配置 API Key，请先填写并保存密钥"}
    if any(char in key for char in ("\n", "\r")):
        return {"ok": False, "error": "API Key 含非法字符，请重新填写"}
    candidates = _models_url_candidates(base)
    if not candidates:
        return {"ok": False,
                "error": "接口地址无效，例如 https://api.deepseek.com/v1"}
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {key}",
    }
    last_http_error = ""
    for index, url in enumerate(candidates):
        try:
            payload = _get_json(url, headers, timeout)
        except urllib.error.HTTPError as exc:
            message = _http_error_message(exc)
            # 只有 404/405（路径不对）值得换 /v1 形式再试；其他 4xx 换路径无益
            if exc.code in (404, 405) and index + 1 < len(candidates):
                last_http_error = message
                continue
            return {"ok": False, "error": _redact(message, key)}
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError):
                return {"ok": False,
                        "error": f"连接超时（{timeout:.0f} 秒），请检查接口地址和网络"}
            return {"ok": False,
                    "error": _redact(f"无法连接接口：{reason}", key)}
        except TimeoutError:
            return {"ok": False,
                    "error": f"连接超时（{timeout:.0f} 秒），请检查接口地址和网络"}
        except LlmError as exc:
            return {"ok": False, "error": _redact(str(exc), key)}
        except Exception as exc:       # noqa: BLE001
            return {"ok": False,
                    "error": _redact(f"拉取模型失败：{exc}", key)}
        models = _parse_models(payload)
        if not models:
            return {"ok": False,
                    "error": "接口没有返回模型列表（该服务可能不支持 /models），"
                             "可在设置里手动填写模型名"}
        return {"ok": True, "models": models}
    return {"ok": False,
            "error": _redact(last_http_error or "接口不支持模型列表，"
                             "可在设置里手动填写模型名", key)}
