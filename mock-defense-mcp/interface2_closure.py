"""接口 2：闭合时间计算结果。

业务契约（见 docs/接口文档.md 第 2 节）：
    入参：timeRanges:     List<Time{startTime, stopTime}>
          sides:          List<String>   属方，枚举 红方 / 蓝方
          equipmentTypes: List<String>   各类型装备名称
          areaNames:      List<String>   区域名称
    出参：{ "code": 200, "data": [ CircleTimeVo{...} ] }

CircleTimeVo：equipmentType / avgClosureTime / maxClosureTime / minClosureTime（单位：分钟）

聚合口径：属方、区域、时间范围**只是筛选条件**，不进入返回结构；
每个装备类型返回一行（传 N 个装备类型 → 返回 N 条，顺序与入参一致）。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import random
from typing import Any

import mock_data

logger = logging.getLogger("mock-defense-mcp")
TIME_FMT = "%Y-%m-%d %H:%M:%S"
SIDES = ("红方", "蓝方")

# 区域名称清单（业务方暂定，后续可继续追加）；为空元组时表示不校验
AREA_NAMES: tuple[str, ...] = ("南部方向", "中部方向", "北部方向")

# 各装备类型的基础闭合时间（分钟，模拟基准值）
BASE_MINUTES: dict[str, float] = {
    "预警机": 6.8,
    "防空导弹": 8.5,
    "歼击机": 12.4,
    "电子战飞机": 14.2,
    "水面舰艇": 16.5,
    "无人机": 19.3,
    "轰炸机": 26.7,
    "潜艇": 32.4,
}
DEFAULT_MINUTES = 15.0

# 属方对闭合时间的影响系数（红方略快，蓝方略慢，仅用于制造差异）
SIDE_FACTOR = {"红方": 0.94, "蓝方": 1.06}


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


def _seed(*parts: Any) -> random.Random:
    raw = "|".join(str(p) for p in parts)
    return random.Random(int(hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16], 16))


def _area_factor(area: str) -> float:
    """区域影响系数：同一区域稳定，不同区域不同（0.85 ~ 1.15）。"""
    return _seed("area", area).uniform(0.85, 1.15)


def _clean_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def _reject(reason: str) -> dict[str, Any]:
    """统一 400：业务返回体只有 code/data，因此把原因写日志，便于排查。"""
    logger.warning("closure_time 400: %s", reason)
    return {"code": 400, "data": None}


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

    # 属方枚举校验
    invalid_sides = [s for s in sides if s not in SIDES]
    if invalid_sides:
        return _reject(f"非法属方 {invalid_sides}，允许值 {list(SIDES)}")

    # 区域枚举校验（清单为空时跳过）
    if AREA_NAMES:
        invalid_areas = [a for a in areas if a not in AREA_NAMES]
        if invalid_areas:
            return _reject(f"非法区域 {invalid_areas}，允许值 {list(AREA_NAMES)}")

    side_factor = sum(SIDE_FACTOR[s] for s in sides) / len(sides)
    area_factor = sum(_area_factor(a) for a in areas) / len(areas)

    data = []
    for equipment in equipment_types:
        row = _closure_of(equipment, side_factor, area_factor, parsed_ranges)
        data.append(row)
    return {"code": 200, "data": data}


def _closure_of(
    equipment: str,
    side_factor: float,
    area_factor: float,
    ranges: list[tuple[dt.datetime, dt.datetime]],
) -> dict[str, Any]:
    key = mock_data.normalize_equipment(equipment)
    base = BASE_MINUTES.get(key or "", DEFAULT_MINUTES)

    # 时间范围跨度也参与：窗口越长，覆盖的样本越全，均值略收敛
    span_hours = sum((stop - start).total_seconds() for start, stop in ranges) / 3600
    span_factor = min(1.12, max(0.92, 0.92 + span_hours / 240))

    rng = _seed("closure-v1", equipment, side_factor, round(area_factor, 6), round(span_hours, 3))
    avg = base * side_factor * area_factor * span_factor * rng.uniform(0.94, 1.06)
    low_ratio = rng.uniform(0.62, 0.78)
    high_ratio = rng.uniform(1.25, 1.55)

    return {
        "equipmentType": equipment,
        "avgClosureTime": round(avg, 1),
        "maxClosureTime": round(avg * high_ratio, 1),
        "minClosureTime": round(avg * low_ratio, 1),
    }
