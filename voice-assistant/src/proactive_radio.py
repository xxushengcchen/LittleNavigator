"""比赛事件判定与后台无线电。遥测采样不执行网络或音频 I/O。"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import random
import re
import threading
import time

from .answer_checks import run_all
from .llm_engine import thinking_provider
from .race_context import _now_layer
from .telemetry import FLAG_BITS, Snapshot


_GREET = {
    "practice": "练习赛开始，小小领航员已就位。",
    "qualify": "排位赛无线电正常，小小领航员已就位。",
    "race": "小小领航员已就位，发车稳住节奏！",
}

_PHRASES = {
    "ahead_pulling_away": (
        "前车又拉开{change}秒，目前差{gap}秒。",
        "前车这圈快了些，差距多了{change}秒，现在{gap}秒。",
        "前面的车把差距扩大了{change}秒，现在差{gap}秒。",
        "跟前车的差距到了{gap}秒，这圈又被拉了{change}秒。",
    ),
    "behind_closing": (
        "后车追近{change}秒，现在离你{gap}秒。",
        "留意后车，这圈追了{change}秒，差距{gap}秒。",
        "后车这圈快了{change}秒，现在差{gap}秒。",
        "身后的车差{gap}秒，这圈收近了{change}秒。",
    ),
    "halfway": (
        "赛程过半，{status}。节奏稳住，继续加油！",
        "已经跑过一半，{status}。保持专注，我们继续！",
        "半程到了，{status}。稳住节奏，后半程加油！",
        "比赛过半，{status}。一步一步来，继续跑好每一圈！",
    ),
    "win": (
        "方格旗！{result}，冠军到手，太棒了！",
        "漂亮！{result}，冠军属于你，这场跑得真棒！",
        "冲线！{result}，冠军拿下，今天跑得漂亮！",
        "恭喜夺冠！{result}，好一场比赛！",
    ),
    "podium": (
        "方格旗！{result}，站上领奖台了，跑得漂亮！",
        "冲线了，{result}！恭喜拿下领奖台！",
        "领奖台到手，{result}，这一场干得漂亮！",
        "比赛结束，{result}，恭喜你站上领奖台！",
    ),
    "solid": (
        "方格旗，{result}，这场节奏跑得很扎实。",
        "冲线了，{result}。这一场有值得带走的进步。",
        "这场跑完了，{result}，稳住节奏就是收获。",
        "方格旗，{result}。好好记下今天做对的地方。",
    ),
    "encourage": (
        "方格旗，{result}。这一场不容易，下场再来。",
        "比赛结束，{result}。先缓一缓，下场我们再努力。",
        "到终点了，{result}。辛苦了，下场还有机会。",
        "冲线了，{result}。挺过这场就好，下次再来。",
    ),
}


@dataclass(frozen=True)
class RadioEvent:
    kind: str
    snap: Snapshot
    tier: str = ""
    change: float = 0.
    gap: float = 0.
    start_position: int | None = None
    start_class_position: int | None = None

    @property
    def can_wait(self) -> bool:
        return self.kind in {"ready", "halfway", "checkered_flag"}


def _positive_int(value) -> bool:
    return type(value) is int and value > 0


def _finish_tier(s: Snapshot, start_position, start_class_position) -> str:
    by_class = _positive_int(s.class_position)
    pos = s.class_position if by_class else s.position
    start = start_class_position if by_class else start_position
    if _positive_int(pos):
        if pos == 1:
            return "win"
        if pos <= 3:
            return "podium"
        gained = start - pos if _positive_int(start) else 0
        large_field = _positive_int(s.field_size) and s.field_size >= 8
        difficult = (s.incident_count is not None and s.incident_count >= 12
                     or gained <= -3 or (large_field and pos > s.field_size * .75))
        if not difficult and (pos <= 5 or gained >= 3):
            return "solid"
    return "encourage"


class RaceEvents:
    """在连续快照中找跨线、趋势和赛节事件。只由观察线程调用。"""

    def __init__(self):
        self.session_id = None
        self.ready_since = None
        self.once = set()
        self.lap = None
        self.in_pit_lap = False
        self.start_position = None
        self.start_class_position = None
        self.gaps = {}
        self.last_call = {}
        self.close_warned = False
        self.state = None
        self.checkered = False

    def _reset(self, session_id):
        self.session_id = session_id
        self.ready_since = None
        self.lap = None
        self.in_pit_lap = False
        self.start_position = None
        self.start_class_position = None
        self.gaps.clear()
        self.last_call.clear()
        self.close_warned = False
        self.state = None
        self.checkered = False

    def _once(self, kind, snap, **kwargs) -> RadioEvent | None:
        key = (snap.session_id, kind)
        if key in self.once:
            return None
        self.once.add(key)
        return RadioEvent(kind, snap, **kwargs)

    def update(self, s: Snapshot, now: float, busy: bool) -> list[RadioEvent]:
        if not s.connected or s.session_id is None:
            self.ready_since = None
            self.gaps.clear()
            self.lap = None
            self.state = None
            self.checkered = False
            self.in_pit_lap = False
            return []
        if s.session_id != self.session_id:
            self._reset(s.session_id)
        events = []
        ready = (s.session_type in _GREET and s.in_garage is False
                 and (s.is_on_track is True or s.on_track_player is True))
        if ready:
            if self.ready_since is None:
                self.ready_since = now
            if not busy and now - self.ready_since >= 1.0:
                event = self._once("ready", s)
                if event:
                    events.append(event)
        else:
            self.ready_since = None

        if s.session_type != "race":
            return events
        lap = s.lap_completed
        previous_lap, self.lap = self.lap, lap
        crossed = (type(lap) is int and type(previous_lap) is int
                   and lap > previous_lap)
        post_pit = s.on_pit_road is True or s.in_pit_stall is True or s.in_garage is True
        self.in_pit_lap |= post_pit
        pit_lap = self.in_pit_lap
        if crossed:
            self.in_pit_lap = post_pit
        if post_pit or lap is None or (previous_lap is not None and lap < previous_lap):
            self.gaps.clear()

        # 起步阶段只采一次有效名次。赛中重连不能拿当前位置冒充起步。
        if s.session_flags & FLAG_BITS["green"] and lap == 0:
            if self.start_position is None and _positive_int(s.position):
                self.start_position = s.position
            if self.start_class_position is None and _positive_int(s.class_position):
                self.start_class_position = s.class_position

        prior_state, self.state = self.state, s.session_state
        was_checkered, self.checkered = self.checkered, bool(s.session_flags & FLAG_BITS["checkered"])
        if self.checkered:
            entered_finished = (prior_state is not None and s.session_state == 5
                                and (prior_state != 5 or not was_checkered))
            if crossed or entered_finished:
                event = self._once("checkered_flag", s,
                                   tier=_finish_tier(s, self.start_position, self.start_class_position),
                                   start_position=self.start_position,
                                   start_class_position=self.start_class_position)
                if event:
                    events.append(event)
            return events

        if crossed:
            if self._halfway(s):
                event = self._once("halfway", s)
                if event:
                    events.append(event)
            if not pit_lap and lap == previous_lap + 1:
                for side in ("ahead", "behind"):
                    event = self._gap_event(side, s, now, busy)
                    if event:
                        events.append(event)
            else:
                self.gaps.clear()
        return events

    @staticmethod
    def _halfway(s: Snapshot) -> bool:
        if s.total_laps is not None:
            return (s.total_laps >= 4 and s.lap_completed is not None
                    and s.lap_completed * 2 >= s.total_laps)
        total, remaining = s.session_time_total_s, s.time_remain_s
        return (total is not None and total >= 300 and remaining is not None
                and 0 <= remaining <= total / 2)

    def _gap_event(self, side: str, s: Snapshot, now: float, busy: bool) -> RadioEvent | None:
        ahead = side == "ahead"
        kind = "ahead_pulling_away" if ahead else "behind_closing"
        gap = getattr(s, f"gap_{side}_s")
        car = getattr(s, f"gap_{side}_idx")
        prior = self.gaps.pop(side, None)
        if gap is None or not math.isfinite(gap) or gap <= 0:
            return None
        change, consecutive, close = 0., 0, False
        if prior is not None and prior[0] == car:
            change = round((gap - prior[1]) * (1 if ahead else -1), 3)
            consecutive = prior[2] + 1 if change >= .35 else 0
            close = not ahead and prior[1] > 1.0 and .5 <= gap <= 1.0 and change > 0
        self.gaps[side] = (car, gap, consecutive)
        if busy:
            return None
        low, high = (.8, 5.) if ahead else (.5, 4.)
        last_lap, last_time = self.last_call.get(kind, (-math.inf, -math.inf))
        cooled = s.lap_completed - last_lap >= 4 and now - last_time >= 180
        if not ((cooled and consecutive >= 2 and low <= gap <= high)
                or (close and not self.close_warned)):
            return None
        self.last_call[kind] = (s.lap_completed, now)
        self.close_warned |= close
        return RadioEvent(kind, s, change=round(change, 2), gap=round(gap, 2))


class ProactiveRadio:
    """从采样器读快照，串行生成和派发。前台持有独立的抢占租约。"""

    def __init__(self, assistant):
        self.asst = assistant
        self._events = RaceEvents()
        self._condition = threading.Condition()
        self._closed = threading.Event()
        self._queue = deque()
        self._foreground = 0
        self._active = None
        self._last_phrase = {}
        self._warmup = None
        self._watcher = threading.Thread(target=self._watch, name="radio-events", daemon=True)
        self._worker = threading.Thread(target=self._work, name="proactive-radio", daemon=True)
        self._watcher.start()
        self._worker.start()

    def enter_foreground(self):
        with self._condition:
            self._foreground += 1
            self._queue = deque(item for item in self._queue if item[0].can_wait)
            active = self._active
            interrupt = active is not None and not active.is_set()
            if interrupt:
                active.set()
        if interrupt:
            try:
                self.asst.player.stop()
            except Exception as exc:
                print(f"中断主动播报失败：{type(exc).__name__}", file=self.asst.out)
        return self.leave_foreground

    def leave_foreground(self):
        with self._condition:
            self._foreground -= 1
            self._condition.notify_all()

    def busy(self):
        with self._condition:
            return self._foreground_busy() or self._active is not None

    def foreground_busy(self):
        with self._condition:
            return self._foreground_busy()

    def _foreground_busy(self):
        return (self._foreground > 0 or self.asst.busy
                or self.asst._ai_request_lock.locked()
                or self.asst.player.foreground_streaming)

    def _enabled(self) -> bool:
        cfg = getattr(self.asst, "cfg", {})
        return cfg.get("proactive_radio", {}).get("enabled", True)

    def _watch(self):
        # 单独观察跨线，避免在合成或播前一句时漏掉进站和方格旗。
        was_enabled = True
        while not self._closed.is_set():
            enabled = self._enabled()
            now = time.monotonic()
            with self._condition:
                if enabled:
                    s = self.asst.sampler.read()
                    blocked = self._foreground_busy() or self._active is not None or bool(self._queue)
                    for event in self._events.update(s, now, blocked):
                        self._queue.append((event, now + (8. if event.can_wait else 1.)))
                    if self._queue:
                        self._condition.notify()
                else:
                    if was_enabled:
                        self._events.update(Snapshot(), now, True)
                    self._queue.clear()
                    if self._active is not None:
                        self._active.set()
            was_enabled = enabled
            self._closed.wait(.05)

    def _work(self):
        while not self._closed.is_set():
            with self._condition:
                if not self._queue:
                    self._condition.wait(timeout=.1)
                    continue
                event, expires = self._queue[0]
                now = time.monotonic()
                if now >= expires or not self._enabled():
                    self._queue.popleft()
                    continue
                if self._foreground_busy():
                    if not event.can_wait:
                        self._queue.popleft()
                    else:
                        self._condition.wait(timeout=min(.05, expires - now))
                    continue
                self._queue.popleft()
                self._active = stop = threading.Event()
            try:
                self._broadcast(event, stop)
            except Exception as exc:
                print(f"主动无线电跳过：{type(exc).__name__}", file=self.asst.out)
            finally:
                with self._condition:
                    self._active = None

    def _phrase(self, key, **values):
        options = _PHRASES[key]
        previous = self._last_phrase.get(key)
        phrase = random.choice([option for option in options if option != previous])
        self._last_phrase[key] = phrase
        return phrase.format(**values)

    @staticmethod
    def _ctx(event, snap):
        fields = ("position", "class_position", "field_size", "laps_remain",
                  "time_remain_s", "time_remain_spoken", "fuel_level",
                  "gap_ahead_s", "gap_behind_s", "incident_count")
        values = {key: value for key, value in _now_layer(snap).items() if key in fields}
        values.update({key: value for key, value in (
            ("start_position", event.start_position),
            ("start_class_position", event.start_class_position),
        ) if value is not None})
        return {"now": values}

    def _local_text(self, event, values):
        kind = event.kind
        if kind == "ready":
            return _GREET[event.snap.session_type]
        if kind in {"ahead_pulling_away", "behind_closing"}:
            return self._phrase(kind, change=f"{event.change:g}", gap=f"{event.gap:g}")
        position = values.get("class_position")
        rank = f"组别第{position}名" if _positive_int(position) else None
        if rank is None and _positive_int(values.get("position")):
            rank = f"总排名第{values['position']}名"
        if kind == "checkered_flag":
            return self._phrase(event.tier, result=rank or "已经完赛")
        status = [rank] if rank else []
        if "laps_remain" in values:
            status.append(f"还剩{values['laps_remain']}圈")
        elif values.get("time_remain_spoken"):
            status.append(f"还剩{values['time_remain_spoken']}")
        if "fuel_level" in values:
            status.append(f"还剩{values['fuel_level']:g}升油")
        if not status and "gap_ahead_s" in values:
            status.append(f"前车差{values['gap_ahead_s']:g}秒")
        return self._phrase(kind, status="，".join(status) or "前半程辛苦了")

    def _broadcast(self, event, stop):
        if not self._enabled():
            return
        asst = self.asst
        snap = asst.sampler.read()
        if not snap.connected or snap.session_id != event.snap.session_id:
            return
        ai = asst.ai
        tts = asst.tts
        if tts is None or not tts.supports_streaming or not asst.player.enabled:
            return
        if getattr(tts, "adapter", None) == "local" and not tts.local_status().get("ready"):
            return
        client = getattr(ai, "client", None)
        # 全部主动问答走模型时，保留额度给车手。后台电台仅播本地短语。
        ai_cfg = getattr(asst, "cfg", {}).get("ai", {})
        if ai_cfg.get("enabled") is False or ai_cfg.get("llm_first"):
            client = None
        if client is not None and thinking_provider(client.base_url, client.model) != "deepseek":
            client = None

        def cancelled():
            if (stop.is_set() or self._closed.is_set() or not self._enabled()
                    or ai is not asst.ai or tts is not asst.tts):
                return True
            latest = asst.sampler.read()
            return not latest.connected or latest.session_id != snap.session_id

        facts = event.snap if event.kind == "checkered_flag" else snap
        ctx = self._ctx(event, facts)
        text = None
        # 主动播报只在正常状态使用模型，熔断后的试探保留给车手。
        def can_request():
            return (client is not None and not cancelled() and asst.player.enabled
                    and ai.breaker.state == "closed" and ai.rate_gate.acquire())

        if event.kind == "ready":
            if (tts is not None and tts.supports_streaming and not cancelled()
                    and (self._warmup is None or not self._warmup.is_alive())):
                self._warmup = threading.Thread(target=tts.warmup, name="radio-warmup", daemon=True)
                self._warmup.start()
            if can_request():
                text = client.greet_ready(snap.session_type, snap.track_name or "", cancelled=cancelled)
                if (not text or not 8 <= len(re.findall(r"[\u4e00-\u9fff]", text)) <= 18
                        or not run_all({"answer": text}, {}, "", 24)[0]):
                    text = None
        elif event.kind in {"halfway", "checkered_flag"} and can_request():
            event_name = f"{event.kind}:{event.tier}" if event.tier else event.kind
            text = client.race_radio(event_name, ctx, cancelled=cancelled)
            if (not text or not 20 <= len(text) <= 38
                    or not run_all({"answer": text}, ctx, "", 38)[0]
                    or (event.tier not in {"", "win"} and re.search(r"夺冠|冠军|赢下比赛", text))
                    or (event.tier in {"solid", "encourage"} and "领奖台" in text)):
                text = None
        if cancelled() or tts is None or not tts.supports_streaming or not asst.player.enabled:
            return
        if not text:
            text = self._local_text(event, ctx["now"])
        asst.player.play_stream(tts.synth_stream(text, cancelled=cancelled),
                                cancelled=cancelled, background=True)

    def close(self):
        self._closed.set()
        with self._condition:
            if self._active is not None:
                self._active.set()
            self._condition.notify_all()
        self.asst.player.stop()
        self._watcher.join(timeout=.5)
        self._worker.join(timeout=.5)
