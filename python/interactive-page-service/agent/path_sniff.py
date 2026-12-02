"""轨迹几何列嗅探（纯函数，零 IO）。

定位：当数据集没有 ``pathSpec`` 注解、也没有成对坐标列时，按真实取值判断哪一列是
"一行一条轨迹"的几何列（WKT / GeoJSON / JSON 点数组），供 researcher 直接整形为 tracks。

作用：换库后轨迹列命名与键名任意变化时仍能画线；判定只做可解释的结构识别，
多列并列或命中率不足时放弃 —— 宁可空白，也不画错。
"""
import json
import re
from typing import Any, Dict, List, Optional, Tuple

# WKT 线串（LINESTRING / MULTILINESTRING，可带 Z/M/ZM）
_WKT_LINE_RE = re.compile(r"^\s*(LINESTRING|MULTILINESTRING)\s*(ZM|Z|M)?\s*\(", re.IGNORECASE)
# GeoJSON 线类几何
_GEOJSON_TYPES = {"LineString", "MultiLineString", "Feature", "FeatureCollection",
                  "GeometryCollection"}
# 点数组的常见包装键（小写比较）
_WRAPPER_KEYS = ("coordinates", "points", "waypoints", "route", "track", "path",
                 "data", "list", "items")
# 坐标键别名（小写比较）
_LNG_KEYS = {"lng", "lon", "longitude", "long", "x", "经度", "东经"}
_LAT_KEYS = {"lat", "latitude", "y", "纬度", "北纬"}
# 判定阈值
_MIN_RATIO = 0.7
_MIN_SAMPLES = 3
_SAMPLE_SIZE = 50
# 列名线索：多列并列时用于打破平局
_NAME_HINTS = ("track", "route", "path", "line", "geom", "traj", "轨迹", "航线", "路线")


def _lower_map(item: Any) -> Dict[str, Any]:
    """点对象的键名小写视图（换库后键名大小写不可控）。"""
    if not isinstance(item, dict):
        return {}
    return {str(key).lower(): value for key, value in item.items()}


def _is_number(value: Any) -> bool:
    try:
        float(str(value).strip())
        return True
    except (TypeError, ValueError):
        return False


def _looks_like_point(item: Any) -> bool:
    """元素是否像一个点：含经纬度键的对象，或 [lng, lat] 数组。"""
    if isinstance(item, dict):
        keys = _lower_map(item)
        return any(key in keys for key in _LNG_KEYS) and any(key in keys for key in _LAT_KEYS)
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        return _is_number(item[0]) and _is_number(item[1])
    return False


def _detect_point_keys(items: List[Any]) -> Dict[str, str]:
    """从点数组推断经纬度键名；键名不一致或无法推断返回空。"""
    lng_name = lat_name = ""
    for item in items[:5]:
        if not isinstance(item, dict):
            return {}
        keys = _lower_map(item)
        lng = next((key for key in keys if key in _LNG_KEYS), "")
        lat = next((key for key in keys if key in _LAT_KEYS), "")
        if not lng or not lat:
            return {}
        if not lng_name:
            lng_name, lat_name = lng, lat
        elif (lng, lat) != (lng_name, lat_name):
            return {}
    return {"lng": lng_name, "lat": lat_name} if lng_name and lat_name else {}


def classify_path_value(raw: Any) -> Tuple[str, Dict[str, str]]:
    """单个单元格 → (mode, pointKeys)。

    mode ∈ wkt/geojson/json_array；无法识别返回 ("", {})。
    """
    if raw is None:
        return "", {}
    text = str(raw).strip()
    if not text:
        return "", {}
    if _WKT_LINE_RE.match(text):
        return "wkt", {}
    if text[0] not in "[{":
        return "", {}
    try:
        obj = json.loads(text)
    except ValueError:
        return "", {}

    if isinstance(obj, dict):
        if str(obj.get("type") or "") in _GEOJSON_TYPES:
            return "geojson", {}
        low = _lower_map(obj)
        for key in _WRAPPER_KEYS:
            value = low.get(key)
            if isinstance(value, list) and any(_looks_like_point(item) for item in value[:5]):
                return "json_array", _detect_point_keys(value)
        return "", {}

    if isinstance(obj, list):
        if any(_looks_like_point(item) for item in obj[:5]):
            return "json_array", _detect_point_keys(obj)
        return "", {}
    return "", {}


def _name_hint(column: str) -> bool:
    low = str(column or "").lower()
    return any(hint in low for hint in _NAME_HINTS)


def detect_path_spec(rows: List[Dict[str, Any]], columns: List[str],
                     sample_size: int = _SAMPLE_SIZE) -> Optional[Dict[str, Any]]:
    """从真实行推断轨迹几何列，返回 pathSpec 或 None。

    Args:
        rows: 明细行（未截断的原始值；需要保留完整 WKT/JSON）
        columns: 结果集列名
        sample_size: 每列最多检查的非空样本数

    Returns:
        {"mode": ..., "column": ..., "pointKeys": {...}}；无法确定时 None。
    """
    if not rows or not columns:
        return None
    candidates: List[Dict[str, Any]] = []
    for column in columns:
        checked = hit = 0
        modes: List[str] = []
        key_sets: List[Tuple[Tuple[str, str], ...]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw = row.get(column)
            if raw is None or str(raw).strip() == "":
                continue
            checked += 1
            mode, keys = classify_path_value(raw)
            if mode:
                hit += 1
                modes.append(mode)
                key_sets.append(tuple(sorted(keys.items())))
            if checked >= sample_size:
                break
        if hit == 0:
            continue
        ratio = hit / checked
        if checked >= _MIN_SAMPLES and ratio < _MIN_RATIO:
            continue
        if checked < _MIN_SAMPLES and ratio < 1.0:
            continue
        # 一列内模式必须一致，否则说明不是稳定轨迹列（宁可不认）
        if len(set(modes)) != 1:
            continue
        candidates.append({
            "column": column,
            "mode": modes[0],
            "ratio": ratio,
            "hint": _name_hint(column),
            "keys": key_sets,
        })

    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item["ratio"], not item["hint"]))
    if len(candidates) > 1:
        top, second = candidates[0], candidates[1]
        # 命中率与列名线索都并列 → 无法确定，放弃
        if top["ratio"] == second["ratio"] and top["hint"] == second["hint"]:
            return None
    best = candidates[0]
    spec: Dict[str, Any] = {"mode": best["mode"], "column": best["column"]}
    keys = best["keys"][0] if best["keys"] else ()
    if keys and all(item == keys for item in best["keys"]):
        spec["pointKeys"] = dict(keys)
    return spec
