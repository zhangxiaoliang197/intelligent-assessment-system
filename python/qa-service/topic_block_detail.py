"""文件定位：专题定制卡片的数据表识别、表结构与样本预览、自定义 SQL 校验保存服务。

作用：
    1. 从卡片 SQL 中识别涉及的数据表，并组装表结构 + 前 20 行样本数据；
    2. 校验用户手动修改的 SQL（只读、单条语句）并在卡片自身数据源上试跑；
    3. 试跑成功后把结果推断为板块数据与查询定义，返回更新后的板块。

说明：
    本模块只负责卡片级取数与校验，HTTP 接口与持久化在 topic_api.py。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from agents.text_to_sql import _clean_sql, _validate_sql
from topic_datasource import (
    SchemaIndex,
    TableSchema,
    TopicDataContext,
    TopicDataError,
    limit_clause,
    quote_ident,
    resolve_context,
)
from topic_refresh import apply_query_result, compute_block_hash
from topic_result_infer import choose_template, infer_generated_result

logger = logging.getLogger("topic.block_detail")

PREVIEW_ROW_LIMIT = 20
CUSTOM_SQL_MAX_ROWS = 500
EXECUTE_TIMEOUT = 30

_TABLE_REF_RE = re.compile(r"(?i)\b(?:from|join)\s+([`\"\[\]A-Za-z0-9_$.\u4e00-\u9fff]+)")
_CTE_RE = re.compile(r"(?i)(?:with|,)\s*([`\"\[\]A-Za-z0-9_$]+)\s+as\s*\(")


def _normalize_ident(raw: str) -> str:
    """去除标识符两侧引号并返回原始写法（保留 schema 前缀）。"""
    return str(raw or "").strip().strip("`\"[]")


def _find_index_table(index: SchemaIndex, ident: str) -> TableSchema | None:
    """在数据集语义索引中按表名匹配（兼容 schema.table 前缀与大小写）。"""
    target = _normalize_ident(ident).lower()
    if not target:
        return None
    last = target.split(".")[-1]
    for table in index.tables:
        name = str(table.table_name or "").lower()
        if name == target or name.split(".")[-1] == last:
            return table
    return None


def extract_sql_tables(sql: str, index: SchemaIndex) -> list[str]:
    """从 SQL 中识别涉及的数据表，返回按数据集索引规范化的表名列表。"""
    text = str(sql or "")
    if not text.strip():
        return []
    # 去掉字符串字面量，避免字面量中的 from/join 被误识别
    cleaned = re.sub(r"'(?:''|[^'])*'", " ", text)
    cte_names = {_normalize_ident(m.group(1)).lower() for m in _CTE_RE.finditer(cleaned)}
    found: list[str] = []
    for match in _TABLE_REF_RE.finditer(cleaned):
        ident = _normalize_ident(match.group(1))
        if not ident:
            continue
        last = ident.split(".")[-1]
        if last.lower() in cte_names:
            continue
        table = _find_index_table(index, ident)
        name = table.table_name if table else last
        if name not in found:
            found.append(name)
    return found


def _quote_table_name(name: str, dialect: str) -> str:
    """按方言给可能带 schema 前缀的表名逐段加引号。"""
    parts = [_normalize_ident(p) for p in str(name or "").split(".") if _normalize_ident(p)]
    return ".".join(quote_ident(p, dialect) for p in parts)


def _preview_sql(table_name: str, dialect: str, limit: int = PREVIEW_ROW_LIMIT,
                 columns: list[str] | None = None) -> str:
    """按方言生成表样本查询 SQL；有字段结构时按结构顺序显式选列，保证列顺序与个数一致。"""
    table_expr = _quote_table_name(table_name, dialect)
    if columns:
        select_list = ", ".join(quote_ident(c, dialect) for c in columns)
    else:
        select_list = "*"
    d = str(dialect or "").lower()
    if d == "sqlserver":
        return f"SELECT TOP {int(limit)} {select_list} FROM {table_expr}"
    if d in ("oracle", "dm", "dameng"):
        return f"SELECT * FROM (SELECT {select_list} FROM {table_expr}) WHERE ROWNUM <= {int(limit)}"
    return f"SELECT {select_list} FROM {table_expr}{limit_clause(d, limit)}"


def _project_preview_rows(rows: list[dict[str, Any]], columns: list[str]) -> list[dict[str, Any]]:
    """把样本行按字段结构顺序重新投影，缺失列补空值，多余列丢弃。"""
    if not columns:
        return rows
    lower_map = {c.lower(): c for c in columns}
    projected: list[dict[str, Any]] = []
    for row in rows:
        source = {str(k).lower(): v for k, v in row.items()}
        item: dict[str, Any] = {}
        for col in columns:
            item[col] = source.get(col.lower()) if col.lower() in source else source.get(lower_map.get(col.lower(), col.lower()))
        projected.append(item)
    return projected


def _build_table_page(table_name: str, index: SchemaIndex, ctx: TopicDataContext) -> dict[str, Any]:
    """组装单个数据表的弹窗页数据（结构 + 样本，列顺序与字段结构严格一致）。"""
    table = _find_index_table(index, table_name)
    page: dict[str, Any] = {
        "tableName": table.table_name if table else table_name,
        "datasetName": table.dataset_name if table else "",
        "description": table.description if table else "",
        "registered": bool(table),
        "columns": [],
        "previewColumns": [],
        "previewRows": [],
        "previewError": "",
        "rowCount": 0,
    }
    field_names: list[str] = []
    if table:
        page["columns"] = [
            {
                "name": f.name,
                "dataType": f.data_type,
                "comment": f.comment,
                "meaning": f.business_meaning or f.annotation or "",
                "role": f.role,
            }
            for f in table.fields
        ]
        field_names = [f.name for f in table.fields]
    try:
        try:
            rows = ctx.execute(
                _preview_sql(page["tableName"], ctx.dialect, columns=field_names or None),
                timeout=10,
            )
        except TopicDataError:
            # 字段结构与物理表有出入时退回 SELECT *，仍按字段结构顺序投影，保证与结构页一致
            if not field_names:
                raise
            rows = ctx.execute(_preview_sql(page["tableName"], ctx.dialect), timeout=10)
        rows = [dict(r) for r in (rows or []) if isinstance(r, dict)]
        rows = _project_preview_rows(rows, field_names)
        page["previewColumns"] = field_names or (list(rows[0].keys()) if rows else [])
        page["previewRows"] = rows[:PREVIEW_ROW_LIMIT]
        page["rowCount"] = len(rows)
    except TopicDataError as exc:
        page["previewError"] = str(exc)[:200]
        page["previewColumns"] = field_names
    except Exception as exc:  # noqa: BLE001
        page["previewError"] = f"读取样本数据失败：{str(exc)[:180]}"
        page["previewColumns"] = field_names
    return page


def build_table_details(block: dict[str, Any], ctx: TopicDataContext) -> list[dict[str, Any]]:
    """识别卡片涉及的数据表并组装每张表的展示数据。"""
    qs = block.get("querySpec") if isinstance(block.get("querySpec"), dict) else {}
    sql = str(qs.get("sql") or "")
    index = ctx.index()
    names = extract_sql_tables(sql, index)
    declared = qs.get("tables")
    if isinstance(declared, list):
        for item in declared:
            name = str(item or "").strip()
            if name and name not in names:
                names.append(name)
    return [_build_table_page(name, index, ctx) for name in names]


def build_block_detail(block: dict[str, Any]) -> dict[str, Any]:
    """组装卡片下钻弹窗所需的完整数据（表清单 + SQL）。"""
    qs = block.get("querySpec") if isinstance(block.get("querySpec"), dict) else {}
    if not qs or not str(qs.get("sql") or "").strip():
        raise TopicDataError("该卡片为旧版快照，缺少 SQL 定义，请重新生成")
    database_id = str(qs.get("databaseId") or "").strip()
    if not database_id:
        raise TopicDataError("该卡片未绑定数据源，请重新生成")
    ctx = resolve_context(database_id, str(qs.get("databaseName") or ""))
    # 新卡片 querySpec.sql 本身就是卡片内容对应的业务 SQL，直接展示
    stored_sql = str(qs.get("sql") or "")
    return {
        "blockId": str(block.get("id") or ""),
        "title": str(block.get("title") or ""),
        "sql": stored_sql,
        "sqlSource": str(qs.get("sqlSource") or "generated"),
        "sqlEditedAt": str(qs.get("sqlEditedAt") or ""),
        "tables": build_table_details(block, ctx),
    }


def _normalize_user_sql(sql: str) -> str:
    """清理用户输入 SQL（注释、末尾分号）并返回最终文本。"""
    return _clean_sql(str(sql or "").strip())


def save_custom_sql(block: dict[str, Any], sql: str) -> tuple[dict[str, Any] | None, str]:
    """校验并试跑用户自定义 SQL，成功返回更新后的板块与空错误，失败返回 (None, 中文错误)。"""
    qs = block.get("querySpec") if isinstance(block.get("querySpec"), dict) else {}
    if not qs:
        return None, "该卡片为旧版快照，缺少查询定义，无法修改 SQL"
    database_id = str(qs.get("databaseId") or "").strip()
    if not database_id:
        return None, "该卡片未绑定数据源，无法执行 SQL"

    cleaned = _normalize_user_sql(sql)
    if not cleaned:
        return None, "SQL 内容不能为空"
    body = cleaned.rstrip(";").strip()
    if ";" in body:
        return None, "SQL 校验失败：仅支持单条只读 SELECT 语句，请移除多余的多条语句"

    try:
        ctx = resolve_context(database_id, str(qs.get("databaseName") or ""))
    except TopicDataError as exc:
        return None, str(exc)

    is_valid, error_msg = _validate_sql(cleaned, ctx.dialect)
    if not is_valid:
        # 与 SQL 生成器保持一致：放行 CTE / 窗口函数中的聚合误报
        if error_msg.startswith("缺少 GROUP BY") and (
            re.search(r"\bOVER\s*\(", cleaned, flags=re.IGNORECASE)
            or cleaned.lstrip().upper().startswith("WITH")
        ):
            is_valid = True
        else:
            return None, f"SQL 校验失败：{error_msg}"

    try:
        raw_rows = ctx.execute(cleaned, timeout=EXECUTE_TIMEOUT)
    except TopicDataError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001
        return None, f"SQL 执行失败：{str(exc)[:300]}"

    existing_type = str(block.get("type") or block.get("template") or "")
    template_hint = existing_type if existing_type in ("map", "bar", "line", "pie", "table", "metric") else None
    question = str(block.get("title") or qs.get("question") or "分析结果")
    result = infer_generated_result(raw_rows, template_hint, question, max_rows=CUSTOM_SQL_MAX_ROWS)
    params = qs.get("params") if isinstance(qs.get("params"), dict) else {}
    dimension = str(params.get("dimension") or "base")

    if not result.get("rows") and not result.get("columns"):
        # 用户 SQL 执行成功但无数据：保持看板卡片（空表格）而不是退化为文本板块
        result["result_kind"] = "list"
        result["forced_template"] = "table"
        template = "table"
    else:
        template = choose_template(result, template_hint, dimension)
        if template == "text":
            template = "table"
        result["forced_template"] = template

    result["title"] = block.get("title") or result.get("title") or "分析结果"
    try:
        index = ctx.index()
        tables = extract_sql_tables(cleaned, index)
    except Exception:  # noqa: BLE001
        tables = []

    new_qs = dict(qs)
    new_qs.update({
        "sql": cleaned,
        "sqlSource": "custom",
        "tables": tables,
        "template": template,
        "sqlEditedAt": datetime.now().isoformat(timespec="seconds"),
        "resultMapping": {
            "columns": result.get("columns") or [],
            "xField": result.get("x_field", ""),
            "yField": result.get("y_field", ""),
            "unit": result.get("unit", ""),
            "template": template,
            "resultKind": result.get("result_kind") or "numeric",
            "title": result.get("title") or "",
        },
    })

    base: dict[str, Any] = {
        **block,
        "type": template,
        "template": template,
        "title": result["title"],
        "querySpec": new_qs,
        "intent": block.get("intent") if isinstance(block.get("intent"), dict) else {},
    }
    base.pop("hint", None)
    updated = apply_query_result(base, result, params)
    updated["id"] = block.get("id")
    updated["title"] = result["title"]
    if isinstance(block.get("layout"), dict):
        updated["layout"] = dict(block["layout"])
    updated["querySpec"] = new_qs
    updated["source"] = f"业务库 · {ctx.database_name} · 自定义 SQL"
    updated["query"] = str(block.get("query") or qs.get("question") or "")
    updated["stale"] = False
    updated["refreshError"] = ""
    updated["dataHash"] = compute_block_hash(updated)
    logger.info(
        "自定义 SQL 保存成功 block=%s tables=%s rows=%s",
        block.get("id"), tables, result.get("row_count"),
    )
    return updated, ""
