"""只检查本批新增答复，避免把未覆盖的遥测值塞入原有缺值路径。"""
import re
from dataclasses import replace

import pytest

from src import qa_budget, qa_pace, qa_session, qa_vehicle
from src.qa_wording import enrich
from src.telemetry import FLAG_BITS
from tools.catalog_bench import sample


ENTRIES = {entry.key: entry
           for module in (qa_session, qa_vehicle, qa_budget, qa_pace)
           for entry in module.ENTRIES}


def _new(key):
    entry = ENTRIES[key]
    return enrich(entry).templates(True)[len(entry.templates(True)):]


def _render(key, snapshot):
    value = ENTRIES[key].read(snapshot)
    assert value is not None, key
    answers = []
    for line in _new(key):
        assert line.count("{v}") == 1
        text = line.format(v=value)
        assert value in text and text.endswith("。")
        assert not re.search(r"[{}|]|，，|，。|。。|None|度度|档档|秒秒|圈圈|升升|%%|次次|公里每小时公里", text), text
        answers.append(text)
    assert len(answers) == len(set(answers)) >= 15
    return answers


def test_append_only_and_unique_even_without_punctuation():
    def spoken(text):
        return re.sub(r"\W+", "", text)

    old = {spoken(t) for e in ENTRIES.values() for t in e.templates(True)}
    new = set()
    for entry in ENTRIES.values():
        expanded = enrich(entry)
        assert replace(expanded, replies=entry.replies) == entry
        assert expanded.replies.startswith(entry.replies + "|")
        assert expanded.read is entry.read
        assert enrich(expanded) is expanded
        extra = _new(entry.key)
        assert 15 <= len(extra) <= 18, entry.key
        for line in extra:
            assert spoken(line) not in old | new, (entry.key, line)
            new.add(spoken(line))
    other = replace(ENTRIES["session_lap"], key="other")
    assert enrich(other) is other


def test_all_complete_readings():
    frame = sample()
    for key in ENTRIES:
        _render(key, frame)


@pytest.mark.parametrize("on", [False, True])
def test_switches_and_unlimited_values(on):
    frame = replace(
        sample(), session_flags=0, declared_wet=on, driver_setup_modified=on,
        on_pit_road=on, in_pit_stall=on, pitstop_active=on, pits_open=on,
        pit_sv_flags=0x7f if on else 0, fast_repairs_available=255 if on else 0,
        session_laps_unlimited=on, total_laps=None if on else 19, gear=-1 if on else 0,
    )
    for key in ("session_declared_wet", "session_wetness", "session_weather", "session_total_laps",
                "session_halfway", "car_setup_modified", "car_gear", "car_pits_open", "car_pit_road",
                "car_pit_stall", "car_service_active", "car_tyre_choice", "car_fast_count",
                "car_fuel_checked", "car_fuel_choice", "car_fast_checked", "car_tearoff_checked"):
        for text in _render(key, frame):
            assert not re.search("还剩不限|还有不限|不限次数次|不不在|目前当前|当前当前", text), text
            if key == "car_fuel_choice" and not on:
                assert "升" not in text
    for flag in ("yellow", "caution", "blue", "green", "red", "white", "checkered", "debris"):
        flags = replace(frame, session_flags=FLAG_BITS[flag] if on else 0)
        _render("session_flags", flags)
        assert ENTRIES["session_" + flag].read(flags) == ("已显示" if on else "未显示")
        _render("session_" + flag, flags)


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_neighbors_ties_temperature_and_fuel(offset):
    frame = sample()
    classes, best, last = list(frame.car_classes), list(frame.car_best_laps), list(frame.car_last_laps)
    for index in (frame.gap_ahead_idx, frame.gap_behind_idx):
        classes[index] = classes[frame.car_idx] + int(offset != 0)
        best[index] = frame.lap_best + offset
        last[index] = best[index] + abs(offset)
    history = list(frame.recent_race_pace_laps)
    history[-1] = (*history[-1][:2], history[-2][2] + offset / 10)
    frame = replace(frame, car_classes=classes, car_best_laps=best, car_last_laps=last,
                    gap_ahead_trend=offset, gap_behind_trend=offset, track_temp=frame.air_temp + offset,
                    recent_race_pace_laps=tuple(history), fuel_level=1 if offset < 0 else 30)
    _render("session_temp_diff", frame)
    _render("pace_burn_delta", frame)
    for key in ("plan_need", "plan_margin", "plan_budget"):
        for text in _render(key, frame):
            assert ("再留半圈" if key == "plan_budget" else "预计") in text
    for side, direction in (("ahead", "前"), ("behind", "后")):
        for metric in ("best_delta", "last_vs_best", "gap_rate", "same_class"):
            key = f"pace_{side}_{metric}"
            for text in _render(key, frame):
                assert direction in text
                if metric == "best_delta":
                    assert ("慢了" if offset > 0 else "快了" if offset < 0 else "用时相同") in text
                    assert "你" in text
                elif metric == "last_vs_best":
                    assert "你" not in text and "圈" in text
                elif metric == "gap_rate":
                    assert "估" in text and "几秒" in text
                else:
                    assert ("不同组" if offset else "和你同组") in text


def test_tyre_history_always_identifies_pit_reading_even_for_ties():
    frame = sample()
    frame = replace(frame, tyre_history={k: dict(row, wear=.85, temp=80) for k, row in frame.tyre_history.items()})
    for key in ("tyre_wear", "tyre_temp", "tyre_hottest", "tyre_worst", "tyre_spread"):
        for text in _render("car_" + key, frame):
            assert "进站" in text and ("上次" in text or "最近" in text)
            if key in ("tyre_temp", "tyre_hottest", "tyre_spread"):
                assert "平均" in text
            if key in ("tyre_wear", "tyre_worst"):
                assert "余量" in text or "剩余比例" in text
