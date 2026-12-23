"""只读油量计划。沿用原有完赛判断的比赛距离、异常圈与油耗筛选。"""
from __future__ import annotations

import math

from .fuel_qa import RESERVE_LAPS, _remaining_distance, _timed_estimate, _valid
from .qa_spec import Entry
from .telemetry import Snapshot


def _pct(s: Snapshot) -> str | None:
    if _valid(s.fuel_pct, 1):
        if 0 < s.fuel_pct < .001:
            return "不到百分之零点一"
        return f"{round(100 * s.fuel_pct, 1):g}%"


def _hour(s: Snapshot) -> str | None:
    # iRacing 的 FuelUsePerHour 是瞬时质量流量 kg/h。油箱读数为升，不能直接互换。
    v = s.fuel_use_per_hour
    if _valid(v, 2000):
        if 0 < v < .1:
            return "每小时不到 0.1 公斤"
        return f"每小时 {round(v, 1):g} 公斤"


def _plan(s: Snapshot, kind: str) -> str | None:
    # 取最远估计距离；只报规划数值，不会替用户勾选加油。
    if (s.player_in_pits or not s.pace_flags_clear or s.pace_lap_interrupted
            or s.session_type != "race" or s.session_state != 4
            or {"white", "checkered"}.intersection(s.flags)
            or (s.tow_time_s is not None and s.tow_time_s != 0)
            or s.pitstop_active or not _valid(s.fuel_level, 1000)
            or not _valid(s.fuel_per_lap, 20) or not .05 < s.fuel_per_lap < 20):
        return None
    if s.session_laps_unlimited is True:
        if s.total_laps is not None:
            return None
        bounds = _timed_estimate(s)
        if isinstance(bounds, str):
            return None
        distance, burn = bounds.longest, bounds.high_burn
        basis = "按限时赛多算一圈"
    else:
        span = _remaining_distance(s)
        if span is None:
            return None
        distance, burn = span[1], s.fuel_per_lap
        basis = "按剩余整圈" if span[0] != span[1] else "按剩余里程"
    if kind == "budget":
        # 把余量折入要覆盖的圈数，每圈预算向下取整，避免夸大可用量。
        cap = math.floor(s.fuel_level / (distance + RESERVE_LAPS) * 100) / 100
        if cap < .01:
            return basis + "再留半圈，每圈预算不足 0.01 升"
        return f"{basis}再留半圈，每圈预算 {cap:g} 升"
    needed = distance * burn
    if kind == "need":
        return f"{basis}，预计要 {math.ceil(needed * 10) / 10:g} 升油"
    margin = s.fuel_level - needed
    if abs(margin) < .1:
        return basis + "，预计余缺不到 0.1 升"
    if margin < 0:
        return f"{basis}，预计差 {math.ceil(-margin * 10) / 10:g} 升油"
    return f"{basis}，预计剩 {math.floor(margin * 10) / 10:g} 升油"


ENTRIES = (
    Entry("plan_percent", "剩油百分比", _pct,
          "油箱还剩百分之几|剩油占多少比例|燃油百分比是多少|油表还有百分之多少|油箱余量占几成|"
          "油还有几成|油箱还有几成油|油量百分比|还剩多少比例的油|剩油占比多少|油表百分比|油箱百分之几",
          "油箱还剩{v}。|剩余燃油占油箱的{v}。|油表显示还剩{v}。|油量还有{v}。|燃油余量是{v}。|"
          "油表读数是{v}。|当前剩油比例是{v}。|现在油箱里还有{v}。|还剩{v}的油。|车上燃油还剩{v}。",
          "暂时读不到油量百分比。|还没拿到油箱剩余比例。"),
    Entry("plan_hour", "瞬时每小时油耗", _hour,
          "现在一小时烧多少公斤油|油耗每小时多少公斤|当前每小时耗油量|此刻每小时用油几公斤|燃油流量是多少|"
          "瞬时油耗多少|油耗折合每小时多少|现在耗油速率|报一下每小时耗油量|现在每小时烧多少油|即时油耗|瞬时油耗多少公斤每小时",
          "瞬时油耗是{v}。|当前耗油速率是{v}。|此刻油耗折合{v}。|现在的燃油流量是{v}。|瞬时用油量折合{v}。|"
          "当前读数折合{v}。|按这一刻的油耗，折合{v}。|目前的瞬时油耗为{v}。|实时耗油读数是{v}。|现在耗油折合{v}。",
          "没有瞬时油耗读数。|暂时读不到每小时的耗油量。"),
    Entry("plan_need", "跑到终点的需油量", lambda s: _plan(s, "need"),
          "跑到终点得用多少升油|按现在的油耗跑完要几升|还得烧多少油才能完赛|到方格旗还要用多少油|"
          "完赛预计需要几升油|剩下的赛程要烧多少油|从现在到终点要几升油|剩余比赛要耗几升油|完赛需要多少油|"
          "跑到收旗预计用几升|跑完还要烧几升|算算到终点的耗油量",
          "完赛需油量，{v}。|从现在跑到终点，{v}。|剩下的比赛，{v}。|要跑到收旗，{v}。|估算剩余用油，{v}。|"
          "剩余赛程的耗油量，{v}。|跑完这场比赛，{v}。|要撑到终点，{v}。|算到方格旗，{v}。|从这里跑完全程，{v}。",
          "还不能可靠估算完赛需油量，等正常比赛圈的数据。|先确认剩余赛程和正常圈油耗，再算完赛需油量。"),
    Entry("plan_margin", "完赛燃油余缺", lambda s: _plan(s, "margin"),
          "冲线能剩多少油|这箱油到终点会差几升|不补油跑完能剩几升|算算完赛油量余缺|完赛余油大概多少|"
          "按现在的油耗收旗还剩几升|到终点油量有多少富余|完赛差几升油|完赛剩多少升|油量到终点富余几升|"
          "比赛结束还剩多少油|看下剩油离完赛差多少升",
          "完赛时，{v}。|不补油跑到终点，{v}。|算到收旗，{v}。|用现在这箱油跑完全程，{v}。|到比赛结束时，{v}。|"
          "按车上现有油量跑到终点，{v}。|到方格旗时，{v}。|这箱油撑到完赛的余缺，{v}。|跑完剩下的比赛，{v}。|冲线时的油量，{v}。",
          "完赛油量余缺暂时算不准，等正常比赛圈的数据。|等赛程和油耗稳定后，再算完赛余缺。"),
    Entry("plan_budget", "留半圈油的每圈预算", lambda s: _plan(s, "budget"),
          "要完赛每圈油耗得控制在多少|每圈油耗预算是多少|每圈可以烧多少油才能跑完|"
          "想留半圈油每圈能用几升|每圈用油上限多少才能完赛|到终点每圈油量预算|请算每圈目标油耗|"
          "我每圈能分到多少油|每圈油耗最好控制在几升|不补油完赛每圈能烧几升|给我一个完赛油耗目标|每圈节油目标是多少升",
          "以完赛为目标，{v}。|按车上余油分配，{v}。|如果不补油，{v}。|用现有油量跑到终点，{v}。|"
          "这箱油分到每圈，{v}。|算到比赛结束，{v}。|完赛用油计划，{v}。|余下赛程的用油分配，{v}。|"
          "按不进站补油来算，{v}。|从现在到收旗，{v}。",
          "暂时算不准每圈油量预算，等正常比赛圈的数据。|先确认完赛距离和剩余油量，再报每圈预算。"),
)
