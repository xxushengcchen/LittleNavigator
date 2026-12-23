"""本车的只读问答。只解释遥测已有的量，不发送进站指令，不推测操控建议。"""
from __future__ import annotations

import math
import re

from .car_control import FLAG_FR, FLAG_FUEL, FLAG_TYRES, FLAG_WS
from .numbers import seconds_to_spoken
from .qa_spec import Entry
from .telemetry import Snapshot


_WHEELS = {"LF": "左前", "RF": "右前", "LR": "左后", "RR": "右后"}


def _within(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _decimal(value, places=1):
    return f"{value:.{places}f}".rstrip("0").rstrip(".") if places else str(round(value))


def _quantity(field, low, high, unit, places=1):
    def read(s):
        value = getattr(s, field)
        if _within(value, low, high):
            return _decimal(value, places) + unit
        return None
    return read


def _switch(field, yes, no):
    def read(s):
        value = getattr(s, field)
        return yes if value is True else no if value is False else None
    return read


def _gear(s):
    if type(s.gear) is not int or not -1 <= s.gear <= 12:
        return None
    return {-1: "倒档", 0: "空档"}.get(s.gear, f"{s.gear}档")


def _level(field):
    # 有些车以浮点数传递整数档位。档位 0 的含义因车而异，不推断系统开关。
    def read(s):
        value = getattr(s, field)
        if _within(value, 0, 99) and int(value) == value:
            return f"{int(value)}档"
        return None
    return read


def _repair_time(field):
    def read(s):
        seconds = getattr(s, field)
        if not _within(seconds, 0, 86400):
            return None
        # 未归零的倒计时不能播成 0 秒；计时为零也不承诺可以出站。
        return seconds_to_spoken(math.ceil(seconds), 0)
    return read


def _fast_count(s):
    n = s.fast_repairs_available
    # FastRepairAvailable 的变量说明明确将 255 定义为不限次数。
    if type(n) is int and n == 255:
        return "不限次数"
    return f"{n}次" if type(n) is int and 0 <= n < 100 else None


def _service_flags(s):
    bits = s.pit_sv_flags
    return bits if type(bits) is int and 0 <= bits <= 0x7f else None


def _checked(flag):
    def read(s):
        bits = _service_flags(s)
        if bits is None:
            return None
        return "已勾选" if bits & flag else "未勾选"
    return read


def _fuel_choice(s):
    # 未勾选时，PitSvFuel 仍可能保留之前的数值。不能把它报成预选加油量。
    bits = _service_flags(s)
    if bits is None:
        return None
    if not bits & FLAG_FUEL:
        return "未勾选加油"
    value = s.pit_sv_fuel
    if _within(value, 0, 500):
        return f"勾选了加油，预选{_decimal(value, 2)}升"
    return None


def _tyre_choice(s):
    bits = _service_flags(s)
    if bits is None:
        return None
    names = [name for w, name in _WHEELS.items() if bits & FLAG_TYRES[w]]
    if not names:
        return "没有勾选换胎"
    return "四条胎都已勾选" if len(names) == 4 else "勾选了" + "、".join(names) + "胎"


def _wing(s):
    # 只使用明确的后翼字段；未标注单位的数值按设定值原样读，不能猜成角度。
    setup = s.car_setup
    raw = setup.get("Chassis.Rear.WingAngle") if isinstance(setup, dict) else None
    if type(raw) not in (int, float, str):
        return None
    match = re.fullmatch(r"\s*(-?\d{1,3}(?:\.\d{1,2})?)\s*(°|deg|degrees?)?\s*", str(raw), re.I)
    if not match:
        return None
    return match[1] + ("度" if match[2] else "")


def _antiroll(s):
    setup = s.car_setup
    if not isinstance(setup, dict):
        return None
    front = setup.get("Chassis.Front.ArbSetting")
    rear = setup.get("Chassis.Rear.ArbSetting")
    if all(type(v) in (int, str) and re.fullmatch("[0-9]{1,2}", str(v)) for v in (front, rear)):
        return f"前轴{front}，后轴{rear}"
    return None


def _pressure(s):
    values = s.tyre_cold_pressure
    if not isinstance(values, dict) or not all(_within(values.get(w), 20, 500) for w in _WHEELS):
        return None
    if values["LF"] == values["RF"] and values["LR"] == values["RR"]:
        return f"前轮{_decimal(values['LF'])}千帕，后轮{_decimal(values['LR'])}千帕"
    return "，".join(name + _decimal(values[w]) + "千帕" for w, name in _WHEELS.items())


def _history(s: Snapshot, field: str) -> dict[str, float] | None:
    # DerivedTracker 可能按轮位保留不同次进站的检测值，不能跨次拼接。
    history = s.tyre_history
    if not isinstance(history, dict) or not _within(s.session_time, 0, 1e9):
        return None
    result = {}
    timestamp = None
    for wheel, name in _WHEELS.items():
        row = history.get(wheel)
        if not isinstance(row, dict):
            return None
        stamp, wear, value = row.get("session_time"), row.get("wear"), row.get(field)
        if not _within(stamp, 0, s.session_time) or (timestamp is not None and stamp != timestamp):
            return None
        # SDK 在未检测前会给默认的 100% 胎面。与采集层使用相同的过滤条件。
        if not _within(wear, 0, 1) or wear == 1:
            return None
        if field == "temp" and (not _within(value, 0, 250) or value in (0, 250)):
            return None
        timestamp = stamp
        result[name] = value
    return result


def _tyres(field, mode="all"):
    def read(s):
        values = _history(s, field)
        if values is None:
            return None
        if mode == "spread":
            return _decimal(max(values.values()) - min(values.values())) + "度"
        if field == "wear":
            # 这是三点中最低的剩余比例，不是已磨掉的比例。
            formatted = {k: _decimal(v * 100) + "%" for k, v in values.items()}
        else:
            formatted = {k: _decimal(v) + "度" for k, v in values.items()}
        if mode == "all":
            return "，".join(k + v for k, v in formatted.items())
        target = min(values.values()) if field == "wear" else max(values.values())
        names = [k for k, v in values.items() if v == target]
        return "、".join(names) + "胎，" + formatted[names[0]]
    return read


def _gauge(name, alias):
    return (f"{name}是{{v}}。|{alias}读数为{{v}}。|现在的{name}是{{v}}。|"
            f"仪表显示，{alias}{{v}}。|目前{name}{{v}}。|读到的{alias}是{{v}}。|"
            f"这辆车的{name}是{{v}}。|{alias}目前为{{v}}。|"
            f"{name}，{{v}}。|从车上读到的{alias}是{{v}}。")


def _setting(name, alias):
    return (f"{name}是{{v}}。|{alias}目前为{{v}}。|{name}现在是{{v}}。|"
            f"当前的{alias}是{{v}}。|{name}这一项是{{v}}。|{alias}显示为{{v}}。|"
            f"这辆车的{name}是{{v}}。|读到的{alias}是{{v}}。|"
            f"{name}，{{v}}。|确认一下，{alias}是{{v}}。")


def _timer(name, alias):
    return (f"{name}还剩{{v}}。|{alias}倒计时，{{v}}。|{name}剩余时间是{{v}}。|"
            f"现在{alias}还剩{{v}}。|{name}计时显示，剩{{v}}。|{alias}剩下{{v}}。|"
            f"目前{name}还有{{v}}。|{alias}计时器上还剩{{v}}。|"
            f"{name}剩{{v}}。|还剩{{v}}，这是{alias}的倒计时。")


def _service(name, alias):
    return (f"进站服务里，{name}{{v}}。|{alias}这一项{{v}}。|{name}目前{{v}}。|"
            f"黑框显示，{alias}{{v}}。|进站预选里，{name}{{v}}。|{alias}选项{{v}}。|"
            f"当前的{name}服务{{v}}。|{alias}在服务清单里{{v}}。|"
            f"{name}{{v}}。|刚读到的{alias}状态是{{v}}。")


def _inspection(name, alias):
    # 每一种播报都保留检测来源，不将历史数据当作当前在跑轮胎的状态。
    return (f"上次进站检测，{name}是{{v}}。|进站记录里，{alias}是{{v}}。|"
            f"最近一次检测的{name}是{{v}}。|上次进站测到的{alias}是{{v}}。|"
            f"按进站检测记录，{name}是{{v}}。|上次检测显示，{alias}是{{v}}。|"
            f"最近的进站读数，{name}是{{v}}。|轮胎检测记录显示，{alias}是{{v}}。|"
            f"上次测的{name}是{{v}}。|从进站检测来看，{alias}是{{v}}。")


ENTRIES = (
    Entry("car_speed", "车速", _quantity("speed_kph", 0, 600, "公里每小时"),
          "现在车速多少|我现在开多快|我现在跑多快|时速多少|车速是多少|现在的时速|报个车速|我现在开到多快了|"
          "当前车速|车速表读数|我车速几公里每小时|速度表多少|车子现在跑多快|我现在的车速是多少|时速多少公里",
          _gauge("车速", "时速"), "没读到本车车速。|车速表暂时没有读数。"),
    Entry("car_rpm", "发动机转速", _quantity("rpm", 0, 30000, "转每分钟", 0),
          "转速多少|发动机多少转|引擎多少转了|转速表多少|发动机转速|我现在多少转|引擎转速多少|转速表的读数|"
          "目前每分钟多少转|发动机转速几千转|现在的转速是多少|引擎转速表上是多少|RPM是多少|转速到多少了",
          _gauge("发动机转速", "引擎转速"), "没收到发动机转速。|转速表数据暂时读不到。"),
    Entry("car_gear", "当前档位", _gear,
          "几档了|现在几档|我挂的几档|当前档位|档位是多少|几挡|我在几挡|挂到了几档|现在用的几挡|"
          "车子在什么档位|变速箱现在几档|档位显示多少|我挂的是哪一档|现在是什么挡|我现在用几档",
          "当前是{v}。|现在挂的是{v}。|变速箱在{v}。|档位显示{v}。|你现在用的是{v}。|"
          "车子目前在{v}。|当前档位是{v}。|仪表上是{v}。|你挂的是{v}。|档位，{v}。",
          "当前档位读不到。|没有收到变速箱的档位。"),
    Entry("car_water_temp", "冷却液温度", _quantity("water_temp", 0.1, 200, "度"),
          "水温多少|水温几度了|发动机水温|冷却液几度|水温表读数|水箱温度多少|现在冷却液温度|引擎水温多少|"
          "水温到几度了|冷却水现在多少度|水温表上多少度|发动机冷却液温度是多少|水温呢|冷却液温度读数",
          _gauge("水温", "冷却液温度"), "没有读到水温。|冷却液温度暂时没有数据。"),
    Entry("car_oil_temp", "机油温度", _quantity("oil_temp", 0.1, 250, "度"),
          "油温多少|机油几度|发动机油温|机油温度多少度|机油现在多热|油温表是多少|油温几度了|发动机机油温度|"
          "现在的油温读数|油温表读数|引擎油温多少|机油温度到几度了|油温呢|机油温度报一下",
          _gauge("机油温度", "发动机油温"), "没收到机油温度。|油温表数据暂时读不到。"),
    Entry("car_voltage", "车载电压", _quantity("voltage", 0.1, 100, "伏"),
          "电压多少|电瓶电压多少伏|车上电压|电瓶现在几伏|现在电压多少伏|电压表读数|车载电压是多少|"
          "电压表现在几伏|车子的供电电压|电瓶多少伏|仪表上的电压|供电是多少伏|电瓶电压报一下|电压呢",
          _gauge("车载电压", "电瓶电压"), "没有收到车载电压。|电压表暂时没有读数。"),
    Entry("car_brake_bias", "制动平衡", _quantity("brake_bias", 1, 99.99, "%", 2),
          "刹车平衡多少|制动平衡|前刹车比例多少|刹车比多少|制动力分配百分之几|刹车偏置是多少|制动偏压多少|"
          "现在的刹车比例|前轮制动力占多少|刹车平衡百分比|前刹占比多少|刹车偏压报一下|制动比例是多少|BB多少",
          _setting("刹车平衡", "制动平衡"), "没有刹车平衡的读数。|这辆车暂时读不到制动平衡。"),
    Entry("car_abs", "防抱死档位", _level("abs_level"),
          "ABS几档|防抱死几档|ABS级别是多少|防抱死系统的档位|我的ABS是多少|防抱死现在是几级|"
          "ABS档位|防抱死等级多少|ABS在第几挡|ABS的数值|刹车防抱死几挡|防抱死在哪档|ABS几级了|ABS现在多少",
          _setting("防抱死档位", "防抱死系统的档位"), "没读到防抱死的档位。|暂时没有防抱死档位数据。"),
    Entry("car_tc", "牵引力控制档位", _level("tc_level"),
          "TC几档|牵引力控制多少|牵引力几档|TC几级|牵引力控制的档位|牵引力控制级别是多少|TC档位|"
          "现在用的几档TC|TC的数值|TC现在多少|牵引力控制是几挡|牵引力控制在第几级|TC是多少档|TC到几档了",
          _setting("牵引力控制档位", "牵引力控制"), "读不到牵引力控制档位。|暂时没有牵引力控制的档位数据。"),
    Entry("car_setup_modified", "调校修改标记",
          _switch("driver_setup_modified", "已修改", "未修改"),
          "调校改过吗|调教有改动吗|这套调校修改了吗|当前调校是否改过|调校文件改过没有|调校有修改记录吗|"
          "我的调教动过吗|调校显示已修改吗|这套调教有改过吗|调校的修改标记是什么|车辆调校有没有变动|调校文件修改了吗",
          "调校标记为{v}。|当前调校显示{v}。|这套调校的状态是{v}。|调校文件标记为{v}。|"
          "游戏显示，调校{v}。|本车调校状态为{v}。|调校修改标记显示{v}。|当前这套调校标记为{v}。|"
          "你的调校显示为{v}。|调校状态，{v}。",
          "没有读到调校的修改标记。|暂时无法确认这套调校是否改过。"),
    Entry("car_wing", "调校后翼设定值", _wing,
          "后翼设定值是多少|尾翼角度的设定值是多少|调校里后翼是多少|后翼数值多少|调教里的尾翼数值是多少|"
          "尾翼设定值是多少|调校里的后翼角度数值是多少|后翼设定读数多少|调校单上尾翼是多少|赛车后翼的设定值是多少|"
          "尾翼这一项多少|调校里后翼设的是多少",
          _setting("调校里的后翼设定值", "调校单上的尾翼数值"),
          "这套调校没有可读的后翼数值。|没读到明确的后翼设定值。"),
    Entry("car_antiroll", "调校前后防倾杆", _antiroll,
          "前后防倾杆多少|防倾杆的数值是多少|调校里前后防倾杆是多少|前后防滚杆分别是多少|防倾杆前后各多少|"
          "防倾杆的前后设定值是多少|前后防倾杆各是几档呢|调教里的防滚杆是多少|前后防倾杆读数是多少|"
          "防倾杆这两项是多少|前后防滚杆的数值|前后轴防倾杆分别多少",
          _setting("调校里的防倾杆数值", "调校单上的防滚杆设定"),
          "前后防倾杆数据不全。|调校里没读到两根防倾杆的设定值。"),

    Entry("car_pits_open", "维修区是否开放", _switch("pits_open", "开放", "关闭"),
          "维修区现在开放吗|维修区开了吗|进站通道开放了吗|维修区是开着的吗|维修区是否开放|维修区开没开|"
          "维修区现在开着还是关着|维修区的开放状态|维修通道是开放的吗|维修区入口开了吗|维修区关闭了吗|维修区现在开着吗",
          "维修区目前{v}。|现在维修区{v}。|进站通道状态为{v}。|维修区显示{v}。|"
          "游戏显示维修区{v}。|维修区的当前状态是{v}。|目前进站通道{v}。|维修区状态为{v}。|"
          "维修区{v}。|进站通道现在是{v}状态。",
          "暂时无法确认维修区是否开放。|没读到维修区的开放状态。"),
    Entry("car_pit_road", "本车是否在维修区通道", _switch("on_pit_road", "在维修区通道内", "不在维修区通道内"),
          "我在维修区通道里吗|我在维修区吗|我现在进维修区了吗|我在维修通道内吗|我还在维修区里吗|"
          "我进维修区通道了没有|我现在在维修区里吗|本车是否在维修通道|我还在维修通道上吗|我已经进维修区了吗|"
          "车在维修通道里吗|我在不在维修区通道里",
          "你{v}。|本车目前{v}。|现在你{v}。|游戏显示你{v}。|"
          "你这辆车{v}。|你目前{v}。|本车{v}。|按当前读数，你{v}。|"
          "按维修通道的标记，你{v}。|车辆位置显示，你{v}。",
          "暂时确认不了你是否在维修通道。|没收到本车的维修通道位置标记。"),
    Entry("car_pit_stall", "本车是否在维修位", _switch("in_pit_stall", "在维修位上", "不在维修位上"),
          "我到维修位了吗|我在维修位里吗|车在维修位上吗|是不是已经到维修位了|我现在在维修位吗|"
          "我进到自己的维修位了吗|现在车在不在维修位|我到自己的维修格了吗|本车是否在维修位|我在自己的维修格里吗|"
          "我还在维修位上吗|我已经进维修位了吗",
          "你现在{v}。|本车当前{v}。|你这台车{v}。|目前你{v}。|"
          "游戏显示，本车{v}。|现在车子{v}。|按位置标记，你{v}。|本车现在{v}。|"
          "你开的车{v}。|维修位状态显示，你{v}。",
          "暂时确认不了你是否在维修位。|没收到本车的维修位标记。"),
    Entry("car_service_active", "进站服务进行状态", _switch("pitstop_active", "正在进行", "当前未进行"),
          "进站服务在进行吗|现在正在做进站服务吗|进站作业正在进行吗|现在有人在做进站服务吗|进站作业还在进行吗|"
          "服务人员现在在作业吗|进站服务状态|维修位还在作业吗|进站服务进行中吗|进站服务是不是正在进行|"
          "车组还在做进站服务吗|进站作业当前是什么状态",
          "进站服务{v}。|进站作业{v}。|本车的进站服务{v}。|游戏显示，进站服务{v}。|"
          "维修位服务{v}。|你这台车的进站作业{v}。|进站服务状态显示，{v}。|本车进站作业{v}。|"
          "进站作业状态为{v}。|你这边的进站服务{v}。",
          "没收到进站服务的状态。|暂时不能确认进站作业是否在进行。"),
    Entry("car_repair_required", "强制维修剩余时间", _repair_time("repair_required_s"),
          "强制维修还剩多久|必要维修还要多少秒|强制维修时间|必修还要多久|强制修理还剩几秒|必要维修倒计时|"
          "必须修的部分还剩多长时间|强制维修还差多少时间|必修还要几秒|强制维修剩余时间|强修还有多久|必要维修剩几秒",
          _timer("强制维修", "必要维修"),
          "没读到强制维修倒计时。|暂时没有必要维修的剩余时间。"),
    Entry("car_repair_optional", "可选维修剩余时间", _repair_time("repair_optional_s"),
          "可选维修还剩多久|可选维修剩多少秒|选修时间|可选维修要多长时间|非强制维修还剩几秒|可选修理倒计时|"
          "选修还要多久|可选维修时间|可选维修的剩余时间|可选修理还有多久|非必要维修还剩多久|选修还剩几秒",
          _timer("可选维修", "选修"),
          "没读到可选维修倒计时。|暂时没有可选维修的剩余时间。"),
    Entry("car_fast_count", "剩余快修次数", _fast_count,
          "快修还有几次|还剩几次快修|快修次数还有多少|我还有快修吗|快速维修还剩多少次|还剩多少次快速修复|"
          "快修还有没有|快修剩下几次|现在还能用几次快修|我还有几次快速维修|还剩几次快休|快修可用次数是多少|快修是否还有次数",
          "快修还剩{v}。|还能用{v}快修。|剩余快速维修次数为{v}。|可用快修还有{v}。|"
          "你还剩{v}快修。|快速维修剩下{v}。|现在快修剩{v}。|本场可用的快修还剩{v}。|"
          "你还有{v}快速维修。|快修余量，{v}。",
          "没有明确的快修剩余次数。|暂时无法确认还有几次快修。"),
    Entry("car_pit_limit", "维修区限速", _quantity("pit_speed_limit_kph", 1, 300, "公里每小时", 2),
          "维修区限速多少|进站限速|维修通道限速是多少|坑道限速多少|维修区速度上限|进站限速多少公里|"
          "这条赛道进站限速多少|进站的最高时速是多少|维修区限速几公里每小时|维修区限速值|维修通道限速|维修区里限速多少",
          "维修区限速{v}。|进站限速是{v}。|维修通道限速为{v}。|本站维修区限速{v}。|"
          "这里的进站限速是{v}。|维修区的速度上限是{v}。|这条赛道的进站限速为{v}。|维修通道的限速是{v}。|"
          "进站速度上限，{v}。|这条维修通道限速{v}。",
          "没有读到维修区限速，请看游戏提示。|进站限速读数缺失，请以游戏显示为准。"),
    Entry("car_tow", "拖车剩余时间", _repair_time("tow_time_s"),
          "拖车还要多久|拖车剩几秒|拖车倒计时|拖回去还要多少秒|拖车还有多长时间|拖车剩余时间|拖车计时是多少|"
          "拖回维修区还有多久|拖车还有几秒钟|拖车还要等多久|拖车时间还剩多少|拖车倒计时还剩几秒",
          _timer("拖车", "拖车服务"),
          "没有收到拖车倒计时。|暂时读不到剩余拖车时间。"),
    Entry("car_fuel_checked", "进站加油勾选状态", _checked(FLAG_FUEL),
          "进站加油勾上了吗|加油有没有勾选|黑框里的加油勾了吗|加油选项已选中吗|加油这一项有没有选|"
          "加油服务是否已勾选|这次进站勾选加油了吗|加油打勾了吗|进站服务里有加油吗|加油是否选上了|"
          "加油前面有勾吗|加油选项还勾着吗",
          _service("加油", "进站加油"),
          "暂时确认不了加油是否勾选。|没读到加油选项，请看游戏黑框。"),
    Entry("car_fuel_choice", "进站预选加油量", _fuel_choice,
          "进站预选加油量是多少|黑框里加油量多少|进站设置里加油是多少升|加油选项里是多少升|"
          "这次进站预设加油量是多少|黑框里预选加多少升|进站加油预设多少升|补油预选了多少升|"
          "进站预选油量是多少|黑框里填了多少升油|预设的加油量是多少|加油量现在预选了多少",
          "进站服务里{v}。|黑框里{v}。|当前进站设置里{v}。|进站选项显示，{v}。|"
          "加油设置显示，{v}。|这次进站的服务清单里{v}。|进站预选里{v}。|游戏黑框显示，{v}。|"
          "燃油服务设置里{v}。|当前的加油选项，{v}。",
          "没读到完整的加油设置，请看游戏黑框。|暂时无法确认预选加油量。"),
    Entry("car_tyre_choice", "进站换胎勾选轮位", _tyre_choice,
          "换胎选了哪些轮子|勾选了哪些轮胎|换胎勾了吗|黑框里选了几条胎|换胎选项里勾了哪些|进站换胎勾了几条|"
          "这次进站有没有勾换胎|预选了哪些轮胎|进站服务里换胎是否勾选|打勾的是哪些轮胎|换胎有没有全选|换胎选了几条",
          "换胎选项里{v}。|进站换胎设置显示，{v}。|黑框的换胎栏里{v}。|目前的换胎设置里{v}。|"
          "轮胎服务这一栏，{v}。|这次进站的换胎清单里{v}。|换胎预选结果是，{v}。|进站轮胎选项里{v}。|"
          "换胎栏显示，{v}。|刚读到的换胎设置，{v}。",
          "没读到换胎选项，请看游戏黑框。|暂时无法确认选了哪些轮胎。"),
    Entry("car_fast_checked", "进站快修勾选状态", _checked(FLAG_FR),
          "快修勾上了吗|快修选了吗|进站快修有没有选|快速维修打勾了吗|快修选项是否已勾选|快修那栏有勾吗|"
          "这次进站勾快修了吗|快修是否选中|黑框里快修勾了吗|快修还勾着吗|进站服务里勾选快修了吗|快速修复选项勾了吗",
          _service("快修", "快速维修"),
          "快修选项读不到，请看游戏黑框。|暂时无法确认是否勾了快修。"),
    Entry("car_tearoff_checked", "进站撕膜勾选状态", _checked(FLAG_WS),
          "撕膜勾了吗|挡风清洁有没有勾选|撕膜选项是否选中|黑框里选了撕膜吗|清洁挡风勾了吗|撕膜打勾了吗|"
          "进站撕膜有没有选|挡风玻璃清洁那项有勾吗|撕膜这一栏勾上了吗|进站服务里选了撕膜吗|撕磨勾了吗|挡风撕膜还勾着吗",
          _service("撕膜", "清洁挡风玻璃"),
          "没读到撕膜选项，请看游戏黑框。|暂时确认不了是否勾了清洁挡风玻璃。"),

    Entry("car_cold_pressure", "冷胎压力", _pressure,
          "冷胎压多少|四轮冷胎压是多少|冷胎气压|前后轮冷胎压各多少|冷胎压分别几千帕|冷胎压力是多少|"
          "四个轮子的冷胎压多少|冷胎的气压|轮胎冷态压力|前后轴冷态压力|前后冷胎压报一下|冷态胎压读数",
          "冷胎压，{v}。|各轮冷胎压力是{v}。|读到的冷胎压是{v}。|冷胎状态的胎压为{v}。|"
          "本车冷胎压是{v}。|四轮冷态胎压，{v}。|轮胎冷态压力是{v}。|这辆车的冷胎压为{v}。|"
          "前后轮的冷胎压分别是{v}。|冷态胎压读数，{v}。",
          "冷胎压力读数不全，暂时不能报四轮胎压。|没收到完整的冷胎压数据。"),
    Entry("car_tyre_wear", "进站检测胎面剩余", _tyres("wear"),
          "上次进站胎面还剩多少|最近检测轮胎余量是多少|进站测的胎面还剩多少|进站胎耗数据|进站检查轮胎磨损了多少|"
          "轮胎检测还剩百分之多少|上次进站的轮胎磨耗|上次检测胎面剩余比例|进站胎面余量|上次检查每条胎还剩多少|"
          "上次进站测到的胎面余量|最近的轮胎磨损记录",
          _inspection("各轮最低胎面余量", "各胎最薄处的剩余比例"),
          "没有同次进站的完整胎面检测记录。|四轮胎面余量需要同次进站检测。"),
    Entry("car_tyre_temp", "进站检测各轮平均胎温", _tyres("temp"),
          "上次进站胎温多少|进站测的胎温|进站记录里各轮温度|轮胎上次检测多少度|上次测的四轮胎温|"
          "轮胎检测温度分别是多少|上次进站轮胎几度|上次测的每条胎的平均温度|进站时测到的轮胎温度|"
          "进站胎温记录|各轮上次检测的胎温|最近进站测的轮胎温度",
          _inspection("各轮平均胎温", "各胎三点平均温度"),
          "还没有同次进站的四轮胎温记录。|进站检测的胎温数据不完整。"),
    Entry("car_tyre_hottest", "进站检测最高平均胎温", _tyres("temp", "highest"),
          "上次进站哪条胎最热|进站测到的最高胎温|检测时哪条胎最烫|上次轮胎检测哪条温度最高|"
          "进站检查哪个轮子最热|上次检测平均胎温最高的轮子|上次进站最高胎温几度|哪条胎进站时最热|"
          "进站记录里最热的轮胎|进站测的四轮里哪个最热|上次测的最高平均胎温|最近进站检测最热的是哪条胎",
          _inspection("平均胎温最高的", "平均温度最高的轮胎"),
          "进站检测的胎温不全，没法比较哪条最热。|要有同次进站的四轮温度才能比较高低。"),
    Entry("car_tyre_worst", "进站检测胎面余量最少", _tyres("wear", "lowest"),
          "上次进站哪条胎磨损最多|上次测的哪个轮胎剩得最少|进站检查胎耗最大的是哪条|进站测的最薄的轮胎|"
          "上次检测哪条胎磨得最厉害|进站记录里哪条胎余量最低|上次进站胎面最低还剩多少|哪条胎上次进站磨损最大|"
          "上次进站磨得最多的是哪条胎|最近检测胎面余量最低的是哪条|进站检测胎面最少的轮胎|最小胎面余量上次测是多少",
          _inspection("胎面余量最少的", "剩余比例最低的轮胎"),
          "没有同次检测的四轮胎面记录，没法比较磨耗。|各轮余量不全，暂时不能判断哪条磨得最多。"),
    Entry("car_tyre_spread", "进站检测最高与最低胎温差", _tyres("temp", "spread"),
          "上次进站四轮温差多少|进站检测最高和最低胎温差多少|上次测的轮胎温差|进站最热和最冷的胎差几度|"
          "进站记录里四条轮胎最大温差多少|上次检查最高最低胎温差几度|四轮上次检测温差|上次进站的最大胎温差|"
          "上次进站轮胎温差几度|进站测的四轮最大温差|上次测的四条胎温度差多少|上次检测最热和最凉的胎差多少度",
          _inspection("各轮平均胎温最大差值", "最高和最低平均胎温之差"),
          "没有完整的进站检测数据，暂时算不了胎温差。|四轮温差要用同次检测的胎温来算。"),
)
