"""文件定位：专题定制模块的查询结果推断与图表模板选择公共函数。

作用：
    1. 把任意 SQL 查询结果（生成 SQL、用户自定义 SQL）推断为板块可用的结果结构；
    2. 按结果形态与显式提示校验并选择图表模板；
    3. 供 topic_api 与 topic_block_detail 共用，避免两处重复实现推断逻辑。
"""
from __future__ import annotations

import logging
import re
from typing import Any

import topic_config

logger = logging.getLogger("topic.result_infer")

TEMPLATES = {
    "map", "bar", "bar_h", "bar_multi", "bar_stack", "combo", "line",
    "pie", "scatter", "table", "metric", "radar", "summary",
}
# 多指标图表模板：分类轴 + 至少两个数值指标列
MULTI_SERIES_TEMPLATES = ("bar_multi", "bar_stack", "combo")
# 本次新增的常用图表模板集合
NEW_CHART_TEMPLATES = {"bar_multi", "bar_stack", "combo", "scatter"}
# 模板中文名：用于降级提示、修订描述，避免向用户暴露内部代码
CHART_TEMPLATE_LABELS = {
    "bar": "柱状图",
    "bar_h": "横向柱状图",
    "bar_multi": "多柱柱状图",
    "bar_stack": "堆叠柱状图",
    "combo": "柱线组合图",
    "line": "折线图",
    "pie": "饼图",
    "scatter": "散点图",
    "table": "表格",
    "metric": "指标卡",
    "radar": "雷达图",
    "map": "地图",
    "summary": "文字总结",
}
# 雷达图维度数量下限与系列数量上限（可配置），防止"两维度雷达"或几十条系列把图挤成不可读
RADAR_MIN_INDICATORS = max(2, int(topic_config.TOPIC_RADAR_MIN_INDICATORS))
RADAR_MAX_SERIES = max(1, int(topic_config.TOPIC_RADAR_MAX_SERIES))
SCATTER_MAX_SERIES = max(2, int(topic_config.TOPIC_SCATTER_MAX_SERIES))
TITLE_MAX_CHARS = topic_config.TOPIC_TITLE_MAX_CHARS
_TITLE_PUNCTUATIONS = "，。；;：:、,. ）)"
# 地图板块缺经纬度时的统一提示文案，生成/自定义 SQL/刷新三处共用
MAP_DEGRADE_HINT = "结果中未识别到可用的经纬度列，已按表格展示查询明细"
# 截断原因常量：前端据此展示明确提示
TRUNCATED_REASON_ROW_LIMIT = "行数上限"
TRUNCATED_REASON_SOURCE = "数据源侧"
TRUNCATED_REASON_PREVIEW = "预览限制"
# 普通板块与地图板块的结果行上限（保留别名兼容旧引用，实际按 topic_config 动态读取）
TOPIC_MAX_ROWS = topic_config.TOPIC_DEFAULT_MAX_ROWS
TOPIC_MAP_MAX_POINTS = topic_config.TOPIC_MAP_MAX_POINTS


def resolve_row_limit(
    template_hint: str | None,
    params: dict[str, Any] | None = None,
    *,
    map_limit: int | None = None,
    normal_limit: int | None = None,
) -> int:
    """统一计算生效行数上限：卡片级 params.max_rows 优先，其次地图/普通默认值。"""
    if isinstance(params, dict):
        raw = params.get("max_rows")
        try:
            value = int(raw) if raw is not None and str(raw).strip() != "" else 0
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    if template_hint == "map":
        limit = map_limit if map_limit is not None else topic_config.TOPIC_MAP_MAX_POINTS
    else:
        limit = normal_limit if normal_limit is not None else topic_config.TOPIC_DEFAULT_MAX_ROWS
    return max(1, int(limit))


def _sample_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按配置抽样判断行；行数不超过阈值时为全量。"""
    limit = max(1, int(topic_config.TOPIC_INFER_SAMPLE_ROWS))
    return rows[:limit]


# 标题中需要剔除的可视化形式词：标题只说明分析主题，不说明展示形式；
# 按长度倒序匹配，避免“横向柱状图”先被“柱状图”拆断留下残词
_VIS_TITLE_WORDS = (
    "多柱柱状图", "多柱柱形图", "多柱形图", "分组柱状图", "分组柱形图", "簇状柱状图", "簇状柱形图",
    "并排柱状图", "多系列柱状图", "多指标柱状图", "多柱图",
    "堆叠柱状图", "堆叠柱形图", "堆积柱状图", "堆积柱形图", "堆叠图", "堆积图",
    "柱线组合图", "柱状折线图", "柱形折线图", "折线柱状图", "折线柱形图", "柱线图", "双轴图", "组合图",
    "横向柱状图", "横向条形图", "水平柱状图", "水平条形图", "竖向柱状图", "竖向条形图",
    "柱状图", "柱形图", "柱型图", "条形图", "柱图",
    "折线图", "曲线图", "趋势图", "面积图", "线形图",
    "饼状图", "饼形图", "环形图", "圆环图", "甜甜圈图", "饼图",
    "雷达图", "散点图", "气泡图", "仪表盘图", "仪表盘", "热力图",
    "数据表", "明细表", "表格", "可视化图表", "可视化", "图表", "图形化",
    "态势图", "地图", "文字总结", "文字汇总", "文字说明", "文字展示",
)
# 展示方式修饰语整体模式：如“用柱状图展示”“以饼图形式呈现”“通过表格查看”
_VIS_TITLE_PHRASE_RE = re.compile(
    r"(?:使用|采用|通过|用|以)(?:"
    + "|".join(sorted(_VIS_TITLE_WORDS, key=len, reverse=True))
    + r")(?:的形式|形式|方式)?(?:展示|呈现|显示|查看|表达|输出|对比)?"
)
_VIS_TITLE_WORD_RE = re.compile("|".join(sorted(_VIS_TITLE_WORDS, key=len, reverse=True)))


def strip_visualization_words(text: str) -> str:
    """剔除标题中的可视化形式词，使标题只保留分析主题。

    例：「各体系毁伤任务完成度柱形图」→「各体系毁伤任务完成度」；
    「统计订单数量，用饼图展示各品类占比」→「统计订单数量，各品类占比」。
    """
    value = str(text or "").strip()
    if not value:
        return ""
    # 先整体移除“用柱状图展示”这类展示方式修饰语，避免只删形式词留下残句
    value = _VIS_TITLE_PHRASE_RE.sub("", value)
    # 再移除标题中间或末尾残留的可视化形式词
    value = _VIS_TITLE_WORD_RE.sub("", value)
    # 清理首尾标点、残留“的”与重复标点
    value = re.sub(r"^[的，。；;：:、,.\s]+", "", value)
    value = re.sub(r"[的，。；;：:、,.\s]+$", "", value)
    value = re.sub(r"的(?=[，。；;：:、,.\s]|$)", "", value)
    value = re.sub(r"([，。；;：:、,.])\1+", r"\1", value)
    # 去掉句首单独的展示动词，如“展示各基地完好率”
    value = re.sub(r"^(?:展示|显示|呈现|查看|输出)", "", value)
    return value.strip()


def make_result_title(question: str, max_len: int | None = None) -> str:
    """根据用户问题生成完整自然的卡片标题，避免固定字数截断出现半个括号等残句。"""
    if max_len is None:
        max_len = int(topic_config.TOPIC_TITLE_MAX_CHARS)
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
    # 标题只保留分析主题，剔除柱形图/饼图/表格/地图等可视化形式词
    text = strip_visualization_words(text)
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


def validate_template(template: str, result: dict[str, Any], max_pie: int | None = None) -> str:
    """按结果形态校验模板是否可渲染，不可渲染时降级为可用模板。"""
    if max_pie is None:
        max_pie = int(topic_config.TOPIC_AUTO_PIE_MAX_SLICES)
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
    if template == "radar":
        # 雷达图需要至少 2 个数值维度且系列数可读，否则降级柱状图
        columns = result.get("columns") or (
            list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []
        )
        if len(_numeric_columns(rows, columns)) < RADAR_MIN_INDICATORS:
            return "bar"
        if len(rows) > RADAR_MAX_SERIES:
            return "bar"
        return "radar"
    if template == "summary":
        # 文字总结：有结果行即可展示；无结果时由下方空结果规则降级为 text，避免空白卡片
        return "summary" if rows else "text"
    if template in MULTI_SERIES_TEMPLATES:
        columns = _resolve_columns(rows, result.get("columns"))
        if not _multi_series_available(rows, columns):
            return "bar"
        return template
    if template == "scatter":
        columns = _resolve_columns(rows, result.get("columns"))
        numeric = _numeric_columns(rows, columns)
        if len(numeric) < 2 or len(rows) < 2:
            return "bar"
        return "scatter"
    if not rows and kind not in ("geo", "list"):
        return "text"
    return template


def choose_template_with_hint(
    result: dict[str, Any],
    explicit_hint: str | None,
    dimension: str,
) -> tuple[str, str]:
    """选择最终模板并返回降级提示；显式饼图分类超上限时降级柱状图并给出提示。"""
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
    if kind == "list" and candidate not in (
        "table", "bar", "bar_h", "bar_multi", "bar_stack", "combo", "line", "pie", "scatter", "summary",
    ):
        candidate = "table"
    # 用户显式要求饼图时允许更多分类；超过显式上限则降级柱状图并提示
    # 自动推断出的饼图仍按自动分类上限做可读性保护。
    hint = ""
    if explicit_hint == "pie" and candidate == "pie":
        max_pie = int(topic_config.TOPIC_EXPLICIT_PIE_MAX_SLICES)
        if len(rows) > max_pie:
            hint = "分类过多，已改用柱状图展示"
            logger.info("显式饼图分类数超过上限已降级柱状图: rows=%s, limit=%s", len(rows), max_pie)
    else:
        max_pie = int(topic_config.TOPIC_AUTO_PIE_MAX_SLICES)
    template = validate_template(candidate, result, max_pie)
    if template != candidate and not hint:
        degrade_hint = new_chart_degrade_hint(candidate, rows, _resolve_columns(rows, result.get("columns")))
        if degrade_hint:
            hint = degrade_hint
    return template, hint


def choose_template(
    result: dict[str, Any],
    explicit_hint: str | None,
    dimension: str,
) -> str:
    """根据结果形态、用户图表提示与分组维度选择最终模板。"""
    return choose_template_with_hint(result, explicit_hint, dimension)[0]


def _numeric_columns(rows: list[dict[str, Any]], columns: list[str]) -> list[str]:
    """按样本行找出全为数值的列。"""
    numeric = []
    sample = _sample_rows(rows)
    for col in columns:
        vals = [r.get(col) for r in sample if r.get(col) is not None]
        if vals and all(_is_number(v) for v in vals):
            numeric.append(col)
    return numeric


def _resolve_columns(rows: list[dict[str, Any]], columns: list[str] | None = None) -> list[str]:
    """解析结果列顺序：优先使用显式 columns，缺失时取首行键顺序。"""
    if columns:
        return [str(c) for c in columns]
    if rows and isinstance(rows[0], dict):
        return [str(k) for k in rows[0].keys()]
    return []


def _multi_series_available(rows: list[dict[str, Any]], columns: list[str]) -> bool:
    """判断结果是否满足多指标图表要求：分类轴之外至少有两个数值指标列。"""
    if not rows:
        return False
    numeric = _numeric_columns(rows, columns)
    text_cols = [c for c in columns if c not in numeric]
    # 有文本分类列时分类轴占用文本列，否则分类轴会占用一个数值列
    need = 2 if text_cols else 3
    return len(numeric) >= need


def new_chart_degrade_hint(
    template: str,
    rows: list[dict[str, Any]],
    columns: list[str],
) -> str:
    """返回新图表模板条件不满足时的中文降级提示；无需提示返回空串。"""
    if template in ("bar_multi", "bar_stack", "combo"):
        label = CHART_TEMPLATE_LABELS.get(template, template)
        return f"{label}至少需要两个数值指标列，已改用柱状图展示"
    if template == "scatter":
        numeric = _numeric_columns(rows, columns)
        if len(numeric) < 2:
            return "散点图需要至少两个数值列（X 轴和 Y 轴），已改用柱状图展示"
        if len(rows) < 2:
            return "散点图至少需要两个数据点，已改用柱状图展示"
    return ""


def _category_field(
    rows: list[dict[str, Any]],
    columns: list[str],
    numeric_cols: list[str],
    preferred: str = "",
) -> str:
    """为新图表挑选分类轴列：优先沿用原配置，其次名称类文本列，再退化为首列。"""
    if preferred and preferred in columns and preferred not in numeric_cols:
        return preferred
    text_cols = [c for c in columns if c not in numeric_cols]
    if text_cols:
        name_like = [
            c for c in text_cols
            if any(t in str(c).lower() for t in ("name", "名称", "地区", "区域", "体系", "部队", "作战区", "基地", "类型", "类别"))
        ]
        return name_like[0] if name_like else text_cols[0]
    if preferred and preferred in columns:
        return preferred
    return columns[0] if columns else ""


def _multi_series_fields(
    rows: list[dict[str, Any]],
    columns: list[str],
    template: str,
    existing_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """推导多柱/堆叠/柱线组合图的分类轴与多指标列配置。"""
    cfg = existing_config or {}
    numeric = _numeric_columns(rows, columns)
    x_field = _category_field(rows, columns, numeric, str(cfg.get("xField") or ""))
    y_fields = [c for c in numeric if c != x_field]
    # 原配置中的指标列仍全部存在时沿用原顺序，避免刷新后图例顺序跳动
    existing_y = [c for c in (cfg.get("yFields") or []) if c in y_fields]
    if len(existing_y) == len(y_fields) and set(existing_y) == set(y_fields):
        y_fields = existing_y
    out: dict[str, Any] = {
        "xField": x_field,
        "yField": y_fields[0] if y_fields else "",
        "yFields": y_fields,
    }
    if template == "combo":
        bar_fields = [c for c in (cfg.get("barFields") or []) if c in y_fields]
        line_fields = [c for c in (cfg.get("lineFields") or []) if c in y_fields and c not in bar_fields]
        if not bar_fields and y_fields:
            bar_fields = [y_fields[0]]
        if not line_fields and len(y_fields) > 1:
            line_fields = [c for c in y_fields if c not in bar_fields]
        out["barFields"] = bar_fields
        out["lineFields"] = line_fields
    return out


def _scatter_fields(
    rows: list[dict[str, Any]],
    columns: list[str],
    existing_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """推导散点图配置：X/Y 数值列、可选分组列与点位名称列。"""
    cfg = existing_config or {}
    numeric = _numeric_columns(rows, columns)
    text_cols = [c for c in columns if c not in numeric]
    x_field = str(cfg.get("xField") or "")
    if x_field not in numeric:
        x_field = numeric[0] if numeric else (columns[0] if columns else "")
    remaining = [c for c in numeric if c != x_field]
    y_field = str(cfg.get("yField") or "")
    if y_field not in remaining:
        y_field = remaining[0] if remaining else ""
    series_field = str(cfg.get("seriesField") or "")
    if series_field not in text_cols:
        series_field = ""
    if not series_field:
        for col in text_cols:
            vals = {
                str(r.get(col)) for r in _sample_rows(rows)
                if r.get(col) not in (None, "")
            }
            if 2 <= len(vals) <= SCATTER_MAX_SERIES and len(vals) < len(rows):
                series_field = col
                break
    name_field = str(cfg.get("nameField") or "")
    if name_field not in text_cols:
        name_field = next((c for c in text_cols if c != series_field), text_cols[0] if text_cols else "")
    return {
        "xField": x_field,
        "yField": y_field,
        "seriesField": series_field,
        "nameField": name_field,
    }


def build_template_config(
    template: str,
    rows: list[dict[str, Any]],
    columns: list[str] | None = None,
    existing_config: dict[str, Any] | None = None,
    *,
    question: str = "",
    unit: str = "",
) -> dict[str, Any]:
    """按图表模板生成统一的 config 字段，供生成、刷新、保存 SQL 与手动切换共用。"""
    cols = _resolve_columns(rows, columns)
    cfg = existing_config or {}
    if template in MULTI_SERIES_TEMPLATES:
        out = _multi_series_fields(rows, cols, template, cfg)
        out["unit"] = unit
        return out
    if template == "scatter":
        out = _scatter_fields(rows, cols, cfg)
        # 散点图 X/Y 可能量纲不同，不统一追加百分比单位，单位由轴名称表达
        out["unit"] = ""
        return out
    # 既有单指标/表格/雷达模板：尽量沿用原配置，缺失时按通用规则补齐
    numeric = _numeric_columns(rows, cols)
    x_field = str(cfg.get("xField") or "")
    if x_field not in cols:
        y_hint = str(cfg.get("yField") or "")
        x_field = _pick_x_field(question, cols, numeric, y_hint) if cols else ""
    y_field = str(cfg.get("yField") or "")
    if y_field not in cols:
        if numeric:
            y_field, _is_rate = _pick_measure_field(question, numeric, None)
        else:
            y_field = cols[1] if len(cols) > 1 else (cols[0] if cols else "")
    return {
        "xField": x_field,
        "yField": y_field,
        "unit": unit if unit != "" else str(cfg.get("unit") or ""),
    }


def _looks_like_rate(text: Any) -> bool:
    """判断列名或字段含义是否属于比率/百分比类指标。"""
    low = str(text or "").lower()
    return any(token in low for token in ("rate", "ratio", "pct", "percent", "占比", "百分比", "率", "完成度"))


def _pick_x_field(
    question: str,
    columns: list[str],
    numeric_cols: list[str],
    y_field: str,
) -> str:
    """挑选图表分类轴列：优先问题点名的名称类文本列，避开类型/状态/编号等辅助列。"""
    candidates = [c for c in columns if c != y_field and c not in numeric_cols]
    if not candidates:
        return next((c for c in columns if c != y_field), y_field)
    type_like = ("类型", "类别", "分类", "状态", "编号", "编码", "id", "code", "type", "status", "category")
    name_like = ("名称", "部队", "体系", "区域", "作战区", "日期", "时间", "任务", "基地", "机型", "name", "date", "time")
    q = str(question or "")

    def _score(col: str) -> tuple[float, int]:
        low = str(col).lower()
        score = 0.0
        if str(col) and str(col) in q:
            score += 10.0
        if any(token in low for token in type_like):
            score -= 5.0
        if any(token in low for token in name_like):
            score += 3.0
        # 同分时保持 SELECT 列顺序
        return score, -candidates.index(col)

    return max(candidates, key=_score)


def _pick_measure_field(
    question: str,
    numeric_cols: list[str],
    meanings: dict[str, str] | None = None,
) -> tuple[str, bool]:
    """挑选图表主指标列：问题问完成度/百分比时优先率类列，否则取首个数值列。"""
    q = str(question or "")
    meanings = meanings or {}
    asks_rate = any(token in q for token in ("完成度", "完成率", "百分比", "占比", "率", "%"))
    if asks_rate:
        for col in numeric_cols:
            if _looks_like_rate(col) or _looks_like_rate(meanings.get(col, "")):
                return col, True
    first = numeric_cols[0]
    return first, _looks_like_rate(first) or _looks_like_rate(meanings.get(first, ""))


def build_radar_data(
    rows: list[dict[str, Any]],
    columns: list[str],
    x_field: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把表格结果映射为雷达图数据：数值列作雷达维度，每一行作一个系列。

    Args:
        rows: 查询结果行。
        columns: 结果列名。
        x_field: 分类列（系列名来源），未指定时自动取首个名称类文本列。

    Returns:
        (indicators, series)；不满足雷达可读性条件时返回 ([], [])。
        indicators 形如 [{"name": 维度列名, "max": 轴上限}]，series 形如 [{"name": 系列名, "values": [...]}]。
    """
    if not rows or not isinstance(rows[0], dict):
        return [], []
    cols = [str(c) for c in columns] if columns else list(rows[0].keys())
    numeric = _numeric_columns(rows, cols)
    if not x_field or x_field not in cols or x_field in numeric:
        text_cols = [c for c in cols if c not in numeric]
        # 优先名称类文本列（如区域名称/体系名称），避免用编号列作为系列名
        name_like = [
            c for c in text_cols
            if any(token in str(c).lower() for token in ("name", "名称", "地区", "区域", "体系", "部队", "作战区"))
        ]
        x_field = name_like[0] if name_like else (text_cols[0] if text_cols else (numeric[0] if numeric else ""))
    dimensions = [c for c in numeric if c != x_field]
    if len(dimensions) < RADAR_MIN_INDICATORS or len(rows) > RADAR_MAX_SERIES:
        return [], []
    series = [
        {
            "name": str(row.get(x_field) or f"系列{idx + 1}"),
            "values": [(_to_float(row.get(c)) or 0) for c in dimensions],
        }
        for idx, row in enumerate(rows)
    ]
    indicators: list[dict[str, Any]] = []
    for idx, dim in enumerate(dimensions):
        max_val = max((values[idx] for values in (item["values"] for item in series)), default=0)
        indicator: dict[str, Any] = {"name": dim}
        if max_val > 0:
            indicator["max"] = round(max_val * 1.15, 2)
        indicators.append(indicator)
    return indicators, series


def _lng_tokens() -> set[str]:
    return {w.lower() for w in topic_config.lexicon_list("geo", "lngTokens")}


def _lat_tokens() -> set[str]:
    return {w.lower() for w in topic_config.lexicon_list("geo", "latTokens")}


def _geo_tokens() -> set[str]:
    return _lng_tokens() | _lat_tokens()


def _lng_words() -> list[str]:
    return topic_config.lexicon_list("geo", "lngWords")


def _lat_words() -> list[str]:
    return topic_config.lexicon_list("geo", "latWords")


def _name_columns() -> list[str]:
    return [w.lower() for w in topic_config.lexicon_list("", "nameColumns")]


def _name_words() -> list[str]:
    return [w.lower() for w in topic_config.lexicon_list("", "nameWords")]


def _dest_hints() -> list[str]:
    return [w.lower() for w in topic_config.lexicon_list("geo", "destHints")]


def _origin_hints() -> list[str]:
    return [w.lower() for w in topic_config.lexicon_list("geo", "originHints")]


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
    lng_tokens = _lng_tokens()
    lat_tokens = _lat_tokens()
    lng_words = _lng_words()
    lat_words = _lat_words()
    role_low = str(role or "").strip().lower()
    if role_low in lng_tokens or role_low == "lng":
        return "lng"
    if role_low in lat_tokens or role_low == "lat":
        return "lat"
    tokens = _tokenize_column(name)
    col_text = str(name or "")
    if any(t in lng_tokens for t in tokens) or any(w in col_text for w in lng_words):
        return "lng"
    if any(t in lat_tokens for t in tokens) or any(w in col_text for w in lat_words):
        return "lat"
    if data_type and not _is_numeric_type(data_type):
        return ""
    if any(w in str(meaning or "") for w in lng_words):
        return "lng"
    if any(w in str(meaning or "") for w in lat_words):
        return "lat"
    return ""


def _prefix_key(name: Any) -> str:
    """提取经纬度列的非地理词元作为配对键，例如 dest_lng -> dest。"""
    geo_tokens = _geo_tokens()
    cleaned: list[str] = []
    for token in _tokenize_column(name):
        if token in geo_tokens:
            continue
        for word in _lng_words() + _lat_words():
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
    # 终点/起点词表加分（来自可配置词表，保留对常见中英文表述的稳定识别）
    dest_hints = _dest_hints()
    origin_hints = _origin_hints()
    if any(w in q for w in dest_hints):
        if any(w in text for w in dest_hints):
            score += 30.0
        elif any(w in text for w in origin_hints):
            score -= 15.0
    if any(w in q for w in origin_hints):
        if any(w in text for w in origin_hints):
            score += 30.0
        elif any(w in text for w in dest_hints):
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
    column_roles: dict[str, str] | None = None,
) -> str | None:
    """选择点位名称列：优先字段角色/标准名称列，其次语义含城市/名称的文本列，最后首个非数值文本列。"""
    roles = {str(k).strip().lower(): str(v or "").strip().lower() for k, v in (column_roles or {}).items()}
    for col in columns:
        if col in (lng_col, lat_col):
            continue
        if roles.get(str(col).strip().lower(), "") in ("name", "label", "title"):
            return col
    lower_map = {str(c).strip().lower(): c for c in columns}
    for key in _name_columns():
        if key in lower_map:
            return lower_map[key]
    meanings = meanings or {}
    name_words = _name_words()
    for col in columns:
        if col in (lng_col, lat_col):
            continue
        text = f"{col} {meanings.get(col, '')}".lower()
        if any(w in text for w in name_words):
            return col
    for col in columns:
        if col in (lng_col, lat_col):
            continue
        vals = [r.get(col) for r in _sample_rows(rows) if r.get(col) not in (None, "")]
        if vals and not all(_is_number(v) for v in vals):
            return col
    return None


# ── 轨迹组装：通用分组键与顺序键识别（词表来自 topic_config / topic_lexicon.json） ──

def _route_lexicon() -> dict[str, Any]:
    """返回轨迹识别所需词表集合，支持通过 topic_lexicon.json 扩展。"""
    return {
        "group_roles": {w.lower() for w in topic_config.lexicon_list("route", "groupRoles")},
        "group_subject_tokens": {w.lower() for w in topic_config.lexicon_list("route", "groupSubjectTokens")},
        "group_subject_words": topic_config.lexicon_list("route", "groupSubjectWords"),
        "group_suffix_tokens": {w.lower() for w in topic_config.lexicon_list("route", "groupSuffixTokens")},
        "group_suffix_words": topic_config.lexicon_list("route", "groupSuffixWords"),
        "seq_first_tokens": {w.lower() for w in topic_config.lexicon_list("route", "seqFirstTokens")},
        "seq_words": topic_config.lexicon_list("route", "seqWords"),
        "time_tokens": {w.lower() for w in topic_config.lexicon_list("route", "timeTokens")},
        "time_words": topic_config.lexicon_list("route", "timeWords"),
    }


def _point_type_rank(value: Any) -> int | None:
    """识别点位类型文本的先后次序：起点/出发类为 0，终点/到达类为 1，其余返回 None。"""
    text = str(value or "").strip().lower()
    if not text:
        return None
    start_words = topic_config.lexicon_list("route", "pointStartWords")
    end_words = topic_config.lexicon_list("route", "pointEndWords")
    if any(word.lower() in text for word in start_words):
        return 0
    if any(word.lower() in text for word in end_words):
        return 1
    return None


def _pick_route_columns(
    columns: list[str],
    rows: list[dict[str, Any]],
    lng_col: str,
    lat_col: str,
    name_col: str | None,
    meanings: dict[str, str] | None,
    column_roles: dict[str, str] | None,
    route_fields: dict[str, str] | None = None,
) -> dict[str, str]:
    """识别结果中的轨迹分组列、顺序序号列、时间列与点类型列，供路线组装使用。

    优先级：调用方保存的 route_fields > 字段注解角色 > 列名/字段含义启发式。
    找不到分组列时返回各键为空，调用方保持纯点位展示。
    """
    roles = {
        str(k).strip().lower(): str(v or "").strip().lower()
        for k, v in (column_roles or {}).items()
    }
    lex = _route_lexicon()
    meanings = meanings or {}
    saved = route_fields or {}
    # 分组列可能是名称列的兜底结果，仅排除经纬度列；序号/时间/类型列还需排除名称列
    excluded = {c for c in (lng_col, lat_col) if c}
    soft_excluded = {c for c in (name_col,) if c}

    def _valid(col: Any) -> str:
        text = str(col or "").strip()
        return text if text and text in columns and text not in excluded else ""

    group_col = _valid(saved.get("group"))
    seq_col = _valid(saved.get("seq"))
    time_col = _valid(saved.get("time"))
    type_col = _valid(saved.get("type"))

    def _col_text(col: str) -> str:
        return f"{col} {meanings.get(col, '')}".lower()

    def _tokens(col: str) -> list[str]:
        return _tokenize_column(col)

    if not group_col:
        # 1. 字段注解明确标注分组角色（含数据集 trackGroupKey 映射的 trackgroup 角色）
        for col in columns:
            if col in excluded:
                continue
            if roles.get(col.strip().lower(), "") in lex["group_roles"]:
                group_col = col
                break
    if not group_col:
        # 2. 列名启发式：轨迹/订单等主题词 + id/no/code 等标识后缀（排除纯主键 id）
        for col in columns:
            if col in excluded:
                continue
            tokens = _tokens(col)
            if not tokens:
                continue
            raw = str(col)
            has_subject = (
                any(t in lex["group_subject_tokens"] for t in tokens)
                or any(w in raw for w in lex["group_subject_words"])
            )
            has_suffix = (
                any(t in lex["group_suffix_tokens"] for t in tokens)
                or any(w in raw for w in lex["group_suffix_words"])
            )
            if has_subject and has_suffix:
                group_col = col
                break
    if not group_col:
        # 3. 字段含义兜底：含义同时包含主题词与编号类描述
        for col in columns:
            if col in excluded:
                continue
            meaning = str(meanings.get(col, "") or "")
            if not meaning:
                continue
            if any(w in meaning for w in lex["group_subject_words"]) and (
                any(w in meaning for w in lex["group_suffix_words"])
                or any(w in meaning.lower() for w in ("id", "编号", "编码"))
            ):
                group_col = col
                break

    if not seq_col:
        for col in columns:
            if col in excluded or col in soft_excluded or col == group_col:
                continue
            tokens = _tokens(col)
            raw = str(col)
            if roles.get(col.strip().lower(), "") == "seq":
                seq_col = col
                break
            if tokens and tokens[0] in lex["seq_first_tokens"]:
                seq_col = col
                break
            if any(w in raw for w in lex["seq_words"]):
                seq_col = col
                break

    if not time_col:
        for col in columns:
            if col in excluded or col in soft_excluded or col in (group_col, seq_col):
                continue
            tokens = _tokens(col)
            raw = str(col)
            if roles.get(col.strip().lower(), "") == "time":
                time_col = col
                break
            if any(t in lex["time_tokens"] for t in tokens) or any(w in raw for w in lex["time_words"]):
                time_col = col
                break

    if not type_col:
        # 从样本值识别起终点类型列（抽样行数按配置，行数少时即全量）
        sample = _sample_rows(rows)
        for col in columns:
            if col in excluded or col in soft_excluded or col in (group_col, seq_col, time_col):
                continue
            ranks = {
                _point_type_rank(row.get(col))
                for row in sample
                if row.get(col) not in (None, "")
            }
            ranks.discard(None)
            if ranks:
                type_col = col
                break

    return {"group": group_col, "seq": seq_col, "time": time_col, "type": type_col}


def _route_sort_key(
    row: dict[str, Any],
    row_idx: int,
    route_meta: dict[str, str],
) -> tuple[int, Any, int]:
    """生成轨迹点排序键：序号优先，其次时间、起终点类型，最后保持原始行序。"""
    seq_col = route_meta.get("seq") or ""
    if seq_col and row.get(seq_col) not in (None, ""):
        num = _to_float(row.get(seq_col))
        return (0, num if num is not None else float("inf"), row_idx)
    time_col = route_meta.get("time") or ""
    if time_col and row.get(time_col) not in (None, ""):
        return (1, str(row.get(time_col)), row_idx)
    type_col = route_meta.get("type") or ""
    if type_col:
        rank = _point_type_rank(row.get(type_col))
        return (2, rank if rank is not None else 2, row_idx)
    return (3, row_idx, row_idx)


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
    column_roles: dict[str, str] | None = None,
    route_fields: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """把带经纬度列的结果转为地图点位结构（结构归一化，不做聚合）。

    当结果中存在轨迹分组列且同组点数不少于 2 时，按顺序列/时间列/起终点类型
    组装 geo_routes 供前端绘制轨迹线；否则保持纯点位展示。
    """
    if name_col is None:
        name_col = _pick_name_column(columns, rows, lng_col, lat_col, meanings, column_roles)
    route_meta = _pick_route_columns(
        columns, rows, lng_col, lat_col, name_col, meanings, column_roles, route_fields,
    )
    group_col = route_meta.get("group") or ""
    points: list[dict[str, Any]] = []
    # 按分组键收集点位，值为 (排序键, 点位) 列表
    route_buckets: dict[str, list[tuple[tuple[int, Any, int], dict[str, Any]]]] = {}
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
        point: dict[str, Any] = {
            "name": name,
            "lng": lng,
            "lat": lat,
            "props": props,
            "raw": f"{name} ({lng:.4f}, {lat:.4f})",
        }
        group_value = row.get(group_col) if group_col else None
        if group_col and group_value not in (None, ""):
            key = str(group_value)
            point["routeName"] = key
            route_buckets.setdefault(key, []).append((_route_sort_key(row, idx, route_meta), point))
        points.append(point)
    if not points:
        return None
    routes: list[dict[str, Any]] = []
    for key, items in route_buckets.items():
        if len(items) < 2:
            # 单点分组不构成轨迹，去掉路线归属标记，避免图例多出无意义的单点分组
            for _sort_key, item_point in items:
                item_point.pop("routeName", None)
            continue
        items.sort(key=lambda item: item[0])
        routes.append({
            "name": key,
            "points": [item_point for _sort_key, item_point in items],
        })
    geo_fields: dict[str, str] = {"lng": lng_col, "lat": lat_col, "name": name_col or ""}
    # 仅保存识别到的轨迹字段，未识别时保持原有字段结构，刷新时可按保存字段重建路线
    for field_key in ("group", "seq", "time", "type"):
        field_value = route_meta.get(field_key) or ""
        if field_value:
            geo_fields[field_key] = field_value
    return {
        "ok": True, "rows": [], "columns": columns,
        "x_field": lng_col, "y_field": lat_col, "unit": "",
        "title": make_result_title(question) if question else "地理分布", "result_kind": "geo",
        "forced_template": "map",
        "geo_points": points, "geo_routes": routes, "geo_circles": [],
        "truncated": truncated, "row_count": len(points),
        # 记录识别出的坐标字段与轨迹字段，刷新时按保存字段重建点位与路线
        "geo_fields": geo_fields,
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
        if template_hint == "map" or (lng_col and lat_col):
            max_rows = int(topic_config.TOPIC_MAP_MAX_POINTS)
        else:
            max_rows = int(topic_config.TOPIC_DEFAULT_MAX_ROWS)
    max_rows = max(1, int(max_rows))
    exceeded = len(rows) > max_rows
    truncated = exceeded
    rows = rows[:max_rows]
    truncation_meta: dict[str, Any] = {"maxRows": max_rows}
    if truncated:
        truncation_meta["truncatedLimit"] = max_rows
        truncation_meta["truncatedReason"] = TRUNCATED_REASON_ROW_LIMIT
    if not columns or not rows:
        return {
            "ok": True, "rows": [], "columns": columns,
            "x_field": columns[0] if columns else "项目", "y_field": "数值",
            "unit": "", "title": make_result_title(question), "result_kind": "numeric",
            "forced_template": template_hint or "bar",
            "geo_points": [], "geo_routes": [], "geo_circles": [],
            "truncated": False, "row_count": 0, **truncation_meta,
        }

    if lng_col and lat_col:
        geo_result = build_geo_result(
            rows, columns, lng_col, lat_col, question, truncated,
            meanings=column_meanings,
            column_roles=column_roles,
        )
        if geo_result is not None:
            geo_result.update(truncation_meta)
            return geo_result

    numeric_cols = []
    sample = _sample_rows(rows)
    for col in columns:
        vals = [r.get(col) for r in sample if r.get(col) is not None]
        if vals and all(_is_number(v) for v in vals):
            numeric_cols.append(col)
    unit = ""
    if len(columns) == 1 and len(rows) == 1:
        x_field, y_field = columns[0], columns[0]
        forced = "metric"
    elif numeric_cols:
        # 问题问完成度/百分比等比率指标时，优先绑定率类数值列，避免图表误用分子或分母列
        y_field, is_rate = _pick_measure_field(question, numeric_cols, column_meanings)
        unit = "%" if is_rate else ""
        x_field = _pick_x_field(question, columns, numeric_cols, y_field)
        if template_hint:
            forced = template_hint
        elif len(columns) >= int(topic_config.TOPIC_TABLE_MIN_COLUMNS):
            forced = "table"
        elif len(rows) == 1:
            forced = "bar"
        else:
            forced = "bar"
    else:
        x_field = columns[0]
        y_field = columns[1] if len(columns) > 1 else columns[0]
        forced = template_hint or "table"
    if forced in NEW_CHART_TEMPLATES:
        chart_cfg = build_template_config(forced, rows, columns, question=question, unit="")
        x_field = str(chart_cfg.get("xField") or x_field)
        y_field = str(chart_cfg.get("yField") or y_field)
        if forced in MULTI_SERIES_TEMPLATES:
            y_fields = list(chart_cfg.get("yFields") or [])
            meanings = column_meanings or {}
            if y_fields and all(
                _looks_like_rate(c) or _looks_like_rate(meanings.get(c, "")) for c in y_fields
            ):
                unit = "%"
            else:
                unit = ""
        else:
            unit = ""
    title = make_result_title(question)
    return {
        "ok": True,
        "rows": rows,
        "columns": columns,
        "x_field": x_field,
        "y_field": y_field,
        "unit": unit,
        "title": title,
        "result_kind": "numeric" if numeric_cols else "list",
        "forced_template": forced,
        "geo_points": [], "geo_routes": [], "geo_circles": [],
        "truncated": truncated,
        "row_count": len(rows),
        **truncation_meta,
    }
