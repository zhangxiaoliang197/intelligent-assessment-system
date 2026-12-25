"""文件定位：qa-service 专题定制模块的比率指标口径与结果合理性防护工具。

作用：
    1. 统一识别“有界比率列”（完成度、占比、覆盖率等），并排除增长率、利润率等无界指标；
    2. 对 SQL 执行结果做 0~100 / 非负校验，拦截分子分母量纲不一致或分母被行数放大导致的异常百分比；
    3. 生成中文修复反馈，并从数据源语义索引中动态发现候选计划/目标/总量字段作为分母建议；
    4. 为静态 SQL 校验（topic_sql_validator）提供共用的关键词与字段语义判断，避免硬编码业务表名。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

import topic_config

logger_name = "topic.metric_guard"

# 有界比率关键词：天然应在 0~100 或 0~1 之间，不能超过 100%
BOUNDED_RATIO_KEYWORDS: tuple[str, ...] = (
    "完成度", "进度", "达成率", "达标率", "合格率", "占比", "比例",
    "份额", "覆盖率", "满足率", "有效率", "百分比",
)

# 无界比率关键词：允许超过 100% 或为负，必须排除，避免误拦截
UNBOUNDED_RATE_KEYWORDS: tuple[str, ...] = (
    "增长率", "增速", "增幅", "同比", "环比", "变化率", "涨跌幅", "倍数",
    "差异率", "利润率", "毛利率", "收益率",
)

# 天然非负的有界比率关键词：负值视为异常
NON_NEGATIVE_RATIO_KEYWORDS: tuple[str, ...] = (
    "完成度", "进度", "达成率", "达标率", "合格率", "占比", "比例",
    "份额", "覆盖率", "满足率", "有效率",
)

# 完成度类关键词：用于判断分母应具备计划/目标/总量语义
COMPLETION_KEYWORDS: tuple[str, ...] = (
    "完成度", "进度", "达成率", "达标率", "计划完成",
)

PERCENT_MARKS: tuple[str, ...] = ("%", "％", "百分比")

# 列名中提示“这可能是一个比率列”的通用线索（不含具体业务表/字段名）
_RATIO_NAME_CUE_RE = re.compile(r"(率|比|占比|比例|份额|%|％|百分比|完成度|进度)")

# 计划/目标/总量语义的通用线索：用于动态发现候选分母字段
_PLAN_FIELD_RE = re.compile(
    r"(计划|目标|总量|总数|配额|额度|plan|target|quota|total|budget)",
    re.IGNORECASE,
)

# 明显不是度量分母的角色，命中时跳过
_NON_MEASURE_ROLES = {
    "id", "name", "status", "dimension", "seq", "time", "datetime",
    "date", "geo", "faction", "category", "enum",
}

_NUMERIC_TYPE_HINTS = (
    "int", "dec", "num", "float", "double", "real", "long",
    "short", "bigint", "smallint", "tinyint", "money",
)


def _text_has_any(text: str, keywords: Iterable[str]) -> bool:
    """判断文本是否包含任一关键词。"""
    raw = str(text or "")
    return any(str(k) and str(k) in raw for k in keywords)


def is_unbounded_rate(text: object) -> bool:
    """文本是否命中无界比率关键词（如增长率、利润率）。"""
    return _text_has_any(str(text or ""), UNBOUNDED_RATE_KEYWORDS)


def is_completion_text(text: object) -> bool:
    """文本是否命中完成度/进度类关键词（要求分母具备计划/目标/总量语义）。"""
    return _text_has_any(str(text or ""), COMPLETION_KEYWORDS)


def is_bounded_ratio_text(text: object) -> bool:
    """文本是否命中“有界比率”关键词。"""
    raw = str(text or "")
    if not raw or is_unbounded_rate(raw):
        return False
    return _text_has_any(raw, BOUNDED_RATIO_KEYWORDS)


def is_bounded_ratio_column(column: object, question: object = "", unit: object = "") -> bool:
    """判断结果列是否属于需要做 0~100 合理性校验的有界比率列。

    判定顺序：
        1. 列名或问题命中无界关键词（且列名本身没有明确有界指标）→ 排除；
        2. 列名命中“完成度/占比/覆盖率”等有界关键词 → 命中；
        3. 列名带 %/百分比 且（问题命中完成度/占比或列名带率/比线索）→ 命中；
        4. 问题命中完成度/占比且列名带率/比/完成度线索 → 命中。
    """
    col = str(column or "").strip()
    q = str(question or "").strip()
    if not col:
        return False
    # 无界指标排除：列名自身命中无界词时直接跳过；问题命中无界词但列名未明确有界时也跳过
    if is_unbounded_rate(col):
        return False
    if is_unbounded_rate(q) and not _text_has_any(col, BOUNDED_RATIO_KEYWORDS):
        return False
    if _text_has_any(col, BOUNDED_RATIO_KEYWORDS):
        return True
    quote_bounded = _text_has_any(q, BOUNDED_RATIO_KEYWORDS)
    has_percent_mark = _text_has_any(col, PERCENT_MARKS) or str(unit or "").strip() in ("%", "％")
    if has_percent_mark and (quote_bounded or _RATIO_NAME_CUE_RE.search(col)):
        return True
    if quote_bounded and _RATIO_NAME_CUE_RE.search(col):
        return True
    return False


def is_nonnegative_ratio(column: object, question: object = "") -> bool:
    """判断该有界比率是否天然非负（负值属于异常）。"""
    col = str(column or "")
    q = str(question or "")
    return _text_has_any(col, NON_NEGATIVE_RATIO_KEYWORDS) or (
        _text_has_any(q, NON_NEGATIVE_RATIO_KEYWORDS) and _RATIO_NAME_CUE_RE.search(col) is not None
    )


def _parse_number(value: Any) -> float | None:
    """把单元格值解析为有限浮点数；空值、文本、NaN/Inf 返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    text = str(value).strip()
    if not text:
        return None
    text = text.replace(",", "").replace("，", "").replace("%", "").replace("％", "").strip()
    if not text or text in ("-", "--", "N/A", "n/a", "null", "NULL", "None", "无"):
        return None
    try:
        number = float(Decimal(text))
    except (InvalidOperation, ValueError):
        try:
            number = float(text)
        except (TypeError, ValueError):
            return None
    if number != number or abs(number) == float("inf"):
        return None
    return number


def _get_row_value(row: dict[str, Any], column: str) -> Any:
    """从结果行中按列名取值，兼容大小写差异。"""
    if not isinstance(row, dict):
        return None
    if column in row:
        return row.get(column)
    target = str(column or "").lower()
    for key, value in row.items():
        if str(key or "").lower() == target:
            return value
    return None


def _row_columns(rows: list[dict[str, Any]], columns: list[str] | None) -> list[str]:
    """优先使用显式列清单，缺失时取首行键集合。"""
    if columns:
        return [str(c) for c in columns if str(c or "").strip()]
    if rows and isinstance(rows[0], dict):
        return [str(k) for k in rows[0].keys() if str(k or "").strip()]
    return []


def validate_result_ratios(
    rows: list[dict[str, Any]] | None,
    columns: list[str] | None,
    question: str = "",
    *,
    config_unit: str = "",
) -> dict[str, Any]:
    """校验查询结果中的有界比率列是否越界。

    Args:
        rows: 查询结果行（dict 列表）。
        columns: 结果列名列表；缺省时取首行键。
        question: 用户问题，用于结合语境判断比率列及排除无界指标。
        config_unit: 结果配置声明的单位（如 "%"）。

    Returns:
        {
            "checked": bool,          # 是否实际识别到比率列并完成数值检查
            "issues": list[dict],     # 越界问题清单
            "reason": str,            # 未检查原因（便于日志）
            "ratioColumns": list[dict],
        }
    """
    if not bool(getattr(topic_config, "TOPIC_RATIO_RESULT_GUARD_ENABLED", True)):
        return {"checked": False, "issues": [], "reason": "比率结果越界拦截已关闭", "ratioColumns": []}
    row_list = [r for r in (rows or []) if isinstance(r, dict)]
    cols = _row_columns(row_list, columns)
    if not row_list or not cols:
        return {"checked": False, "issues": [], "reason": "无结果行或结果列", "ratioColumns": []}
    ratio_cols = [c for c in cols if is_bounded_ratio_column(c, question, config_unit)]
    if not ratio_cols:
        return {"checked": False, "issues": [], "reason": "未识别到有界比率列", "ratioColumns": []}

    upper = float(getattr(topic_config, "TOPIC_RATIO_MAX_PERCENT", 100.0))
    tolerance = float(getattr(topic_config, "TOPIC_RATIO_TOLERANCE", 0.5))
    issues: list[dict[str, Any]] = []
    numeric_seen = False
    for col in ratio_cols:
        nonnegative = is_nonnegative_ratio(col, question)
        hit_count = 0
        for idx, row in enumerate(row_list):
            if hit_count >= 3:
                break
            number = _parse_number(_get_row_value(row, col))
            if number is None:
                continue
            numeric_seen = True
            if number > upper + tolerance:
                hit_count += 1
                issues.append({
                    "code": "RATIO_OUT_OF_RANGE",
                    "column": col,
                    "value": round(number, 4),
                    "bound": "max",
                    "limit": upper,
                    "rowIndex": idx,
                    "message": (
                        f"比率列「{col}」结果 {round(number, 2)} 超过合理上限 {upper:g}，"
                        "可能存在分母量纲不一致或分母被行数放大"
                    ),
                })
            elif nonnegative and number < -tolerance:
                hit_count += 1
                issues.append({
                    "code": "RATIO_OUT_OF_RANGE",
                    "column": col,
                    "value": round(number, 4),
                    "bound": "min",
                    "limit": 0.0,
                    "rowIndex": idx,
                    "message": f"比率列「{col}」出现负数结果 {round(number, 2)}，不符合非负指标语义",
                })
    if not numeric_seen:
        return {"checked": False, "issues": [], "reason": "比率列无有效数值", "ratioColumns": ratio_cols}
    return {
        "checked": True,
        "issues": issues,
        "reason": "",
        "ratioColumns": [{"column": c, "upper": upper} for c in ratio_cols],
    }


def describe_ratio_issues(issues: list[dict[str, Any]], max_items: int = 3) -> str:
    """把越界问题格式化为简短中文描述，用于日志与错误提示。"""
    parts: list[str] = []
    for item in (issues or [])[:max(1, int(max_items))]:
        col = str(item.get("column") or "比率列")
        val = item.get("value")
        bound = str(item.get("bound") or "max")
        limit = item.get("limit")
        try:
            val_text = f"{float(val):.2f}"
        except (TypeError, ValueError):
            val_text = str(val)
        if bound == "min":
            parts.append(f"「{col}」={val_text}（低于下限 {limit}）")
        else:
            limit_text = format(float(limit), "g") if limit is not None else "100"
            parts.append(f"「{col}」={val_text}（超过上限 {limit_text}）")
    return "；".join(parts) if parts else "比率结果超出合理范围"


def build_ratio_repair_note(
    issues: list[dict[str, Any]],
    candidates: Iterable[str] | None = None,
) -> str:
    """生成回传给 SQL 生成器的中文修复说明，包含异常值与候选分母字段。"""
    detail = describe_ratio_issues(issues)
    lines = [
        f"上一次 SQL 的比率指标结果超出合理范围：{detail}。",
        "常见原因是把记录条数 COUNT(*) 或行数当作完成度/占比的分母，或分子分母量纲不一致；"
        "完成度类指标应以计划量、目标量或总量字段作为分母，并在关联明细前先按主键聚合基数表，"
        "避免连接扇出放大分子或分母。",
        "禁止直接使用 COUNT(*) 记录条数充当完成度分母，也不要输出超过 100% 的占比/完成度结果。",
    ]
    candidate_list = [str(c) for c in (candidates or []) if str(c or "").strip()]
    if candidate_list:
        lines.append("当前数据源中可考虑的计划/目标/总量候选字段：" + "、".join(candidate_list) + "。")
    else:
        lines.append("当前数据源未找到明显的计划/目标/总量字段，请改用问题中可确认的总量口径，禁止自行臆测分母。")
    return "\n".join(lines)


def is_plan_like_field(field: Any) -> bool:
    """判断字段是否具备计划/目标/总量语义，可作为完成度类比率的分母候选。"""
    name = str(getattr(field, "name", "") or "")
    text = " ".join(
        str(v) for v in (
            name,
            getattr(field, "comment", ""),
            getattr(field, "annotation", ""),
            getattr(field, "business_meaning", ""),
        ) if v
    )
    if not text.strip() or not _PLAN_FIELD_RE.search(text):
        return False
    role = str(getattr(field, "role", "") or "").strip().lower()
    if role in _NON_MEASURE_ROLES:
        return False
    if role in ("measure", "metric"):
        return True
    dtype = str(getattr(field, "data_type", "") or "").strip().lower()
    if dtype:
        return any(hint in dtype for hint in _NUMERIC_TYPE_HINTS)
    # 无类型、无角色信息时以字段语义为准（保守放行，仅用于候选建议，不参与硬拦截）
    return True


def _field_meaning(field: Any) -> str:
    """取字段最简洁的业务含义，用于候选说明。"""
    for attr in ("business_meaning", "comment", "annotation"):
        text = str(getattr(field, attr, "") or "").strip()
        if text:
            seg = re.split(r"[（(：:，,。；;\n]", text)[0].strip()
            if seg:
                return seg[:32]
    return ""


def plan_like_candidates_from_tables(
    tables: Iterable[Any],
    referenced_names: Iterable[str] | None = None,
    limit: int | None = None,
) -> list[str]:
    """从表结构列表中按字段语义发现候选分母字段，SQL 引用到的表优先。"""
    table_list = [t for t in (tables or []) if t is not None]
    if not table_list:
        return []
    max_items = int(limit or getattr(topic_config, "TOPIC_RATIO_REPAIR_SUGGEST_MAX", 6))
    referenced = {str(n or "").strip().lower() for n in (referenced_names or []) if str(n or "").strip()}
    ordered = sorted(
        table_list,
        key=lambda t: 0 if str(getattr(t, "table_name", "") or "").lower() in referenced else 1,
    )
    results: list[str] = []
    seen: set[str] = set()
    for table in ordered:
        table_name = str(getattr(table, "table_name", "") or "").strip()
        for field in getattr(table, "fields", None) or []:
            if not is_plan_like_field(field):
                continue
            fname = str(getattr(field, "name", "") or "").strip()
            if not fname:
                continue
            key = f"{table_name.lower()}.{fname.lower()}"
            if key in seen:
                continue
            seen.add(key)
            meaning = _field_meaning(field)
            label = f"{table_name}.{fname}"
            if meaning:
                label += f"({meaning})"
            results.append(label)
            if len(results) >= max_items:
                return results
    return results


def collect_plan_like_candidates(
    ctx: Any,
    referenced_tables: Iterable[str] | None = None,
    limit: int | None = None,
) -> list[str]:
    """从数据源语义索引中收集候选分母字段，供修复反馈使用；索引不可用时返回空列表。"""
    try:
        index = ctx.index()
    except Exception:  # noqa: BLE001
        return []
    tables = list(getattr(index, "tables", None) or [])
    return plan_like_candidates_from_tables(tables, referenced_tables, limit)
