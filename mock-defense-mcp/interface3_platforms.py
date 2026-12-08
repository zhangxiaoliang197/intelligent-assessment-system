"""接口 3：目标潜在打击平台。

业务契约（见 docs/接口文档.md 第 3 节）：
    入参：timeRanges / sides / equipmentTypes / areaNames（与接口 2 一致）
    出参：{ "code": 200, "data": [ PlatVo{...} ] }

PlatVo：time / side / platNameCh / lng / lat / strikeRange（km，半径）/ strength（0–100）

口径：按请求条件**筛选**，返回所选装备类型下的**潜在打击平台详情**——
一台平台一条记录（同一装备类型可能多条），按实力值降序。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import random
from typing import Any

import mock_data
from interface2_closure import AREA_NAMES, SIDES, _parse_time, _seed

logger = logging.getLogger("mock-defense-mcp")
TIME_FMT = "%Y-%m-%d %H:%M:%S"

# 各装备类型的平台编成：平台名称 / 打击半径(km) / 实力基准值(0-100)
PLATFORM_SPECS: dict[str, list[tuple[str, float, float]]] = {
    "歼击机": [("歼-20", 320.0, 88.0), ("歼-16", 300.0, 82.0), ("歼-10C", 240.0, 76.0)],
    "轰炸机": [("轰-6K", 450.0, 85.0), ("轰-6N", 520.0, 83.0)],
    "无人机": [("攻击-2", 260.0, 70.0), ("攻击-11", 300.0, 74.0), ("无侦-7", 0.0, 62.0)],
    "预警机": [("空警-500", 0.0, 80.0), ("空警-2000", 0.0, 84.0)],
    "电子战飞机": [("歼-16D", 200.0, 78.0), ("运-9G", 180.0, 72.0)],
    "防空导弹": [("红旗-9B", 200.0, 86.0), ("红旗-16", 70.0, 74.0)],
    "水面舰艇": [("055 型驱逐舰", 300.0, 90.0), ("052D 型驱逐舰", 240.0, 84.0), ("054A 型护卫舰", 160.0, 72.0)],
    "潜艇": [("093B 型核潜艇", 250.0, 82.0), ("039C 型常规潜艇", 180.0, 76.0)],
}

# 未知装备类型的兜底编成
DEFAULT_SPECS: list[tuple[str, float, float]] = [("通用作战平台", 200.0, 65.0)]


def _reject(reason: str) -> dict[str, Any]:
    logger.warning("strike_platforms 400: %s", reason)
    return {"code": 400, "data": None}


def _clean_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def _area_base(area: str) -> tuple[float, float]:
    """按区域名派生稳定的基准坐标。

    基准取在 [113, 123] / [21, 31]，再叠加 ±0.6 / ±0.5 的位置抖动，
    保证最终点位始终落在东亚海域合理范围（东经 112~124 / 北纬 20~32）内。
    """
    rng = _seed("area-base", area)
    return round(rng.uniform(113.0, 123.0), 6), round(rng.uniform(21.0, 31.0), 6)


def handle(arguments: dict[str, Any]) -> dict[str, Any]:
    """工具入口，返回 {code, data}。"""
    raw_ranges = arguments.get("timeRanges")
    sides = _clean_list(arguments.get("sides"))
    equipment_types = _clean_list(arguments.get("equipmentTypes"))
    areas = _clean_list(arguments.get("areaNames"))

    if not isinstance(raw_ranges, list) or not raw_ranges:
        return _reject("timeRanges 缺失或为空")
    if not sides:
        return _reject("sides 缺失或为空")
    if not equipment_types:
        return _reject("equipmentTypes 缺失或为空")
    if not areas:
        return _reject("areaNames 缺失或为空")

    parsed_ranges: list[tuple[dt.datetime, dt.datetime]] = []
    for item in raw_ranges:
        if not isinstance(item, dict):
            return _reject("timeRanges 元素不是对象")
        start = _parse_time(item.get("startTime"))
        stop = _parse_time(item.get("stopTime"))
        if start is None or stop is None:
            return _reject(f"时间无法解析: {item!r}")
        if stop <= start:
            return _reject(f"stopTime 不晚于 startTime: {item!r}")
        parsed_ranges.append((start, stop))

    invalid_sides = [s for s in sides if s not in SIDES]
    if invalid_sides:
        return _reject(f"非法属方 {invalid_sides}，允许值 {list(SIDES)}")

    if AREA_NAMES:
        invalid_areas = [a for a in areas if a not in AREA_NAMES]
        if invalid_areas:
            return _reject(f"非法区域 {invalid_areas}，允许值 {list(AREA_NAMES)}")

    rows: list[dict[str, Any]] = []
    for area in areas:
        base_lng, base_lat = _area_base(area)
        for side in sides:
            for equipment in equipment_types:
                rows.extend(_platforms_of(equipment, side, area, base_lng, base_lat, parsed_ranges))

    # 按实力值降序（Q6 默认口径）
    rows.sort(key=lambda r: r["strength"], reverse=True)
    return {"code": 200, "data": rows}


def _platforms_of(
    equipment: str,
    side: str,
    area: str,
    base_lng: float,
    base_lat: float,
    ranges: list[tuple[dt.datetime, dt.datetime]],
) -> list[dict[str, Any]]:
    key = mock_data.normalize_equipment(equipment)
    specs = PLATFORM_SPECS.get(key or "", DEFAULT_SPECS)

    rng = _seed("platform-v1", equipment, side, area, _time_signature(ranges))
    count = rng.randint(1, min(3, len(specs) + 1))

    out: list[dict[str, Any]] = []
    for idx in range(count):
        name, strike_range, base_strength = specs[idx % len(specs)]
        # 位置：区域基准点附近抖动
        lng = round(base_lng + rng.uniform(-0.6, 0.6), 6)
        lat = round(base_lat + rng.uniform(-0.5, 0.5), 6)
        # 实力值：基准 ± 抖动，限定 0–100
        strength = round(min(100.0, max(0.0, base_strength * rng.uniform(0.88, 1.12))), 1)
        out.append({
            "time": _moment_in(ranges, rng),
            "side": side,
            "platNameCh": name,
            "lng": lng,
            "lat": lat,
            "strikeRange": strike_range,
            "strength": strength,
        })
    return out


def _time_signature(ranges: list[tuple[dt.datetime, dt.datetime]]) -> str:
    return "|".join(f"{s.strftime(TIME_FMT)}~{e.strftime(TIME_FMT)}" for s, e in ranges)


def _moment_in(ranges: list[tuple[dt.datetime, dt.datetime]], rng: random.Random) -> str:
    """在时间范围内取一个确定性的观测时刻。"""
    start, stop = ranges[rng.randrange(len(ranges))]
    span = max(1, int((stop - start).total_seconds()))
    return (start + dt.timedelta(seconds=rng.randint(0, span))).strftime(TIME_FMT)
