"""文件定位：专题定制模块的查询结果推断与图表模板选择公共函数。

作用：
    1. 把任意 SQL 查询结果（生成 SQL、用户自定义 SQL）推断为板块可用的结果结构；
    2. 按结果形态与显式提示校验并选择图表模板；
    3. 供 topic_api 与 topic_block_detail 共用，避免两处重复实现推断逻辑。
"""
from __future__ import annotations

from typing import Any

TEMPLATES = {"map", "bar", "line", "pie", "table", "metric"}
TITLE_MAX_CHARS = 24
_TITLE_PUNCTUATIONS = "，。；;：:、,. ）)"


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
        return "table" if kind == "status" else "bar"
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


_LNG_COLUMNS = ("lng", "lon", "longitude", "经度")
_LAT_COLUMNS = ("lat", "latitude", "纬度")
_NAME_COLUMNS = ("name", "名称", "aircraft_name", "ship_name", "base_name", "target_name", "radar_name")


def _to_float(value: Any) -> float | None:
    """把结果值转为浮点数，非法或空值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _detect_geo_columns(columns: list[str]) -> tuple[str | None, str | None]:
    """识别结果中的经度列与纬度列。"""
    lower_map = {str(c).strip().lower(): c for c in columns}
    lng_col = next((lower_map[k] for k in _LNG_COLUMNS if k in lower_map), None)
    lat_col = next((lower_map[k] for k in _LAT_COLUMNS if k in lower_map), None)
    return lng_col, lat_col


def _build_geo_result(
    rows: list[dict[str, Any]],
    columns: list[str],
    lng_col: str,
    lat_col: str,
    question: str,
    truncated: bool,
) -> dict[str, Any] | None:
    """把带经纬度列的结果转为地图点位结构（结构归一化，不做聚合）。"""
    lower_map = {str(c).strip().lower(): c for c in columns}
    name_col = next((lower_map[k] for k in _NAME_COLUMNS if k in lower_map), None)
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
        points.append({
            "name": name,
            "lng": lng,
            "lat": lat,
            "props": props,
            "propLabels": {k: k for k in props},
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
    }


def infer_generated_result(
    raw_rows: list[dict[str, Any]],
    template_hint: str | None,
    question: str,
    max_rows: int = 500,
) -> dict[str, Any]:
    """从任意 SQL 结果推断列、数值字段与默认展示模板（含经纬度地图识别）。"""
    rows = [dict(r) for r in (raw_rows or []) if isinstance(r, dict)]
    columns = [str(k) for k in rows[0].keys()] if rows else []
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

    lng_col, lat_col = _detect_geo_columns(columns)
    if lng_col and lat_col:
        geo_result = _build_geo_result(rows, columns, lng_col, lat_col, question, truncated)
        if geo_result is not None:
            return geo_result

    def _is_number(value: Any) -> bool:
        if value is None or isinstance(value, bool):
            return False
        if isinstance(value, (int, float)):
            return True
        try:
            float(str(value))
            return True
        except (TypeError, ValueError):
            return False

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
