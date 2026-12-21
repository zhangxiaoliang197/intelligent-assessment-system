"""评估结果的确定性变换能力。

文件定位：qa-service agents 层的结果变换模块，处理“用柱状图展示以上数据”这类指导性问题。
作用：
    1. 规则优先解析常见指令（换图表、筛选、排序、分组、前 N、占比）；
    2. 规则覆盖不了时，让大模型只产出受限 DSL；
    3. 在服务端对上一轮 rawResults 执行变换，绝不生成 SQL、不重新查库；
    4. 校验列名、聚合方式和结果行数，失败时转澄清或建议重算。
说明：
    DSL 只描述“怎么处理已有行”，不描述“怎么取新数据”。
"""
from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any, Callable, Optional

from agents.chart_intent import explicit_viz_type
from agents.errors import EvaluationError, ACTION_CLARIFY, INPUT_REQUIRED
from agents.session_context import PreviousResult

logger = logging.getLogger("evaluation.result_transform")

ALLOWED_OPS = {
    "set_chart",
    "filter",
    "sort",
    "group_by",
    "limit",
    "percentage",
    "summarize",
}
ALLOWED_AGGS = {"SUM", "AVG", "COUNT", "MIN", "MAX"}
ALLOWED_CHART_TYPES = {"bar", "line", "pie", "table", "radar"}

_FILTER_WORDS = ("只看", "仅看", "只要", "排除", "去掉", "过滤")
_SORT_DESC_WORDS = ("从高到低", "降序", "最多", "最高", "最大", "倒序")
_SORT_ASC_WORDS = ("从低到高", "升序", "最少", "最低", "最小", "正序")
_SUMMARY_WORDS = ("总结", "概括", "归纳", "解释一下", "说明一下")
_GROUP_PATTERN = re.compile(r"按(.{1,12}?)(?:统计|汇总|分组|计算|求和|平均|聚合)")
_LIMIT_PATTERN = re.compile(r"(?:前|top|最近)\s*(\d{1,4})", re.IGNORECASE)


def _norm(value: Any) -> str:
    """归一化列名/值，用于大小写和空白不敏感匹配。"""
    return re.sub(r"\s+", "", str(value or "")).lower()


def _resolve_column(name: str, columns: list[str]) -> str:
    """把用户说法解析成真实列名。"""
    target = _norm(name)
    if not target:
        return ""
    for column in columns:
        if _norm(column) == target:
            return column
    for column in columns:
        if target in _norm(column) or _norm(column) in target:
            return column
    return ""


def _is_number(value: Any) -> bool:
    """判断值是否可当数值处理。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    text = str(value or "").strip().replace(",", "").rstrip("%")
    if not text:
        return False
    try:
        float(text)
        return True
    except ValueError:
        return False


def _to_number(value: Any) -> float:
    """把值转为数值，失败返回 0。"""
    try:
        return float(str(value).replace(",", "").rstrip("%"))
    except (TypeError, ValueError):
        return 0.0


def _numeric_columns(rows: list[dict], columns: list[str]) -> list[str]:
    """找出数值列。"""
    numeric = []
    for column in columns:
        values = [row.get(column) for row in rows[:20] if row.get(column) not in (None, "")]
        if values and all(_is_number(value) for value in values):
            numeric.append(column)
    return numeric


def _find_value_column(question: str, rows: list[dict], columns: list[str]) -> tuple[str, list[str]]:
    """从问题中找出“只看 X”对应的列和取值。"""
    for column in columns:
        values = {
            str(row.get(column)).strip()
            for row in rows[:200]
            if row.get(column) not in (None, "")
        }
        matched = [value for value in values if value and value in question]
        if matched:
            return column, matched[:5]
    return "", []


def _preferred_y_columns(rows: list[dict], columns: list[str], question: str) -> list[str]:
    """按用户问题语义挑选优先展示的数值列：率类关键词优先匹配率类列名，其次匹配问题点名的列。"""
    numeric = _numeric_columns(rows, columns)
    text = str(question or "")
    if not text:
        return []
    if any(word in text for word in ("率", "百分比", "占比", "%")):
        rate_columns = [
            column for column in numeric
            if any(token in _norm(column) for token in ("rate", "ratio", "pct", "percent"))
        ]
        if rate_columns:
            return rate_columns
    return [column for column in numeric if column in text]


def _preferred_x_column(columns: list[str], numeric: list[str]) -> str:
    """非数值列优先取名称类列（列名含 name/label/名称/标题），避免用编号列作分类轴。"""
    non_numeric = [column for column in columns if column not in numeric]
    for column in non_numeric:
        low = str(column or "").lower()
        if "name" in low or "label" in low or "名称" in low or "标题" in low:
            return column
    return non_numeric[0] if non_numeric else (columns[0] if columns else "")


def _chart_axes(
    rows: list[dict],
    columns: list[str],
    viz_type: str,
    group_keys: Optional[list[str]] = None,
    metric_names: Optional[list[str]] = None,
    question: str = "",
) -> tuple[str, list[str]]:
    """推断图表 X 轴和 Y 轴。"""
    numeric = _numeric_columns(rows, columns)
    if group_keys:
        x_axis = group_keys[0]
        y_axis = metric_names or [c for c in numeric if c not in group_keys]
        return x_axis, y_axis[:2]
    preferred = _preferred_y_columns(rows, columns, question)
    x_axis = _preferred_x_column(columns, numeric)
    if viz_type == "pie":
        return x_axis, (preferred or numeric)[:1]
    if viz_type == "radar":
        # 雷达图：X 轴列作系列名来源，数值列作维度（最多 6 个，保证可读）
        merged = preferred + [column for column in numeric if column not in preferred]
        return x_axis, merged[:6]
    if preferred:
        return x_axis, preferred[:2]
    return x_axis, numeric[:2]


def parse_transform_rules(
    question: str,
    rows: list[dict],
    columns: list[str],
) -> Optional[dict[str, Any]]:
    """用确定性规则解析常见指导性指令。

    Args:
        question: 用户问题。
        rows: 上一轮结果行。
        columns: 上一轮结果列。

    Returns:
        变换 DSL；无法确定时返回 None。
    """
    text = str(question or "").strip()
    if not text or not columns:
        return None

    ops: list[dict[str, Any]] = []
    group_keys: list[str] = []
    metric_names: list[str] = []

    # 1. 筛选：只看红方 / 排除某类
    if any(word in text for word in _FILTER_WORDS):
        column, values = _find_value_column(text, rows, columns)
        if column and values:
            ops.append({
                "op": "filter",
                "column": column,
                "values": values,
                "exclude": "排除" in text or "去掉" in text,
            })

    # 2. 分组：按机型统计出动架次
    group_match = _GROUP_PATTERN.search(text)
    if group_match:
        key = _resolve_column(group_match.group(1), columns)
        if key:
            numeric = _numeric_columns(rows, columns)
            mentioned = [column for column in numeric if column != key and column in text]
            metrics = mentioned or [column for column in numeric if column != key][:2]
            if metrics:
                group_keys = [key]
                ops.append({
                    "op": "group_by",
                    "keys": [key],
                    "metrics": [
                        {"column": column, "agg": "SUM"} for column in metrics
                    ],
                })
                metric_names = metrics

    # 3. 排序
    sort_desc = any(word in text for word in _SORT_DESC_WORDS)
    sort_asc = any(word in text for word in _SORT_ASC_WORDS)
    if sort_desc or sort_asc:
        numeric = _numeric_columns(rows, columns)
        mentioned = [column for column in numeric if column in text]
        sort_column = mentioned[0] if mentioned else (metric_names[0] if metric_names else (numeric[0] if numeric else ""))
        if sort_column:
            ops.append({
                "op": "sort",
                "column": sort_column,
                "direction": "desc" if sort_desc else "asc",
            })

    # 4. 前 N 条
    limit_match = _LIMIT_PATTERN.search(text)
    if limit_match:
        ops.append({"op": "limit", "n": int(limit_match.group(1))})

    # 5. 占比
    if "占比" in text or "百分比" in text:
        numeric = _numeric_columns(rows, columns)
        mentioned = [column for column in numeric if column in text]
        percentage_column = mentioned[0] if mentioned else (metric_names[0] if metric_names else (numeric[0] if numeric else ""))
        if percentage_column:
            ops.append({"op": "percentage", "column": percentage_column})

    # 6. 图表 / 表格
    viz_type = explicit_viz_type(text)
    if not viz_type and "表格" in text:
        viz_type = "table"
    if viz_type:
        x_axis, y_axis = _chart_axes(rows, columns, viz_type, group_keys or None, metric_names or None, text)
        ops.append({
            "op": "set_chart",
            "vizType": viz_type,
            "xAxis": x_axis,
            "yAxis": y_axis,
        })

    # 7. 总结
    if not ops and any(word in text for word in _SUMMARY_WORDS):
        ops.append({"op": "summarize"})

    return {"ops": ops} if ops else None


def _build_llm_prompt(question: str, previous: PreviousResult, columns: list[str]) -> tuple[str, str]:
    """构建 DSL 解析提示词。"""
    result = previous.result or {}
    sample = (result.get("rawResults") or [])[:10]
    system = (
        "你是评估分析系统的结果变换指令解析器。"
        "你只能把用户指令翻译成受限 DSL，不能生成 SQL、代码或新数据。"
        "只输出一个 JSON 对象，不要解释。JSON 结构："
        '{"ops":[{"op":"set_chart|filter|sort|group_by|limit|percentage|summarize", ...}]}。'
        "规则：set_chart 的 vizType 只能是 bar/line/pie/table/radar；"
        "filter 需要 column 和 values；sort 需要 column 和 direction（asc/desc）；"
        "group_by 需要 keys 和 metrics（metric 的 agg 只能是 SUM/AVG/COUNT/MIN/MAX）；"
        "limit 的 n 不超过 5000；column 必须来自给定列名。"
    )
    user = (
        f"用户指令：{question}\n"
        f"上一轮问题：{previous.question}\n"
        f"可用列名：{json.dumps(columns, ensure_ascii=False)}\n"
        f"样例行：{json.dumps(sample, ensure_ascii=False)[:2500]}\n"
        f"当前图表配置：{json.dumps(result.get('chartConfig') or {}, ensure_ascii=False)[:800]}"
    )
    return system, user


def _extract_json(text: str) -> Optional[dict[str, Any]]:
    """从模型输出中提取 JSON 对象。"""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


async def build_transform_spec(
    question: str,
    previous: PreviousResult,
    columns: list[str],
    llm_call_fn: Callable[..., Any],
) -> dict[str, Any]:
    """优先用规则解析，失败时让大模型产出受限 DSL。"""
    result = previous.result or {}
    rows = result.get("rawResults") or []
    if not isinstance(rows, list):
        rows = []

    rule_spec = parse_transform_rules(question, rows, columns)
    if rule_spec:
        return rule_spec

    system, user = _build_llm_prompt(question, previous, columns)
    try:
        raw = llm_call_fn(system, user)
        if hasattr(raw, "__await__"):
            raw = await raw
    except Exception as exc:
        raise EvaluationError(
            code="TRANSFORM_INVALID",
            message="无法理解这条结果操作指令。请换一种说法，或直接说明要用的列名和图表类型。",
            category=INPUT_REQUIRED,
            recoverable=True,
            action=ACTION_CLARIFY,
            hint="可以试试：用柱状图展示以上数据 / 只看红方 / 按机型汇总 / 前 10 条",
            detail=str(exc)[:300],
        ) from exc

    payload = _extract_json(str(raw or ""))
    if not payload:
        raise EvaluationError(
            code="TRANSFORM_INVALID",
            message="无法理解这条结果操作指令。请换一种说法，或直接说明要用的列名和图表类型。",
            category=INPUT_REQUIRED,
            recoverable=True,
            action=ACTION_CLARIFY,
            hint="可以试试：用柱状图展示以上数据 / 只看红方 / 按机型汇总 / 前 10 条",
        )
    ops = payload.get("ops")
    if not isinstance(ops, list) and isinstance(payload.get("op"), str):
        ops = [payload]
    return {"ops": ops if isinstance(ops, list) else []}


def validate_transform_spec(spec: dict[str, Any], columns: list[str]) -> list[str]:
    """校验 DSL 的操作类型、列名、聚合方式和行数。"""
    errors: list[str] = []
    ops = (spec or {}).get("ops")
    if not isinstance(ops, list) or not ops:
        return ["未解析出任何结果操作"]
    if len(ops) > 8:
        errors.append("结果操作超过 8 个")

    current_columns = list(columns)
    for index, op in enumerate(ops, start=1):
        if not isinstance(op, dict):
            errors.append(f"第 {index} 个操作不是对象")
            continue
        name = str(op.get("op") or "").strip()
        if name not in ALLOWED_OPS:
            errors.append(f"第 {index} 个操作不支持：{name}")
            continue

        if name in ("filter", "sort", "percentage"):
            column = _resolve_column(str(op.get("column") or ""), current_columns)
            if not column:
                errors.append(f"第 {index} 个操作的列不存在：{op.get('column')}")
            else:
                op["column"] = column
            if name == "filter":
                values = op.get("values")
                if not isinstance(values, list) or not values:
                    errors.append(f"第 {index} 个 filter 缺少 values")
            if name == "sort":
                direction = str(op.get("direction") or "desc").lower()
                if direction not in ("asc", "desc"):
                    errors.append(f"第 {index} 个 sort 的 direction 非法")
                op["direction"] = direction
            if name == "percentage":
                if "占比" not in current_columns:
                    current_columns.append("占比")

        elif name == "group_by":
            keys_raw = op.get("keys")
            metrics_raw = op.get("metrics")
            keys = [
                _resolve_column(str(key), current_columns)
                for key in (keys_raw if isinstance(keys_raw, list) else [])
            ]
            keys = [key for key in keys if key]
            if not keys:
                errors.append(f"第 {index} 个 group_by 缺少有效 keys")
            metrics = []
            for metric in metrics_raw if isinstance(metrics_raw, list) else []:
                if not isinstance(metric, dict):
                    continue
                column = _resolve_column(str(metric.get("column") or ""), current_columns)
                agg = str(metric.get("agg") or "SUM").upper()
                if not column:
                    errors.append(f"第 {index} 个 group_by 的列不存在：{metric.get('column')}")
                    continue
                if agg not in ALLOWED_AGGS:
                    errors.append(f"第 {index} 个 group_by 的聚合方式非法：{agg}")
                    continue
                metrics.append({"column": column, "agg": agg})
            if not metrics:
                errors.append(f"第 {index} 个 group_by 缺少有效 metrics")
            op["keys"] = keys
            op["metrics"] = metrics
            output_columns = keys + [
                metric["column"]
                for metric in metrics
                if metric["column"] not in keys
            ]
            current_columns = output_columns

        elif name == "limit":
            try:
                n = int(op.get("n"))
            except (TypeError, ValueError):
                n = 0
            if n < 1 or n > 5000:
                errors.append(f"第 {index} 个 limit 的 n 必须在 1-5000")
            op["n"] = n

        elif name == "set_chart":
            viz_type = str(op.get("vizType") or "").strip().lower()
            if viz_type not in ALLOWED_CHART_TYPES:
                errors.append(f"第 {index} 个 set_chart 的 vizType 非法：{viz_type}")
            op["vizType"] = viz_type
            x_axis = op.get("xAxis")
            if x_axis:
                resolved = _resolve_column(str(x_axis), current_columns)
                if not resolved:
                    errors.append(f"第 {index} 个 set_chart 的 xAxis 不存在：{x_axis}")
                op["xAxis"] = resolved or ""
            y_axis = op.get("yAxis")
            y_values = y_axis if isinstance(y_axis, list) else ([y_axis] if y_axis else [])
            resolved_y = []
            for value in y_values:
                resolved = _resolve_column(str(value), current_columns)
                if resolved:
                    resolved_y.append(resolved)
            op["yAxis"] = resolved_y

        elif name == "summarize":
            continue

    return errors


def _aggregate(values: list[Any], agg: str) -> float:
    """按聚合方式计算数值。"""
    numbers = [_to_number(value) for value in values]
    if not numbers:
        return 0.0
    if agg == "COUNT":
        return float(len(numbers))
    if agg == "AVG":
        return sum(numbers) / len(numbers)
    if agg == "MIN":
        return min(numbers)
    if agg == "MAX":
        return max(numbers)
    return sum(numbers)


def _apply_ops(rows: list[dict], ops: list[dict]) -> list[dict]:
    """依次执行 DSL 操作。"""
    current = [dict(row) for row in rows]
    for op in ops:
        name = op.get("op")
        if name == "filter":
            column = op.get("column")
            values = {str(value) for value in op.get("values") or []}
            if op.get("exclude"):
                current = [
                    row for row in current
                    if str(row.get(column)) not in values
                ]
            else:
                current = [
                    row for row in current
                    if str(row.get(column)) in values
                ]
        elif name == "sort":
            column = op.get("column")
            reverse = str(op.get("direction") or "desc") == "desc"
            values = [row.get(column) for row in current[:20] if row.get(column) not in (None, "")]
            numeric_column = bool(values) and all(_is_number(value) for value in values)
            if numeric_column:
                current.sort(key=lambda row: _to_number(row.get(column)), reverse=reverse)
            else:
                current.sort(key=lambda row: str(row.get(column) or ""), reverse=reverse)
        elif name == "limit":
            current = current[: int(op.get("n") or len(current))]
        elif name == "group_by":
            keys = op.get("keys") or []
            metrics = op.get("metrics") or []
            grouped: dict[tuple, list[dict]] = {}
            for row in current:
                key = tuple(str(row.get(column) or "") for column in keys)
                grouped.setdefault(key, []).append(row)
            aggregated_rows = []
            for key, group_rows in grouped.items():
                item = {column: key[index] for index, column in enumerate(keys)}
                for metric in metrics:
                    column = metric.get("column")
                    output_name = column
                    if output_name in item:
                        output_name = f"{column}_{metric.get('agg', 'SUM')}"
                    item[output_name] = _aggregate(
                        [row.get(column) for row in group_rows],
                        str(metric.get("agg") or "SUM"),
                    )
                aggregated_rows.append(item)
            current = aggregated_rows
        elif name == "percentage":
            column = op.get("column")
            total = sum(_to_number(row.get(column)) for row in current)
            for row in current:
                value = _to_number(row.get(column))
                row["占比"] = f"{(value / total * 100):.1f}%" if total else "0.0%"
        elif name == "set_chart":
            continue
        elif name == "summarize":
            continue
    return current


def _build_final_answer(spec: dict[str, Any], row_count: int) -> str:
    """根据 DSL 生成简短中文说明。"""
    ops = (spec or {}).get("ops") or []
    parts = []
    for op in ops:
        name = op.get("op")
        if name == "set_chart":
            label = {"bar": "柱状图", "line": "折线图", "pie": "饼图", "table": "表格", "radar": "雷达图"}.get(
                op.get("vizType"), "图表"
            )
            parts.append(f"已按{label}展示")
        elif name == "filter":
            action = "排除" if op.get("exclude") else "只看"
            parts.append(f"{action}{op.get('column')}={','.join(map(str, op.get('values') or []))}")
        elif name == "group_by":
            parts.append(f"按{'、'.join(op.get('keys') or [])}汇总")
        elif name == "sort":
            parts.append(f"按{op.get('column')}{'降序' if op.get('direction') == 'desc' else '升序'}")
        elif name == "limit":
            parts.append(f"取前{op.get('n')}条")
        elif name == "percentage":
            parts.append(f"计算{op.get('column')}占比")
    prefix = "已基于上一轮结果" + ("，" + "，".join(parts) if parts else "")
    return f"{prefix}，共 {row_count} 行。"


async def _summarize_result(
    previous: PreviousResult,
    rows: list[dict],
    llm_call_fn: Callable[..., Any],
) -> str:
    """对上一轮结果做总结；模型不可用时给确定性摘要。"""
    sample = rows[:30]
    system = "你是评估分析助手。请用中文简洁总结给定结果，不得编造新数据。"
    user = (
        f"上一轮问题：{previous.question}\n"
        f"结果共 {len(rows)} 行，样例行：\n"
        f"{json.dumps(sample, ensure_ascii=False)[:4000]}\n"
        "请总结主要结论、关键数值和异常点，控制在 300 字以内。"
    )
    try:
        result = llm_call_fn(system, user)
        if hasattr(result, "__await__"):
            result = await result
        text = str(result or "").strip()
        if text:
            return text
    except Exception as exc:
        logger.warning("结果总结调用大模型失败，使用确定性摘要: %s", exc)
    columns = list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []
    return f"上一轮结果共 {len(rows)} 行，包含列：{'、'.join(columns)}。"


async def run_result_transform(
    question: str,
    previous: PreviousResult,
    llm_call_fn: Callable[..., Any],
) -> dict[str, Any]:
    """执行一次结果变换，返回新的 result 对象。

    Args:
        question: 用户的指导性指令。
        previous: 上一轮结果。
        llm_call_fn: 大模型调用函数，仅用于 DSL 解析或总结。

    Returns:
        可直接下发的前端结果对象。

    Raises:
        EvaluationError: 指令无法解析或列不存在时抛出。
    """
    result = copy.deepcopy(previous.result or {})
    rows = result.get("rawResults") or []
    if not isinstance(rows, list):
        rows = []

    # 多步分析时主结果可能没有数据行（例如计划指定的步骤执行失败），
    # 回退到 stepResults 中最近一个有数据的步骤，避免误判为“上一轮无数据”。
    if not rows:
        for item in reversed(result.get("stepResults") or []):
            if not isinstance(item, dict):
                continue
            step_rows = item.get("rows")
            if (
                isinstance(step_rows, list)
                and step_rows
                and isinstance(step_rows[0], dict)
            ):
                rows = [row for row in step_rows if isinstance(row, dict)]
                result["rawResults"] = rows
                result["totalRows"] = int(item.get("rowCount") or len(rows))
                if not result.get("generatedSql") and item.get("sql"):
                    result["generatedSql"] = str(item.get("sql") or "")
                if not result.get("columns") and item.get("columns"):
                    result["columns"] = [str(column) for column in item["columns"]]
                result["transformSourceStep"] = str(item.get("stepId") or "")
                break

    if not rows:
        raise EvaluationError(
            code="TRANSFORM_INVALID",
            message="上一轮结果没有可操作的数据行。请先提问获取数据，再做图表或筛选。",
            category=INPUT_REQUIRED,
            recoverable=False,
            action=ACTION_CLARIFY,
            hint="例如先问：统计红蓝双方各机型的出动架次",
        )
    if not isinstance(rows[0], dict):
        raise EvaluationError(
            code="TRANSFORM_INVALID",
            message="上一轮结果不是可变换的表格数据。请重新提问获取表格结果。",
            category=INPUT_REQUIRED,
            recoverable=False,
            action=ACTION_CLARIFY,
        )

    columns = [str(key) for key in rows[0].keys()]
    # 让 DSL 解析看到补全后的真实数据行，而不是空的 rawResults
    transform_previous = copy.copy(previous)
    transform_previous.result = result
    spec = await build_transform_spec(question, transform_previous, columns, llm_call_fn)
    errors = validate_transform_spec(spec, columns)
    if errors:
        raise EvaluationError(
            code="TRANSFORM_INVALID",
            message="结果操作未通过校验：" + "；".join(errors[:3]),
            category=INPUT_REQUIRED,
            recoverable=True,
            action=ACTION_CLARIFY,
            hint=f"可用列：{'、'.join(columns)}",
            detail="；".join(errors),
        )

    ops = spec.get("ops") or []
    if any(op.get("op") == "summarize" for op in ops):
        text = await _summarize_result(previous, rows, llm_call_fn)
        result["final_answer"] = text
        result["analysis"] = text
        result["need_conclusion"] = True
        result["query_type"] = "result_transform"
        result["transformSpec"] = spec
        result["transformOf"] = previous.message_id
        result["basedOnQuestion"] = previous.question
        return result

    transformed_rows = _apply_ops(rows, ops)
    result["rawResults"] = transformed_rows
    result["totalRows"] = len(transformed_rows)

    for op in ops:
        if op.get("op") != "set_chart":
            continue
        viz_type = op.get("vizType") or "bar"
        chart_config = dict(result.get("chartConfig") or {})
        chart_config.update({
            "vizType": viz_type,
            "chartTitle": chart_config.get("chartTitle") or "上一轮结果可视化",
        })
        if op.get("xAxis"):
            chart_config["xAxis"] = op["xAxis"]
        if op.get("yAxis"):
            chart_config["yAxis"] = op["yAxis"]
        result["chartConfig"] = chart_config
        result["need_chart"] = viz_type != "table"

    final_answer = _build_final_answer(spec, len(transformed_rows))
    result["final_answer"] = final_answer
    result["analysis"] = final_answer
    result["need_conclusion"] = True
    result["query_type"] = "result_transform"
    result["transformSpec"] = spec
    result["transformOf"] = previous.message_id
    result["basedOnQuestion"] = previous.question
    return result
