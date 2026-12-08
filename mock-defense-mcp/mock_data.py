"""公共画像库：装备类型画像 + 名称归一。

只被 interface1/2/3 引用，不含任何业务接口逻辑。
真实系统接入时，这里可以替换为从装备主数据表读取。
"""
from __future__ import annotations

from typing import Any

# 装备类型画像：典型平台 / 常用武器 / 常打目标
# —— interface1 用它生成事件叙事里的平台、武器、目标
EQUIPMENT_PROFILES: dict[str, dict[str, Any]] = {
    "歼击机": {
        "platforms": ["J-20", "J-16", "J-10C"],
        "weapons": ["PL-15", "PL-10"],
        "targets": ["预警机", "加油机", "歼击机"],
    },
    "轰炸机": {
        "platforms": ["H-6K", "H-6N"],
        "weapons": ["KD-20", "空地-63"],
        "targets": ["机场", "港口", "指挥所"],
    },
    "无人机": {
        "platforms": ["GJ-2", "WZ-7", "GJ-11"],
        "weapons": ["空地导弹", "小型制导炸弹"],
        "targets": ["雷达站", "导弹阵地", "指挥所"],
    },
    "预警机": {
        "platforms": ["KJ-500", "KJ-2000"],
        "weapons": [],
        "targets": ["预警机", "三代机群"],
    },
    "电子战飞机": {
        "platforms": ["J-16D", "Y-9G"],
        "weapons": ["反辐射导弹"],
        "targets": ["雷达站", "防空导弹"],
    },
    "防空导弹": {
        "platforms": ["HQ-9B", "HQ-16", "HQ-17A"],
        "weapons": ["拦截弹"],
        "targets": ["歼击机", "巡航导弹", "无人机"],
    },
    "水面舰艇": {
        "platforms": ["055", "052D", "054A"],
        "weapons": ["HHQ-9", "YJ-18"],
        "targets": ["舰船编队", "港口", "岸基雷达"],
    },
    "潜艇": {
        "platforms": ["039C", "093B"],
        "weapons": ["鱼雷", "潜射导弹"],
        "targets": ["舰船编队", "港口"],
    },
}

# 常见别名 → 标准装备类型，降低调用方对名称的敏感度
EQUIPMENT_ALIASES: dict[str, str] = {
    "战斗机": "歼击机", "歼20": "歼击机", "歼-20": "歼击机", "fighter": "歼击机",
    "轰炸": "轰炸机", "bomber": "轰炸机",
    "uav": "无人机", "drone": "无人机",
    "预警": "预警机", "awacs": "预警机",
    "电子战": "电子战飞机", "干扰机": "电子战飞机",
    "地空导弹": "防空导弹", "防空": "防空导弹", "sam": "防空导弹",
    "舰艇": "水面舰艇", "驱逐舰": "水面舰艇", "护卫舰": "水面舰艇", "ship": "水面舰艇",
    "submarine": "潜艇",
}

SUPPORTED_EQUIPMENT = tuple(EQUIPMENT_PROFILES)


def normalize_equipment(value: str) -> str | None:
    """把任意装备名称归一到标准类型；无法识别返回 None（调用方走通用兜底）。"""
    text = (value or "").strip()
    if not text:
        return None
    if text in EQUIPMENT_PROFILES:
        return text

    low = text.lower()
    for alias, name in EQUIPMENT_ALIASES.items():
        if alias.lower() == low:
            return name
    for name in EQUIPMENT_PROFILES:
        if name in text:
            return name
    for alias, name in EQUIPMENT_ALIASES.items():
        if alias.lower() in low:
            return name
    return None
