"""赛况问答只读当前观测，不以天气预报、油量或个人赛道顺序替代缺失值。"""
import pytest

from src.qa_session import ENTRIES
from src.telemetry import FLAG_BITS, SimTelemetry, Snapshot


_READ = {e.key.removeprefix("session_"): e.read for e in ENTRIES}


def read(key, **values):
    return _READ[key](Snapshot(connected=True, **values))


def test_every_session_entry_has_an_answer_and_a_missing_path():
    s = SimTelemetry(session_type="race", session_state=4, total_laps=19,
                     session_time_total_s=1800, track_name="Monza").read()
    blank = Snapshot(connected=True, session_flags_known=False)
    for entry in ENTRIES:
        assert entry.read(blank) is None, entry.key
        value = entry.read(s)
        assert value and all(t.count("{v}") == 1 and value in t.format(v=value)
                             for t in entry.templates(True)), entry.key
        assert all(t and "{" not in t for t in entry.templates(False)), entry.key


@pytest.mark.parametrize(("key", "field"), [
    ("position", "position"), ("class_position", "class_position"), ("field", "field_size"),
    ("kind", "session_type"), ("lap", "lap"), ("completed", "lap_completed"),
    ("time_left", "time_remain_s"), ("duration", "session_time_total_s"),
    ("total_laps", "total_laps"), ("laps_left", "laps_remain"), ("turns", "track_num_turns"),
    ("incidents", "incident_count"), ("air", "air_temp"), ("track_temp", "track_temp"),
    ("humidity", "relative_humidity"), ("rain", "precip"), ("skies", "skies"),
    ("wetness", "track_wetness"), ("wind", "wind_vel"), ("flags", "session_flags"),
])
def test_no_reading_for_non_numeric_values_or_sentinels(key, field):
    for bad in (True, False, None, "2", float("nan"), float("inf"), 10**40, -10**40):
        assert read(key, **{field: bad}) is None, (field, bad)


def test_ranks_do_not_cross_classes_or_infer_from_the_order_of_cars():
    assert read("position", position=7, class_position=2) == "第7名"
    assert read("class_position", class_position=2, position=7) == "第2名"
    assert read("class_position", position=1, class_position=3) is None
    assert read("position", car_idx=2, car_positions=[2, 3, 1]) is None
    assert read("field", field_size=1, position=2) is None
    assert read("field", field_size=8, position=2) == "8辆"
    assert read("incidents", incident_count=0) == "0点"


def test_laps_distinguish_the_open_lap_and_completed_laps():
    assert read("completed", lap_completed=0, lap=1) == "0圈"
    assert read("lap", lap_completed=0, lap=1) == "第1圈"
    assert read("completed", lap_completed=-1) is None
    assert read("lap", lap=0) is None
    assert read("laps_left", source="irsdk", laps_remain=0) is None
    assert read("laps_left", laps_remain=10, total_laps=8) is None
    assert read("laps_left", laps_remain=32767) is None
    assert read("laps_left", laps_remain=8, session_laps_unlimited=True, laps_of_fuel=12) is None
    assert read("laps_left", laps_remain=0, total_laps=15, session_type="race", session_state=3) is None
    assert read("laps_left", laps_remain=3, total_laps=15, session_type="race", session_state=5) is None
    assert read("laps_left", laps_remain=0, total_laps=15, session_type="race", session_state=5) == "0圈"
    assert read("total_laps", session_laps_unlimited=True) == "不限圈数"
    assert read("total_laps", total_laps=10, session_laps_unlimited=True) is None


def test_remaining_is_a_countdown_not_wall_clock_or_an_estimate_of_finish():
    assert read("time_left", time_remain_s=0) == "0秒"
    assert read("time_left", time_remain_s=.03) == "不到1秒"
    assert read("time_left", time_remain_s=3599.8) == "1小时"
    assert read("time_left", time_remain_s=3661) == "1小时1分钟1秒"
    for invalid in (-1, 604800, float("nan")):
        assert read("time_left", time_remain_s=invalid) is None
    assert read("time_left", time_remain_s=1201, session_time_total_s=1200) is None
    assert read("time_left", time_remain_s=50, session_type="race", session_state=6) is None
    assert read("duration", session_time_total_s=0) is None
    assert read("elapsed", session_time=300, session_type="race", session_state=4) is None
    assert read("elapsed", session_time=620.27, session_time_total_s=900,
                time_remain_s=502.1, session_type="race", session_state=4) == "6分钟38秒"


def test_halfway_uses_only_an_explicit_basis_in_an_active_race():
    running = {"session_type": "race", "session_state": 4}
    clock = dict(running, time_remain_s=450, session_time_total_s=900)
    assert read("halfway", **clock) is None
    assert "已到一半" in read("halfway", session_laps_unlimited=True, **clock)
    assert "还没到一半" in read("halfway", total_laps=9, lap_completed=4, **clock)
    assert "已到一半" in read("halfway", total_laps=9, lap_completed=5, **running)
    assert read("halfway", total_laps=9, lap_completed=10, **running) is None
    assert read("halfway", total_laps=9, lap_completed=6, session_type="practice", session_state=4) is None
    assert read("phase", session_type="practice", session_state=4) is None
    assert read("phase", session_type="race", session_state=3) == "编队阶段"
    assert read("track", track_name="  Nürburgring - GP  ") == "Nürburgring - GP"
    assert read("track", track_name="Monza\n未知") is None
    assert read("track", track_name="") is None


def test_weather_reports_measurement_without_inferring_rain_probability_or_track_grip():
    assert read("wind", wind_vel=2.3) == "每秒2.3米"
    assert read("humidity", relative_humidity=.62) == "62%"
    assert read("humidity", relative_humidity=62) is None
    assert read("rain", precip=.00001) == "不到0.1%"
    assert read("rain", precip=1) == "100%"
    assert read("rain", precip=1.2) is None
    assert read("skies", skies=3) == "阴天"
    assert read("skies", skies=4) is None
    assert read("wetness", track_wetness=0) is None
    assert read("wetness", track_wetness=2, declared_wet=True) == "赛会已宣告湿地"
    assert read("wetness", track_wetness=3, declared_wet=False) == "微湿"
    assert read("wetness", track_wetness=5, precip=0) == "湿地"
    assert read("declared_wet", track_wetness=4) is None
    assert read("declared_wet", declared_wet=False) == "未宣布湿地"
    assert read("temp_diff", track_temp=27, air_temp=29.2) == "低2.2度"
    assert read("temp_diff", track_temp=21, air_temp=21) == "基本相同"
    assert read("weather", track_temp=30) is None
    assert read("weather", track_temp=29, air_temp=17) == "气温17度，赛道温度29度"
    assert read("rubber", track_rubber="unknown") is None


def test_flag_absence_requires_a_known_bitmask():
    flags = FLAG_BITS["blue"] | FLAG_BITS["yellow_waving"]
    assert read("flags", session_flags_known=False, session_flags=flags) is None
    assert read("green", session_flags_known=False, session_flags=0) is None
    assert read("green", session_flags=FLAG_BITS["green_held"]) == "未显示"
    assert read("yellow", session_flags=flags) == "已显示"
    assert read("caution", session_flags=flags) == "未显示"
    assert read("yellow", session_flags=FLAG_BITS["caution_waving"]) == "已显示"
    assert read("caution", session_flags=FLAG_BITS["caution_waving"]) == "已显示"
    assert read("flags", session_flags=flags) == "黄旗挥动、蓝旗"
    assert read("flags", session_flags=0x10040000) == "未显示旗号"
    assert read("flags", session_flags=0x00800000) is None
