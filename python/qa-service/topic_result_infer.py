"""文件定位：专题定制模块的查询结果推断与图表模板选择公共函数。

作用：
    1. 把任意 SQL 查询结果（生成 SQL、用户自定义 SQL）推断为板块可用的结果结构；
    2. 按结果形态与显式提示校验并选择图表模板；
    3. 供 topic_api 与 topic_block_detail 共用，避免两处重复实现推断逻辑。
"""
from __future__ import annotations

import os
import re
from typing import Any

TEMPLATES = {"map", "bar", "line", "pie", "table", "metric"}
TITLE_MAX_CHARS = 24
_TITLE_PUNCTUATIONS = "，。；;：:、,. ）)"
# 地图板块缺经纬度时的统一提示文案，生成/自定义 SQL/刷新三处共用
MAP_DEGRADE_HINT = "结果中未识别到可用的经纬度列，已按表格展示查询明细"
# 普通板块与地图板块的结果行上限，地图需要更多点位但通过聚合/截断提示控制体积
TOPIC_MAX_ROWS = max(1, int(os.getenv("TOPIC_MAX_ROWS", "500") or 500))
TOPIC_MAP_MAX_POINTS = max(1, int(os.getenv("TOPIC_MAP_MAX_POINTS", "2000") or 2000))


def make_result_title(question: str, max_len: int = TITLE_MAX_CHARS) -> str:
    """根据用户问题生成完整自然的卡片标题，避免固定字数截断出现半个括号等残句。"""
    text = str(question or "").strip()
    if not text:
        return "分析结果"
    # 括号内通常是排序/取数等补充说明，优先取括号前的主标题
    for sep in ("（", "("):
        idx = text.find(sep)
        if idx >= 4:
            text = text[:idx].strip()
            break
    text = text.strip().rstrip("，。；;：:、., ")
    if not text:
        return "分析结果"
    if len(text) <= max_len:
        return text
    # 超长时在最大长度内寻找最近的自然断句位置，找不到再补省略号
    for idx in range(max_len, 0, -1):
        if text[idx - 1] in _TITLE_PUNCTUATIONS:
            candidate = text[:idx - 1].rstrip("，。；;：:、., ")
            if candidate:
                return candidate
    return text[:max_len].rstrip() + "…"


def validate_template(template: str, result: dict[str, Any], max_pie: int = 8) -> str:
    """按结果形态校验模板是否可渲染，不可渲染时降级为可用模板。"""
    rows = result.get("rows") or []
    has_geo = bool(result.get("geo_points") or result.get("geo_routes"))
    kind = result.get("result_kind")
    if template == "map":
        if has_geo:
            return "map"
        # 地图目标缺少坐标时统一降级为表格，由调用方附带原因提示，不再静默变成柱状图
        return "table"
    if template == "metric" and len(rows) != 1:
        return "bar"
    if template == "pie" and len(rows) > max_pie:
        return "bar"
    if template == "line" and len(rows) < 2:
        return "bar"
    if not rows and kind not in ("geo", "list"):
        return "text"
    return template


def choose_template(
    result: dict[str, Any],
    explicit_hint: str | None,
    dimension: str,
) -> str:
    """根据结果形态、用户图表提示与分组维度选择最终模板。"""
    has_geo = bool(result.get("geo_points") or result.get("geo_routes"))
    rows = result.get("rows") or []
    kind = result.get("result_kind")
    forced = result.get("forced_template")
    if explicit_hint in TEMPLATES:
        candidate = explicit_hint
    elif has_geo or kind == "geo":
        candidate = "map"
    elif forced:
        candidate = forced
    elif kind == "status":
        candidate = "pie"
    elif dimension == "date":
        candidate = "line"
    elif len(rows) == 1:
        candidate = "metric"
    else:
        candidate = "bar"
    if kind == "status" and candidate == "metric":
        candidate = "pie"
    if kind == "list" and candidate not in ("table", "bar", "line", "pie"):
        candidate = "table"
    # 用户显式要求饼图时尊重用户选择，不因分类数量多而擅自改成柱状图；
    # 自动推断出的饼图仍按 8 个分类上限做可读性保护。
    max_pie = 10000 if (explicit_hint == "pie" and candidate == "pie") else 8
    return validate_template(candidate, result, max_pie)


_LNG_TOKENS = {"lng", "lon", "long", "longitude"}
_LAT_TOKENS = {"lat", "latitude"}
_GEO_TOKENS = _LNG_TOKENS | _LAT_TOKENS
_LNG_WORDS = ("经度",)
_LAT_WORDS = ("纬度",)
_NAME_COLUMNS = ("name", "名称", "aircraft_name", "ship_name", "base_name", "target_name", "radar_name")
_NAME_WORDS = ("city", "城市", "名称", "站点", "name", "地点", "地址")
# 用于多组经纬度消歧的问题关键词
_DEST_HINTS = ("终点", "目的", "收货", "配送", "dest", "receiver", "customer")
_ORIGIN_HINTS = ("起点", "出发", "发货", "origin", "start", "seller")


def _to_float(value: Any) -> float | None:
    """把结果值转为浮点数，非法或空值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _is_number(value: Any) -> bool:
    """判断单个值是否为数值（非布尔）。"""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    try:
        float(str(value))
        return True
    except (TypeError, ValueError):
        return False


def _tokenize_column(name: Any) -> list[str]:
    """把列名拆成小写词元，兼容下划线、连字符与驼峰命名。"""
    raw = str(name or "").strip()
    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw)
    return [t for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", raw.lower()) if t]


_NUMERIC_TYPE_WORDS = ("int", "decimal", "numeric", "float", "double", "number", "real", "bigint", "smallint")


def _is_numeric_type(data_type: Any) -> bool:
    """判断字段数据类型是否属于数值型，用于防止文本说明列被含义词误判为坐标。"""
    low = str(data_type or "").strip().lower()
    if not low:
        return False
    return any(word in low for word in _NUMERIC_TYPE_WORDS)


def _geo_kind(name: Any, meaning: str = "", role: str = "", data_type: str = "") -> str:
    """判断列的地理类型：lng / lat / 空串。

    优先级：注解角色 > 列名分词/中文列名 > 字段含义（仅数值类型列允许按含义兜底）。
    """
    role_low = str(role or "").strip().lower()
    if role_low in _LNG_TOKENS:
        return "lng"
    if role_low in _LAT_TOKENS:
        return "lat"
    tokens = _tokenize_column(name)
    col_text = str(name or "")
    if any(t in _LNG_TOKENS for t in tokens) or any(w in col_text for w in _LNG_WORDS):
        return "lng"
    if any(t in _LAT_TOKENS for t in tokens) or any(w in col_text for w in _LAT_WORDS):
        return "lat"
    if data_type and not _is_numeric_type(data_type):
        return ""
    if any(w in str(meaning or "") for w in _LNG_WORDS):
        return "lng"
    if any(w in str(meaning or "") for w in _LAT_WORDS):
        return "lat"
    return ""


def _prefix_key(name: Any) -> str:
    """提取经纬度列的非地理词元作为配对键，例如 dest_lng -> dest。"""
    cleaned: list[str] = []
    for token in _tokenize_column(name):
        if token in _GEO_TOKENS:
            continue
        for word in ("经度", "纬度"):
            token = token.replace(word, "")
        if token:
            cleaned.append(token)
    return "_".join(cleaned)


def _question_tokens(question: str) -> set[str]:
    """把问题拆成用于匹配的中文二元词与英文词元，支持非固定词表的业务表述。"""
    text = str(question or "").lower()
    tokens: set[str] = set()
    for word in re.findall(r"[a-z0-9_]{2,}", text):
        tokens.add(word)
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for i in range(len(chunk) - 1):
            tokens.add(chunk[i:i + 2])
    return tokens


def _pair_score(
    lng_col: str,
    lat_col: str,
    question: str,
    meanings: dict[str, str],
    order: int,
) -> float:
    """给经纬度候选配对打分：同前缀优先，其次问题与列前缀/字段含义的语义重合度。"""
    lng_key = _prefix_key(lng_col)
    lat_key = _prefix_key(lat_col)
    score = 0.0
    if lng_key == lat_key:
        score += 50.0 if lng_key else 10.0
    elif lng_key and lat_key:
        score -= 5.0
    q = str(question or "").lower()
    text = " ".join([
        lng_key.replace("_", " "), lat_key.replace("_", " "),
        str(meanings.get(lng_col, "")), str(meanings.get(lat_col, "")),
    ]).lower()
    # 固定终点/起点词表加分（保留对常见中英文表述的稳定识别）
    if any(w in q for w in _DEST_HINTS):
        if any(w in text for w in _DEST_HINTS):
            score += 30.0
        elif any(w in text for w in _ORIGIN_HINTS):
            score -= 15.0
    if any(w in q for w in _ORIGIN_HINTS):
        if any(w in text for w in _ORIGIN_HINTS):
            score += 30.0
        elif any(w in text for w in _DEST_HINTS):
            score -= 15.0
    # 通用词元重合度打分：适配收货地/门店/仓库/客户位置等非固定表述
    q_tokens = _question_tokens(question)
    if q_tokens:
        overlap = 0
        for token in q_tokens:
            if len(token) >= 2 and token in text:
                overlap += 1
        score += min(overlap, 6) * 4.0
    for key in (lng_key, lat_key):
        if len(key) >= 2 and key in q:
            score += 20.0
    # 同分时按列出现顺序稳定取先出现的配对
    return score - order * 0.01


def detect_geo_columns(
    columns: list[str],
    column_roles: dict[str, str] | None = None,
    column_meanings: dict[str, str] | None = None,
    question: str = "",
    column_types: dict[str, str] | None = None,
) -> tuple[str | None, str | None]:
    """识别结果中的经度列与纬度列。

    Args:
        columns: 结果列名列表。
        column_roles: 列名到数据集注解角色（lng/lat 等）的映射，优先采用。
        column_meanings: 列名到字段注释/注解/含义文本的映射，用于消歧与兜底。
        question: 用户问题，用于多组经纬度（起点/终点）消歧。
        column_types: 列名到字段数据类型的映射，含义兜底时仅数值类型列生效。
    """
    roles_low = {str(k).strip().lower(): str(v) for k, v in (column_roles or {}).items()}
    types_low = {str(k).strip().lower(): str(v) for k, v in (column_types or {}).items()}
    meanings = column_meanings or {}
    lng_candidates: list[tuple[str, int]] = []
    lat_candidates: list[tuple[str, int]] = []
    for idx, col in enumerate(columns):
        key = str(col).strip().lower()
        role = roles_low.get(key, "")
        data_type = types_low.get(key, "")
        kind = _geo_kind(col, str(meanings.get(col) or ""), role, data_type)
        if kind == "lng":
            lng_candidates.append((col, idx))
        elif kind == "lat":
            lat_candidates.append((col, idx))
    if not lng_candidates or not lat_candidates:
        return None, None
    best: tuple[float, str, str] | None = None
    for lng_col, lng_idx in lng_candidates:
        for lat_col, lat_idx in lat_candidates:
            score = _pair_score(lng_col, lat_col, question, meanings, lng_idx + lat_idx)
            if best is None or score > best[0]:
                best = (score, lng_col, lat_col)
    return (best[1], best[2]) if best else (None, None)


def _pick_name_column(
    columns: list[str],
    rows: list[dict[str, Any]],
    lng_col: str,
    lat_col: str,
    meanings: dict[str, str] | None = None,
) -> str | None:
    """选择点位名称列：优先标准名称列，其次语义含城市/名称的文本列，最后首个非数值文本列。"""
    lower_map = {str(c).strip().lower(): c for c in columns}
    for key in _NAME_COLUMNS:
        if key in lower_map:
            return lower_map[key]
    meanings = meanings or {}
    for col in columns:
        if col in (lng_col, lat_col):
            continue
        text = f"{col} {meanings.get(col, '')}".lower()
        if any(w in text for w in _NAME_WORDS):
            return col
    for col in columns:
        if col in (lng_col, lat_col):
            continue
        vals = [r.get(col) for r in rows[:20] if r.get(col) not in (None, "")]
        if vals and not all(_is_number(v) for v in vals):
            return col
    return None


def build_geo_result(
    rows: list[dict[str, Any]],
    columns: list[str],
    lng_col: str,
    lat_col: str,
    question: str,
    truncated: bool,
    *,
    name_col: str | None = None,
    meanings: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """把带经纬度列的结果转为地图点位结构（结构归一化，不做聚合）。"""
    if name_col is None:
        name_col = _pick_name_column(columns, rows, lng_col, lat_col, meanings)
    points: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        lng = _to_float(row.get(lng_col))
        lat = _to_float(row.get(lat_col))
        if lng is None or lat is None:
            continue
        props = {
            str(c): row.get(c)
            for c in columns
            if c not in (lng_col, lat_col) and row.get(c) not in (None, "")
        }
        name = str(row.get(name_col)) if name_col and row.get(name_col) not in (None, "") else f"点{idx + 1}"
        # 序列化精简：省略与 props 键完全一致的 propLabels，前端已有 cnLabel 兜底
        points.append({
            "name": name,
            "lng": lng,
            "lat": lat,
            "props": props,
            "raw": f"{name} ({lng:.4f}, {lat:.4f})",
        })
    if not points:
        return None
    return {
        "ok": True, "rows": [], "columns": columns,
        "x_field": lng_col, "y_field": lat_col, "unit": "",
        "title": make_result_title(question) if question else "地理分布", "result_kind": "geo",
        "forced_template": "map",
        "geo_points": points, "geo_routes": [], "geo_circles": [],
        "truncated": truncated, "row_count": len(points),
        # 记录识别出的坐标字段，刷新时按保存字段重建点位
        "geo_fields": {"lng": lng_col, "lat": lat_col, "name": name_col or ""},
    }


def infer_generated_result(
    raw_rows: list[dict[str, Any]],
    template_hint: str | None,
    question: str,
    max_rows: int | None = None,
    column_roles: dict[str, str] | None = None,
    column_meanings: dict[str, str] | None = None,
    column_types: dict[str, str] | None = None,
) -> dict[str, Any]:
    """从任意 SQL 结果推断列、数值字段与默认展示模板（含经纬度地图识别）。"""
    rows = [dict(r) for r in (raw_rows or []) if isinstance(r, dict)]
    columns = [str(k) for k in rows[0].keys()] if rows else []
    lng_col, lat_col = detect_geo_columns(
        columns, column_roles, column_meanings, question, column_types,
    )
    # 地图板块点位上限高于普通图表；调用方显式指定 max_rows 时以调用方为准
    if max_rows is None:
        max_rows = TOPIC_MAP_MAX_POINTS if (template_hint == "map" or (lng_col and lat_col)) else TOPIC_MAX_ROWS
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    if not columns or not rows:
        return {
            "ok": True, "rows": [], "columns": columns,
            "x_field": columns[0] if columns else "项目", "y_field": "数值",
            "unit": "", "title": make_result_title(question), "result_kind": "numeric",
            "forced_template": template_hint or "bar",
            "geo_points": [], "geo_routes": [], "geo_circles": [],
            "truncated": False, "row_count": 0,
        }

    if lng_col and lat_col:
        geo_result = build_geo_result(
            rows, columns, lng_col, lat_col, question, truncated,
            meanings=column_meanings,
        )
        if geo_result is not None:
            return geo_result

    numeric_cols = []
    for col in columns:
        vals = [r.get(col) for r in rows[:20] if r.get(col) is not None]
        if vals and all(_is_number(v) for v in vals):
            numeric_cols.append(col)
    if len(columns) == 1 and len(rows) == 1:
        x_field, y_field = columns[0], columns[0]
        forced = "metric"
    elif numeric_cols:
        y_field = numeric_cols[0]
        x_field = next((c for c in columns if c != y_field), y_field)
        if template_hint:
            forced = template_hint
        elif len(columns) >= 5:
            forced = "table"
        elif len(rows) == 1:
            forced = "bar"
        else:
            forced = "bar"
    else:
        x_field = columns[0]
        y_field = columns[1] if len(columns) > 1 else columns[0]
        forced = template_hint or "table"
    title = make_result_title(question)
    return {
        "ok": True,
        "rows": rows,
        "columns": columns,
        "x_field": x_field,
        "y_field": y_field,
        "unit": "",
        "title": title,
        "result_kind": "numeric" if numeric_cols else "list",
        "forced_template": forced,
        "geo_points": [], "geo_routes": [], "geo_circles": [],
        "truncated": truncated,
        "row_count": len(rows),
    }
