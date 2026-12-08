"""接口 1：杀伤链时间详情。

业务契约（见 docs/接口文档.md）：
    入参：equipmentNames: List<String>
          timeRanges:    List<TimeReq{startTime, stopTime}>
    出参：{ "code": 200, "data": [ EventVo{...} ] }

EventVo：time / eventType / content / startLng / startLat / endLng / endLat / equipmentName
事件类型仅三种：侦察事件、打击事件、目标发射导弹。

事件内容采用军语叙事，以「该装备」为被观测/被打击对象：
    侦察事件      —— 「某部队的某平台侦察发现该装备，<探测细节>」
    打击事件      —— 「某部队的某平台发射 N 枚某型导弹打击该装备」
    目标发射导弹  —— 「该装备发射 N 枚某型导弹实施拦截/反击」
"""
from __future__ import annotations

import datetime as dt
import hashlib
import random
from typing import Any

import mock_data

TIME_FMT = "%Y-%m-%d %H:%M:%S"
EVENT_TYPES = ("侦察事件", "打击事件", "目标发射导弹")

# 事件类型的推进顺序（侦察 → 打击 → 目标反击），按此循环，保证链路语义合理
TYPE_SEQUENCE = ("侦察事件", "侦察事件", "打击事件", "打击事件", "目标发射导弹", "侦察事件")

# 侦察方：部队 / 平台 / 探测细节模板
OBSERVERS: list[tuple[str, str, list[str]]] = [
    ("第6预警机团", "KJ-500", ["雷达截获其信号特征", "持续跟踪并上报航迹", "引导歼击机进入拦截阵位"]),
    ("第8电子侦察团", "Y-8DZ", ["电子侦察定位其辐射源", "截获其数据链通信", "记录其雷达工作参数"]),
    ("第5电子战大队", "J-16D", ["电子侦察定位其辐射源", "截获其火控雷达信号", "测向其辐射源方位"]),
    ("第4无人侦察大队", "WZ-7", ["光电跟踪其运动航迹", "抵近侦察获取其部署位置", "连续跟踪其转场动态"]),
    ("第2雷达旅", "远程警戒雷达站", ["雷达截获其信号特征", "稳定跟踪其航迹", "上报其活动空域"]),
]

# 打击方：部队 / 平台 / 武器；按被打击装备的类型挑选匹配的打击力量
STRIKERS_DEFAULT: list[tuple[str, str, str]] = [
    ("第1航空兵旅", "J-20", "PL-15"),
    ("第2航空兵旅", "J-16", "YJ-91"),
    ("第3轰炸机团", "H-6K", "KD-20"),
    ("第4无人机大队", "GJ-2", "空地导弹"),
]
STRIKERS_ANTI_SHIP: list[tuple[str, str, str]] = [
    ("第3轰炸机团", "H-6K", "YJ-12"),
    ("第1驱逐舰支队", "052D", "YJ-18"),
    ("第3潜艇支队", "039C", "鱼雷"),
    ("第2航空兵旅", "J-16", "YJ-83K"),
]
STRIKERS_SEAD: list[tuple[str, str, str]] = [
    ("第5电子战大队", "J-16D", "YJ-91"),
    ("第4无人机大队", "GJ-11", "空地导弹"),
    ("第3轰炸机团", "H-6K", "KD-63"),
]

COUNTER_DETAILS = ["导弹上升段被截获", "弹道稳定，向威胁方向飞行", "发射后实施机动规避", "火控雷达开机照射"]


def _parse_time(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("T", " ")
    for fmt in (TIME_FMT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _fmt_time(value: dt.datetime) -> str:
    return value.strftime(TIME_FMT)


def _seed(*parts: Any) -> random.Random:
    raw = "|".join(str(p) for p in parts)
    return random.Random(int(hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16], 16))


def _base_point(equipment: str) -> tuple[float, float]:
    """按装备名派生稳定的起始坐标（东经 112~124 / 北纬 20~32）。"""
    rng = _seed("geo", equipment)
    return round(rng.uniform(112.0, 124.0), 6), round(rng.uniform(20.0, 32.0), 6)


def _equipment_key(equipment: str) -> str | None:
    return mock_data.normalize_equipment(equipment)


def _profile(equipment: str) -> dict[str, Any]:
    """已知装备类型取画像；未知名称给通用画像（装备名不做受控校验）。"""
    key = _equipment_key(equipment)
    if key:
        return mock_data.EQUIPMENT_PROFILES[key]
    return {"platforms": [equipment], "targets": ["目标"], "weapons": ["制导武器"]}


def _strikers_for(equipment: str) -> list[tuple[str, str, str]]:
    key = _equipment_key(equipment)
    if key in ("水面舰艇", "潜艇"):
        return STRIKERS_ANTI_SHIP
    if key == "防空导弹":
        return STRIKERS_SEAD
    return STRIKERS_DEFAULT


def _weapon(text: str) -> str:
    """导弹类补「导弹」后缀；鱼雷/炸弹/拦截弹等自带「弹」字的原样返回。"""
    if text.endswith(("导弹", "鱼雷", "炸弹", "弹")):
        return text
    return f"{text}导弹"


def handle(arguments: dict[str, Any]) -> dict[str, Any]:
    """工具入口，返回 {code, data}。"""
    names = arguments.get("equipmentNames")
    ranges = arguments.get("timeRanges")

    if not isinstance(names, list) or not [n for n in names if str(n).strip()]:
        return {"code": 400, "data": None}
    if not isinstance(ranges, list) or not ranges:
        return {"code": 400, "data": None}

    parsed_ranges: list[tuple[dt.datetime, dt.datetime]] = []
    for item in ranges:
        if not isinstance(item, dict):
            return {"code": 400, "data": None}
        start = _parse_time(item.get("startTime"))
        stop = _parse_time(item.get("stopTime"))
        if start is None or stop is None or stop <= start:
            return {"code": 400, "data": None}
        parsed_ranges.append((start, stop))

    events: list[dict[str, Any]] = []
    for raw_name in names:
        equipment = str(raw_name).strip()
        if not equipment:
            continue
        for start, stop in parsed_ranges:
            events.extend(_events_of_range(equipment, start, stop))

    events.sort(key=lambda e: e["time"])
    return {"code": 200, "data": events}


def _events_of_range(equipment: str, start: dt.datetime, stop: dt.datetime) -> list[dict[str, Any]]:
    rng = _seed("killchain-v2", equipment, _fmt_time(start), _fmt_time(stop))
    span_seconds = max(60, int((stop - start).total_seconds()))
    count = rng.randint(4, 8)

    step = span_seconds / (count + 1)
    times = [start + dt.timedelta(seconds=step * (i + 1) + rng.uniform(-step * 0.2, step * 0.2))
             for i in range(count)]
    times.sort()

    own_weapons = _profile(equipment)["weapons"] or ["制导武器"]
    strikers = _strikers_for(equipment)
    lng, lat = _base_point(equipment)

    out: list[dict[str, Any]] = []
    for idx, moment in enumerate(times):
        event_type = TYPE_SEQUENCE[idx % len(TYPE_SEQUENCE)]
        start_lng, start_lat = lng, lat
        lng = round(lng + rng.uniform(0.05, 0.35), 6)
        lat = round(lat + rng.uniform(-0.2, 0.25), 6)

        if event_type == "侦察事件":
            unit, platform, details = OBSERVERS[rng.randrange(len(OBSERVERS))]
            content = f"{unit}的{platform}侦察发现该装备，{details[rng.randrange(len(details))]}"
        elif event_type == "打击事件":
            unit, platform, weapon = strikers[rng.randrange(len(strikers))]
            n = rng.randint(1, 4)
            content = f"{unit}的{platform}发射{n}枚{_weapon(weapon)}打击该装备"
        else:  # 目标发射导弹：该装备自身开火
            weapon = own_weapons[rng.randrange(len(own_weapons))]
            n = rng.randint(1, 2)
            detail = COUNTER_DETAILS[rng.randrange(len(COUNTER_DETAILS))]
            if _equipment_key(equipment) == "防空导弹":
                # 防空导弹本身就是拦截，避免「发射拦截弹实施拦截」重复
                content = f"该装备发射{n}枚{_weapon(weapon)}，{detail}"
            else:
                content = f"该装备发射{n}枚{_weapon(weapon)}实施反击，{detail}"

        out.append({
            "time": _fmt_time(moment),
            "eventType": event_type,
            "content": content,
            "startLng": start_lng,
            "startLat": start_lat,
            "endLng": lng,
            "endLat": lat,
            "equipmentName": equipment,
        })
    return out
