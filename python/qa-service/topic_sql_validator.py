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


def validate_sql_against_schema(
    ctx: Any,
    sql: str,
    *,
    check_values: bool = True,
) -> dict[str, Any]:
    """把 SQL 与数据源语义索引对照校验。

    Args:
        ctx: 数据源上下文（需提供 index() 与 execute()）。
        sql: 待校验的只读 SQL。
        check_values: 是否校验低基数列的 WHERE 比较常量。

    Returns:
        {"checked": bool, "issues": list[dict], "reason": str}
        - checked=False 表示解析失败或索引不可用，调用方应跳过拦截（fail-open）；
        - issues 非空表示存在表/列/取值域问题。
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
        sources: dict[str, dict[str, Any]] = {}
        for alias, source in (scope.sources or {}).items():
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
                        _add_issue(
                            issues, seen, code="AMBIGUOUS_COLUMN",
                            column=col_name, table=",".join(owners),
                            message=(
                                f"列 {col_name} 在多个查询表中都存在（{'、'.join(owners)}），"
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
