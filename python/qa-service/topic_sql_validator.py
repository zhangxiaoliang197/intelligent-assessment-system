"""文件定位：qa-service 专题定制模块的 SQL 结构校验器。

作用：
    1. 用 sqlglot 把待执行 SQL 解析为语法树，并与数据源语义索引（SchemaIndex）逐项对照；
    2. 校验被引用的表是否存在、列是否存在且属于该表、JOIN 后列是否歧义；
    3. 对低基数列校验 WHERE 的比较常量是否落在数据库真实取值集合内；
    4. 返回结构化问题清单，供 Harness 生成带事实证据的修复反馈，避免错误 SQL 进入数据库。

说明：
    解析器无法解析 SQL（方言差异/特殊语法）时返回 checked=False 走 fail-open，不拦截执行。
"""
from __future__ import annotations

import difflib
import logging
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

import topic_config
import topic_datasource as ds
import topic_metric_guard as metric_guard
from agents.sql_caliber import extract_caliber_text

logger = logging.getLogger("topic.sql_validator")

# 数据库方言到 sqlglot 读方言的映射；未知方言返回空串走默认解析
_DIALECT_MAP = {
    "mysql": "mysql",
    "mariadb": "mysql",
    "postgresql": "postgres",
    "postgres": "postgres",
    "sqlite": "sqlite",
    "sqlserver": "tsql",
    "tsql": "tsql",
    "oracle": "oracle",
    "dameng": "oracle",
    "dm": "oracle",
    "kingbase": "postgres",
    "shentong": "oracle",
}


def map_sqlglot_dialect(dialect: str | None) -> str:
    """把系统内部方言名映射为 sqlglot 方言名，未知返回空串。"""
    return _DIALECT_MAP.get(str(dialect or "").strip().lower(), "")


def _add_issue(
    issues: list[dict[str, Any]],
    seen: set[tuple[str, str, str, str]],
    *,
    code: str,
    message: str,
    table: str = "",
    column: str = "",
    value: str = "",
    suggestion: str = "",
) -> None:
    """去重后追加一条结构化校验问题。"""
    key = (code, table.lower(), column.lower(), value.lower())
    if key in seen:
        return
    seen.add(key)
    issue: dict[str, Any] = {"code": code, "message": message}
    if table:
        issue["table"] = table
    if column:
        issue["column"] = column
    if value:
        issue["value"] = value
    if suggestion:
        issue["suggestion"] = suggestion
    issues.append(issue)


def _close_matches(name: str, candidates: list[str], limit: int = 3) -> list[str]:
    """用编辑距离给出相近标识符候选。"""
    try:
        return difflib.get_close_matches(str(name), candidates, n=limit, cutoff=0.4)
    except Exception:  # noqa: BLE001
        return []


def _source_columns(scope_source: Any) -> tuple[set[str], dict[str, str], bool]:
    """返回来源（物理表/子查询/CTE）的小写列名集合、原始列名映射与是否列域未知。"""
    if isinstance(scope_source, exp.Table):
        return set(), {}, True
    # 子查询 / CTE：输出列为 named_selects
    names: list[str] = []
    try:
        names = [str(n) for n in (scope_source.expression.named_selects or [])]
    except Exception:  # noqa: BLE001
        names = []
    if not names or any(n == "*" for n in names):
        return set(), {}, True
    lower = {n.lower(): n for n in names if n}
    return set(lower.keys()), lower, False


def _table_columns(table: Any) -> tuple[set[str], dict[str, str]]:
    """返回物理表的小写列名集合与原始列名映射。"""
    mapping: dict[str, str] = {}
    for f in getattr(table, "fields", None) or []:
        name = str(getattr(f, "name", "") or "").strip()
        if name:
            mapping[name.lower()] = name
    return set(mapping.keys()), mapping


def _find_field(table: Any, column: str) -> Any:
    """按列名（忽略大小写）在物理表中查找字段对象。"""
    target = str(column or "").strip().lower()
    for f in getattr(table, "fields", None) or []:
        if str(getattr(f, "name", "") or "").strip().lower() == target:
            return f
    return None


def _unwrap(node: Any) -> Any:
    """去掉列或字面量外面的括号包装。"""
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _literal_text(node: Any) -> str | None:
    """提取字面量节点的文本值；非字面量返回 None。"""
    node = _unwrap(node)
    if isinstance(node, exp.Literal):
        return str(node.this)
    # 部分方言把字符串/数字解析为其他包装，尽量保守跳过
    return None


# ── 比率指标口径静态校验（按 AST 结构识别量纲与分母语义） ──

_RATIO_WRAPPERS = (exp.Paren, exp.Cast, exp.TryCast, exp.Round)


def _strip_ratio_wrappers(node: Any, *, strip_null_guard: bool = False) -> Any:
    """剥离比率表达式外层包装，可选剥离 NULLIF/COALESCE 这类除零保护。"""
    current = node
    while isinstance(current, _RATIO_WRAPPERS):
        current = current.this
    if strip_null_guard:
        while isinstance(current, (exp.Nullif, exp.Coalesce)):
            if isinstance(current, exp.Nullif):
                current = current.this
            else:
                current = current.this or (current.expressions[0] if current.expressions else None)
            current = _strip_ratio_wrappers(current) if current is not None else None
    return current


def _find_division(node: Any) -> Any:
    """在投影表达式中查找除法节点（兼容 ``SUM(x)/COUNT(*)*100`` 这类外层乘法）。"""
    current = _strip_ratio_wrappers(node)
    if current is None:
        return None
    if isinstance(current, exp.Div):
        return current
    if isinstance(current, (exp.Mul, exp.Add, exp.Sub)):
        for child in current.iter_expressions():
            found = _find_division(child)
            if found is not None:
                return found
    return None


def _flatten_mul_factors(node: Any) -> list[Any]:
    """把乘法表达式展开为因子列表（用于提取 ``SUM(x) * 100.0`` 中的聚合）。"""
    current = _strip_ratio_wrappers(node)
    if isinstance(current, exp.Mul):
        return _flatten_mul_factors(current.this) + _flatten_mul_factors(current.expression)
    return [current]


def _value_expr_has_column(node: Any) -> bool:
    """判断聚合参数的结果分支里是否引用了真实列（区分数量合计与 CASE 计数）。"""
    if node is None:
        return False
    current = _strip_ratio_wrappers(node)
    if isinstance(current, exp.Column):
        return True
    if isinstance(current, exp.Literal) or isinstance(current, exp.Star):
        return False
    if isinstance(current, exp.Case):
        for branch in current.args.get("ifs") or []:
            if _value_expr_has_column(branch.args.get("true")):
                return True
        return _value_expr_has_column(current.args.get("default"))
    if isinstance(current, (exp.Distinct,)):
        return False
    return any(_value_expr_has_column(child) for child in current.iter_expressions())


def _agg_info(node: Any) -> dict[str, Any]:
    """解析聚合节点信息：聚合类型、字段引用、COUNT 特性、窗口/子查询标记。"""
    info: dict[str, Any] = {
        "agg": "",
        "columns": [],
        "count_star": False,
        "distinct": False,
        "window": False,
        "measure_like": False,
        "has_subquery": False,
    }
    if node is None:
        return info
    current = node
    if isinstance(current, exp.Window):
        info["window"] = True
        current = current.this
    current = _strip_ratio_wrappers(current, strip_null_guard=True)
    if current is None:
        return info
    try:
        info["has_subquery"] = current.find(exp.Subquery) is not None or current.find(exp.Select) is not None
    except Exception:  # noqa: BLE001
        info["has_subquery"] = False
    columns = [str(c.name or "").strip() for c in current.find_all(exp.Column) if str(c.name or "").strip()]
    info["columns"] = list(dict.fromkeys(columns))
    if isinstance(current, exp.Count):
        info["agg"] = "COUNT"
        arg = current.this
        if arg is None or isinstance(arg, exp.Star):
            info["count_star"] = True
        elif isinstance(arg, exp.Distinct):
            info["distinct"] = True
        elif isinstance(arg, exp.Literal):
            # COUNT(1) 等价 COUNT(*)
            info["count_star"] = True
        return info
    if isinstance(current, (exp.Sum, exp.Avg, exp.Min, exp.Max)):
        info["agg"] = type(current).__name__.upper()
        info["measure_like"] = _value_expr_has_column(current.this)
        return info
    return info


def _ratio_operands(expr: Any) -> tuple[Any, Any, dict[str, Any], dict[str, Any]] | None:
    """从投影表达式提取比率的分子节点、分母节点及其聚合信息。"""
    division = _find_division(expr)
    if division is None or not isinstance(division, exp.Div):
        return None
    numerator = None
    for factor in _flatten_mul_factors(division.this):
        if _agg_info(factor).get("agg"):
            numerator = factor
            break
    if numerator is None:
        numerator = _strip_ratio_wrappers(division.this)
    denominator = _strip_ratio_wrappers(division.expression, strip_null_guard=True)
    return numerator, denominator, _agg_info(numerator), _agg_info(denominator)


def _resolve_source_field(column_node: Any, sources: dict[str, dict[str, Any]]) -> Any:
    """在作用域来源表中解析列引用对应的字段对象；无法解析返回 None。"""
    col_name = str(getattr(column_node, "name", "") or "").strip()
    if not col_name:
        return None
    qualifier = str(getattr(column_node, "table", "") or "").strip().lower()
    if qualifier:
        source = sources.get(qualifier)
        if source and source.get("table") is not None:
            return _find_field(source["table"], col_name)
    for source in sources.values():
        if source.get("table") is not None:
            found = _find_field(source["table"], col_name)
            if found is not None:
                return found
    return None


def _caliber_declares_ratio(scope_tables: list[Any], label: str, question: str) -> bool:
    """判断作用域内数据集描述的口径是否已显式声明该比率公式。"""
    combined = f"{label} {question}"
    keywords = [kw for kw in metric_guard.BOUNDED_RATIO_KEYWORDS if kw in combined]
    if not keywords:
        return False
    for table in scope_tables:
        caliber = extract_caliber_text(getattr(table, "description", ""))
        if not caliber:
            continue
        if any(kw in caliber for kw in keywords) and any(ch in caliber for ch in ("=", "＝", "÷", "/")):
            return True
    return False


# ── 规则 C：整数除法检测（比率/百分比表达式整除会截断小数导致结果恒为 0） ──

# 显式转换为小数类型的 CAST 目标类型集合
_DECIMAL_CAST_TYPES = {"DECIMAL", "NUMERIC", "DOUBLE", "FLOAT", "REAL", "NUMBER", "BIGDECIMAL"}


def _has_decimal_literal(node: Any) -> bool:
    """判断表达式中是否存在小数字面量（如 100.0）；解析异常时保守返回 True 放行。"""
    try:
        for lit in node.find_all(exp.Literal):
            if not bool(getattr(lit, "is_string", True)) and "." in str(lit.this or ""):
                return True
    except Exception:  # noqa: BLE001
        return True
    return False


def _has_decimal_cast(node: Any) -> bool:
    """判断表达式中是否存在 CAST 到小数类型的显式转换。"""
    try:
        for cast in node.find_all(exp.Cast):
            to_type = cast.args.get("to")
            type_name = str(getattr(getattr(to_type, "this", None), "name", "") or "").upper()
            if type_name in _DECIMAL_CAST_TYPES:
                return True
        for cast in node.find_all(exp.TryCast):
            to_type = cast.args.get("to")
            type_name = str(getattr(getattr(to_type, "this", None), "name", "") or "").upper()
            if type_name in _DECIMAL_CAST_TYPES:
                return True
    except Exception:  # noqa: BLE001
        return True
    return False


def _integer_percent_multiplier(node: Any) -> int:
    """提取投影表达式中的整数倍率（100/1000 等），用于识别 x/y*100 这类百分比写法；无则返回 0。"""
    try:
        multiplier = 0
        for lit in node.find_all(exp.Literal):
            if bool(getattr(lit, "is_string", True)):
                continue
            text = str(lit.this or "").strip()
            if text.isdigit():
                multiplier = max(multiplier, int(text))
        return multiplier
    except Exception:  # noqa: BLE001
        return 0


def _check_scope_integer_division(
    scope: Any,
    question: str,
    issues: list[dict[str, Any]],
    seen: set[tuple[str, str, str, str]],
) -> None:
    """对单个作用域的 SELECT 投影执行整数除法风险检测。

    达梦/MySQL 等数据库对「整数 ÷ 整数」执行整除，比率表达式若先除后乘整数 100，
    结果会被截断为 0。仅在百分比语境（别名/问题命中比率关键词，或存在整数倍率
    100 及以上）且表达式无小数字面量、无小数 CAST 时才拦截，保证精度。
    """
    selects = list(getattr(getattr(scope, "expression", None), "selects", None) or [])
    for sel in selects:
        try:
            body = getattr(sel, "this", None)
            if body is None or isinstance(body, exp.Star):
                continue
            division = _find_division(body)
            if division is None or not isinstance(division, exp.Div):
                continue
            alias = str(getattr(sel, "alias", "") or "").strip()
            percent_context = (
                (bool(alias) and metric_guard.is_bounded_ratio_column(alias, question))
                or metric_guard.is_bounded_ratio_text(question)
            )
            if not percent_context and _integer_percent_multiplier(body) < 100:
                continue
            if _has_decimal_literal(body) or _has_decimal_cast(body):
                continue
            # 含 AVG 的除法按小数返回，跳过避免误报
            operands = _ratio_operands(body)
            if operands is not None:
                _num, _den, num_info, den_info = operands
                if num_info.get("agg") == "AVG" or den_info.get("agg") == "AVG":
                    continue
            expr_preview = division.sql()[:180]
            label = alias or question[:20] or "（未命名列）"
            _add_issue(
                issues, seen, code="RATIO_INTEGER_DIVISION",
                column=label,
                message=(
                    f"比率列「{label}」的表达式 {expr_preview} 属于「整数 ÷ 整数」的整除写法，"
                    "达梦/MySQL 等数据库会直接截断小数，导致结果恒为 0；"
                    "请先把分子乘以 100.0（必须带小数点）再除以分母，例如 "
                    "SUM(QTY) * 100.0 / NULLIF(PLAN_QTY, 0)，"
                    "或对分子、分母显式 CAST 为 DECIMAL/DOUBLE 后再相除。"
                ),
                suggestion="分子 * 100.0 / 分母",
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("整数除法检测异常已跳过: %s", exc)
            continue


def _check_scope_ratio_metrics(
    scope: Any,
    sources: dict[str, dict[str, Any]],
    tables: list[Any],
    question: str,
    issues: list[dict[str, Any]],
    seen: set[tuple[str, str, str, str]],
) -> None:
    """对单个作用域的 SELECT 投影执行比率分母量纲与语义校验。"""
    selects = list(getattr(getattr(scope, "expression", None), "selects", None) or [])
    if not selects:
        return
    scope_tables = [
        src.get("table") for src in sources.values() if src.get("table") is not None
    ]
    referenced_names = [
        str(getattr(t, "table_name", "") or "") for t in scope_tables if getattr(t, "table_name", "")
    ]
    candidates = metric_guard.plan_like_candidates_from_tables(tables, referenced_names)
    cand_text = f"；候选分母字段：{'、'.join(candidates)}" if candidates else ""
    for sel in selects:
        try:
            if isinstance(sel, exp.Star) or isinstance(getattr(sel, "this", None), exp.Star):
                continue
            alias = str(getattr(sel, "alias", "") or "").strip()
            label = alias or (question if metric_guard.is_bounded_ratio_text(question) else "")
            if not label or not metric_guard.is_bounded_ratio_column(label, question):
                continue
            if _caliber_declares_ratio(scope_tables, label, question):
                continue
            operands = _ratio_operands(getattr(sel, "this", None))
            if operands is None:
                continue
            num_node, den_node, num_info, den_info = operands
            # 分子与分母都是计数（如完成数/总数、完成任务数/总任务数）属于合法计数比率
            if num_info.get("agg") == "COUNT" and den_info.get("agg") == "COUNT":
                continue
            expr_preview = f"{num_node.sql()} / {den_node.sql()}"[:180]
            table_label = ",".join(referenced_names[:3])
            # 规则 A：数量合计 ÷ 记录条数，量纲不一致
            if (
                num_info.get("agg") in ("SUM", "AVG")
                and num_info.get("measure_like")
                and den_info.get("agg") == "COUNT"
                and not den_info.get("distinct")
            ):
                message = (
                    f"比率列「{label}」的表达式 {expr_preview} 使用数量合计除以记录条数 COUNT，"
                    "分子是数量/金额量纲、分母是记录条数量纲，结果可能超过 100%；"
                    "请改用计划量、目标量或总量字段作为分母，并在关联明细前先按主键聚合基数表，"
                    f"避免连接扇出放大分母或分子{cand_text}。"
                )
                _add_issue(
                    issues, seen, code="RATIO_UNIT_MISMATCH",
                    table=table_label, column=label,
                    message=message, suggestion="、".join(candidates),
                )
                continue
            # 规则 B：完成度/进度类比率的分母聚合字段缺少计划/目标/总量语义
            if (
                metric_guard.is_completion_text(f"{label} {question}")
                and den_info.get("agg") in ("SUM", "AVG")
                and den_info.get("columns")
                and not den_info.get("window")
                and not den_info.get("has_subquery")
            ):
                den_fields: list[Any] = []
                unresolved = 0
                for col_node in den_node.find_all(exp.Column):
                    field_obj = _resolve_source_field(col_node, sources)
                    if field_obj is None:
                        unresolved += 1
                    else:
                        den_fields.append(field_obj)
                if not den_fields or unresolved > 0:
                    # 无法解析分母字段来源（如 CTE 派生列）时保守跳过，交给执行后结果校验兜底
                    continue
                if any(metric_guard.is_plan_like_field(f) for f in den_fields):
                    continue
                message = (
                    f"比率列「{label}」的计算表达式 {expr_preview} 中，分母聚合字段不具备计划/目标/总量语义；"
                    "完成度/进度类指标应以计划量、目标量或总量字段作分母，"
                    f"并先按主键聚合后关联明细，避免口径或数量放大错误{cand_text}。"
                )
                _add_issue(
                    issues, seen, code="RATIO_DENOMINATOR_UNBOUNDED",
                    table=table_label, column=label,
                    message=message, suggestion="、".join(candidates),
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("单投影比率口径解析异常已跳过: %s", exc)
            continue


def validate_sql_against_schema(
    ctx: Any,
    sql: str,
    *,
    check_values: bool = True,
    question: str = "",
) -> dict[str, Any]:
    """把 SQL 与数据源语义索引对照校验。

    Args:
        ctx: 数据源上下文（需提供 index() 与 execute()）。
        sql: 待校验的只读 SQL。
        check_values: 是否校验低基数列的 WHERE 比较常量。
        question: 用户原始问题，用于识别比率指标并校验分母语义（可为空）。

    Returns:
        {"checked": bool, "issues": list[dict], "reason": str}
        - checked=False 表示解析失败或索引不可用，调用方应跳过拦截（fail-open）；
        - issues 非空表示存在表/列/取值域问题或比率口径问题。
    """
    text = str(sql or "").strip()
    if not text:
        return {"checked": False, "issues": [], "reason": "SQL 为空"}
    try:
        index = ctx.index()
        tables = list(getattr(index, "tables", None) or [])
        schema_version = str(index.version()) if hasattr(index, "version") and callable(index.version) else ""
    except Exception as exc:  # noqa: BLE001
        logger.info("SQL 结构校验跳过：语义索引不可用 %s", exc)
        return {"checked": False, "issues": [], "reason": f"语义索引不可用：{exc}"}
    if not tables:
        return {"checked": False, "issues": [], "reason": "语义索引为空"}

    dialect = map_sqlglot_dialect(getattr(ctx, "dialect", ""))
    try:
        tree = sqlglot.parse_one(text, read=dialect or None)
    except Exception as exc:  # noqa: BLE001
        logger.info("SQL 结构校验跳过：sqlglot 解析失败 dialect=%s, err=%s", dialect or "default", exc)
        return {"checked": False, "issues": [], "reason": f"SQL 解析失败：{exc}"}
    if tree is None:
        return {"checked": False, "issues": [], "reason": "SQL 解析为空"}

    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    all_table_names = [str(getattr(t, "table_name", "") or "") for t in tables if getattr(t, "table_name", "")]
    # 记录已解析的列节点 -> (物理表对象, 规范列名)，供取值域校验复用
    resolved_columns: dict[int, tuple[Any, str]] = {}

    try:
        scopes = list(traverse_scope(tree))
    except Exception as exc:  # noqa: BLE001
        logger.info("SQL 结构校验跳过：作用域分析失败 %s", exc)
        return {"checked": False, "issues": [], "reason": f"作用域分析失败：{exc}"}

    for scope in scopes:
        # 1) 收集当前作用域的来源表/子查询
        # 只取当前查询实际 FROM/JOIN 的来源：sqlglot 的 scope.sources 还包含前面已定义、
        # 但本查询并未引用的 CTE，会把它们误当成查询表并触发同名列歧义误报
        scope_sources = getattr(scope, "selected_sources", None)
        if scope_sources is None:
            scope_sources = scope.sources or {}
        sources: dict[str, dict[str, Any]] = {}
        for alias, selected in scope_sources.items():
            # selected_sources 的值为 (引用节点, 来源)，兼容直接传入来源的旧结构
            source = selected[1] if isinstance(selected, tuple) else selected
            if isinstance(source, exp.Table):
                raw_name = str(source.name or "").strip()
                table_schema = ds.find_table_schema(index, raw_name)
                if table_schema is None:
                    full_name = ".".join(
                        p for p in (source.catalog, source.db, source.name) if p
                    ) or raw_name
                    suggestions = _close_matches(raw_name, all_table_names)
                    suggestion_text = f"，是否想用：{'、'.join(suggestions)}" if suggestions else ""
                    _add_issue(
                        issues, seen, code="UNKNOWN_TABLE",
                        table=full_name, column="",
                        message=(
                            f"表 {full_name} 不存在于当前数据源；可用表：{'、'.join(all_table_names[:20])}"
                            f"{suggestion_text}"
                        ),
                        suggestion="、".join(suggestions),
                    )
                    sources[str(alias).lower()] = {"kind": "table", "table": None, "unbounded": True}
                    continue
                cols_set, cols_map = _table_columns(table_schema)
                sources[str(alias).lower()] = {
                    "kind": "table", "table": table_schema,
                    "cols": cols_set, "col_map": cols_map, "unbounded": False,
                }
            else:
                cols_set, cols_map, unbounded = _source_columns(source)
                sources[str(alias).lower()] = {
                    "kind": "scope", "table": None,
                    "cols": cols_set, "col_map": cols_map, "unbounded": unbounded,
                }
        if not sources:
            continue
        # 仅显式别名可用于 GROUP BY/ORDER BY 引用；未写别名时 named_selects 会退化为列名，
        # 若直接使用会把不存在的列名误当别名放过，因此这里只取显式 alias
        output_aliases: set[str] = set()
        try:
            for sel in (scope.expression.selects or []):
                alias = str(getattr(sel, "alias", "") or "").strip().lower()
                if alias:
                    output_aliases.add(alias)
        except Exception:  # noqa: BLE001
            output_aliases = set()

        # 2) 逐个列引用做存在性/归属/歧义校验
        for column in list(scope.columns or []):
            try:
                node = column
                if isinstance(getattr(node, "this", None), exp.Star):
                    continue
                col_name = str(column.name or "").strip()
                if not col_name or col_name == "*":
                    continue
                qualifier = str(column.table or "").strip().lower()
                if qualifier:
                    source = sources.get(qualifier)
                    if source is None:
                        # 限定名不是当前作用域别名（可能是 schema 前缀等），跳过避免误报
                        continue
                    if source.get("unbounded"):
                        continue
                    table_schema = source.get("table")
                    table_display = str(getattr(table_schema, "table_name", "") or qualifier)
                    if col_name.lower() not in source.get("cols", set()):
                        all_cols = sorted(source.get("col_map", {}).values())
                        suggestions = _close_matches(col_name, all_cols)
                        # 其它表同名字段提示：帮助模型定位「用错表字段」
                        others: list[str] = []
                        for t in tables:
                            tname = str(getattr(t, "table_name", "") or "")
                            if tname == table_display:
                                continue
                            if _find_field(t, col_name) is not None:
                                others.append(f"{tname}.{col_name}")
                        other_text = f"；其它表含同名字段：{'、'.join(others[:5])}（本次查询未涉及）" if others else ""
                        suggest_text = f"；是否想用：{'、'.join(suggestions)}" if suggestions else ""
                        _add_issue(
                            issues, seen, code="UNKNOWN_COLUMN",
                            table=table_display, column=col_name,
                            message=(
                                f"列 {col_name} 不存在于表 {table_display}；该表可用字段："
                                f"{'、'.join(all_cols[:30])}{suggest_text}{other_text}"
                            ),
                            suggestion="、".join(suggestions),
                        )
                    else:
                        canonical = source.get("col_map", {}).get(col_name.lower(), col_name)
                        if table_schema is not None:
                            resolved_columns[id(column)] = (table_schema, canonical)
                else:
                    # 无限定列：在来源里查找归属
                    unbounded_exists = any(src.get("unbounded") for src in sources.values())
                    matched_sources = [
                        (alias, src) for alias, src in sources.items()
                        if col_name.lower() in src.get("cols", set())
                    ]
                    if len(matched_sources) == 1:
                        alias, src = matched_sources[0]
                        canonical = src.get("col_map", {}).get(col_name.lower(), col_name)
                        if src.get("table") is not None:
                            resolved_columns[id(column)] = (src["table"], canonical)
                    elif len(matched_sources) > 1 and len(sources) > 1:
                        owners = [
                            str(getattr(src.get("table"), "table_name", "") or alias)
                            for alias, src in matched_sources
                        ]
                        # 指明所在 CTE，便于定位和自动修复；主查询不额外加前缀
                        parent = getattr(getattr(scope, "expression", None), "parent", None)
                        where = (
                            f"CTE {parent.alias} 中"
                            if isinstance(parent, exp.CTE) and getattr(parent, "alias", "")
                            else ""
                        )
                        _add_issue(
                            issues, seen, code="AMBIGUOUS_COLUMN",
                            column=col_name, table=",".join(owners),
                            message=(
                                f"{where}列 {col_name} 在多个查询表中都存在（{'、'.join(owners)}），"
                                f"请使用表别名限定，例如 <别名>.{col_name}"
                            ),
                        )
                    elif len(matched_sources) == 0:
                        if col_name.lower() in output_aliases:
                            continue
                        if unbounded_exists:
                            # 有未知列域的来源（未登记表/派生表 *），保守跳过避免误报
                            continue
                        available: list[str] = []
                        table_names: list[str] = []
                        for src in sources.values():
                            available.extend(src.get("col_map", {}).values())
                            if src.get("table") is not None:
                                tname = str(getattr(src["table"], "table_name", "") or "")
                                if tname:
                                    table_names.append(tname)
                        suggestions = _close_matches(col_name, available)
                        suggest_text = f"；是否想用：{'、'.join(suggestions)}" if suggestions else ""
                        others: list[str] = []
                        for t in tables:
                            tname = str(getattr(t, "table_name", "") or "")
                            if tname in table_names:
                                continue
                            if _find_field(t, col_name) is not None:
                                others.append(f"{tname}.{col_name}")
                        other_text = f"；其它表含同名字段：{'、'.join(others[:5])}（本次查询未涉及）" if others else ""
                        owner_text = (
                            f"表 {table_names[0]}" if len(table_names) == 1
                            else f"本次查询涉及的表（{'、'.join(table_names)}）"
                        ) if table_names else "本次查询涉及的表"
                        _add_issue(
                            issues, seen, code="UNKNOWN_COLUMN",
                            table=",".join(table_names), column=col_name,
                            message=(
                                f"列 {col_name} 不存在于{owner_text}；可用字段："
                                f"{'、'.join(available[:30])}{suggest_text}{other_text}"
                            ),
                            suggestion="、".join(suggestions),
                        )
            except Exception as exc:  # noqa: BLE001
                # 单列解析异常不影响其余校验，保守跳过
                logger.debug("列校验异常已跳过: %s", exc)
                continue

        # 2.5) 比率指标口径校验：数量合计/记录条数量纲、完成度分母语义与整数除法风险
        if bool(getattr(topic_config, "TOPIC_METRIC_GUARD_ENABLED", True)):
            try:
                _check_scope_ratio_metrics(scope, sources, tables, question, issues, seen)
            except Exception as exc:  # noqa: BLE001
                logger.debug("比率口径校验异常已跳过: %s", exc)
            try:
                _check_scope_integer_division(scope, question, issues, seen)
            except Exception as exc:  # noqa: BLE001
                logger.debug("整数除法检测异常已跳过: %s", exc)

    # 3) 比较常量值域校验（仅低基数列 + 字面量等值/IN）
    if check_values:
        checked_columns: set[tuple[str, str]] = set()
        max_columns = max(1, int(topic_config.TOPIC_ZERO_ROW_DIAG_MAX_COLUMNS))
        for node in tree.walk():
            comparisons: list[tuple[Any, list[str]]] = []
            if isinstance(node, exp.EQ):
                left = _unwrap(node.this)
                right = _unwrap(node.expression)
                lit_right = _literal_text(right)
                lit_left = _literal_text(left)
                if isinstance(left, exp.Column) and lit_right is not None:
                    comparisons.append((left, [lit_right]))
                elif isinstance(right, exp.Column) and lit_left is not None:
                    comparisons.append((right, [lit_left]))
            elif isinstance(node, exp.In):
                left = _unwrap(node.this)
                if isinstance(left, exp.Column):
                    literals: list[str] = []
                    for item in node.expressions or []:
                        text_value = _literal_text(item)
                        if text_value is not None:
                            literals.append(text_value)
                    if literals and len(literals) == len(node.expressions or []):
                        comparisons.append((left, literals))
            for column_node, literals in comparisons:
                resolution = resolved_columns.get(id(column_node))
                if resolution is None:
                    continue
                table_schema, canonical = resolution
                table_name = str(getattr(table_schema, "table_name", "") or "")
                field_obj = _find_field(table_schema, canonical)
                if field_obj is None or not ds.is_enum_candidate(field_obj):
                    continue
                key = (table_name.lower(), canonical.lower())
                if len(checked_columns) >= max_columns and key not in checked_columns:
                    continue
                checked_columns.add(key)
                enum_values = ds.enum_values_for(ctx, table_name, canonical, schema_version=schema_version)
                if not enum_values:
                    continue
                allowed_lower = {v.lower() for v in enum_values}
                allowed_text = "、".join(enum_values[: int(topic_config.TOPIC_SCHEMA_ENUM_MAX_VALUES)])
                for literal in literals:
                    if str(literal).lower() in allowed_lower:
                        continue
                    _add_issue(
                        issues, seen, code="VALUE_NOT_IN_DOMAIN",
                        table=table_name, column=canonical, value=literal,
                        message=(
                            f"表 {table_name} 列 {canonical} 的实际取值只有：{allowed_text}；"
                            f"条件值 '{literal}' 不在其中，请改用实际取值。"
                        ),
                        suggestion=allowed_text,
                    )

    return {"checked": True, "issues": issues, "reason": ""}
