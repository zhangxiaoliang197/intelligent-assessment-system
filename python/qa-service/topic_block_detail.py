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
    column_semantics,
    limit_clause,
    quote_ident,
    resolve_context,
)
from topic_map_layers import combine_map_block, normalize_map_block
import topic_config
import topic_hierarchy
import topic_sql_harness
from topic_refresh import apply_query_result, compute_block_hash
from topic_summary import generate_summary_text
from topic_result_infer import (
    MAP_DEGRADE_HINT,
    TRUNCATED_REASON_SOURCE,
    choose_template,
    choose_template_with_hint,
    infer_generated_result,
    resolve_row_limit,
)

logger = logging.getLogger("topic.block_detail")

PREVIEW_ROW_LIMIT = topic_config.TOPIC_PREVIEW_ROW_LIMIT
CUSTOM_SQL_MAX_ROWS = topic_config.TOPIC_CUSTOM_SQL_MAX_ROWS
EXECUTE_TIMEOUT = topic_config.TOPIC_SQL_EXEC_TIMEOUT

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


def _preview_sql(table_name: str, dialect: str, limit: int | None = None,
                 columns: list[str] | None = None) -> str:
    """按方言生成表样本查询 SQL；有字段结构时按结构顺序显式选列，保证列顺序与个数一致。"""
    if limit is None:
        limit = max(1, int(topic_config.TOPIC_PREVIEW_ROW_LIMIT))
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
        preview_timeout = max(1, int(topic_config.TOPIC_PREVIEW_TIMEOUT))
        preview_limit = max(1, int(topic_config.TOPIC_PREVIEW_ROW_LIMIT))
        try:
            rows = ctx.execute(
                _preview_sql(page["tableName"], ctx.dialect, columns=field_names or None),
                timeout=preview_timeout,
            )
        except TopicDataError:
            # 字段结构与物理表有出入时退回 SELECT *，仍按字段结构顺序投影，保证与结构页一致
            if not field_names:
                raise
            rows = ctx.execute(_preview_sql(page["tableName"], ctx.dialect), timeout=preview_timeout)
        rows = [dict(r) for r in (rows or []) if isinstance(r, dict)]
        rows = _project_preview_rows(rows, field_names)
        page["previewColumns"] = field_names or (list(rows[0].keys()) if rows else [])
        page["previewRows"] = rows[:preview_limit]
        page["rowCount"] = len(rows)
        page["previewTruncated"] = len(rows) > preview_limit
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


def build_block_detail(block: dict[str, Any], layer_id: str = "") -> dict[str, Any]:
    """组装卡片下钻弹窗所需的完整数据（表清单 + SQL），地图图层按 layerId 返回。"""
    layer_meta: list[dict[str, str]] = []
    selected_layer: dict[str, Any] | None = None
    source_block = block
    if str(block.get("type") or "") == "map":
        normalized = normalize_map_block(block)
        layers = [l for l in (normalized.get("layers") or []) if isinstance(l, dict)]
        layer_meta = [
            {"id": str(l.get("id") or ""), "name": str(l.get("name") or l.get("title") or "")}
            for l in layers
        ]
        if layers:
            selected_layer = next(
                (l for l in layers if str(l.get("id") or "") == str(layer_id or "")),
                layers[0],
            )
            source_block = {
                **normalized,
                "querySpec": selected_layer.get("querySpec") if isinstance(selected_layer.get("querySpec"), dict) else {},
            }
    qs = source_block.get("querySpec") if isinstance(source_block.get("querySpec"), dict) else {}
    if not qs or not str(qs.get("sql") or "").strip():
        raise TopicDataError("该卡片为旧版快照，缺少 SQL 定义，请重新生成")
    database_id = str(qs.get("databaseId") or "").strip()
    if not database_id:
        raise TopicDataError("该卡片未绑定数据源，请重新生成")
    ctx = resolve_context(database_id, str(qs.get("databaseName") or ""))
    # 新卡片 querySpec.sql 本身就是卡片内容对应的业务 SQL，直接展示
    stored_sql = str(qs.get("sql") or "")
    return {
        "blockId": str(source_block.get("id") or ""),
        "title": str(block.get("title") or ""),
        "sql": stored_sql,
        "sqlSource": str(qs.get("sqlSource") or "generated"),
        "sqlEditedAt": str(qs.get("sqlEditedAt") or ""),
        "tables": build_table_details(source_block, ctx),
        "layers": layer_meta,
        "selectedLayerId": str(selected_layer.get("id") or "") if selected_layer else "",
    }


def _normalize_user_sql(sql: str) -> str:
    """清理用户输入 SQL（注释、末尾分号）并返回最终文本。"""
    return _clean_sql(str(sql or "").strip())


def save_custom_sql(
    block: dict[str, Any],
    sql: str,
    layer_id: str = "",
    allow_empty: bool = False,
) -> tuple[dict[str, Any] | None, str]:
    """校验并试跑用户自定义 SQL，支持地图图层按 layerId 保存，返回更新后的板块与空错误。

    试跑返回 0 行时默认拒绝覆盖原卡片并给出诊断，需调用方显式 allow_empty=True 才保存，
    避免错误的 WHERE 条件把原本有数据的卡片清空。
    """
    normalized_block = normalize_map_block(block) if str(block.get("type") or "") == "map" else block
    layers = [dict(l) for l in (normalized_block.get("layers") or []) if isinstance(l, dict)]
    target_layer: dict[str, Any] | None = None
    target_index = -1
    if layers:
        target_index = next(
            (idx for idx, l in enumerate(layers) if str(l.get("id") or "") == str(layer_id or "")),
            0,
        )
        target_layer = layers[target_index]
        qs = target_layer.get("querySpec") if isinstance(target_layer.get("querySpec"), dict) else {}
    else:
        qs = normalized_block.get("querySpec") if isinstance(normalized_block.get("querySpec"), dict) else {}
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
        raw_meta = ctx.execute_meta(cleaned, timeout=max(1, int(topic_config.TOPIC_SQL_EXEC_TIMEOUT)))
    except TopicDataError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001
        return None, f"SQL 执行失败：{str(exc)[:300]}"
    raw_rows = raw_meta.get("rows") or []
    if not raw_rows and not allow_empty:
        diagnosis = topic_sql_harness.zero_row_diagnosis(ctx, cleaned)
        detail = f"（诊断：{diagnosis}）" if diagnosis else ""
        logger.info(
            "自定义 SQL 返回 0 行，已阻止覆盖原卡片: block=%s, diagnosis=%s",
            block.get("id"), diagnosis[:200],
        )
        return None, (
            "EMPTY_RESULT: SQL 执行成功但返回 0 行结果，未覆盖原卡片"
            f"{detail}。请检查 WHERE 条件取值是否与数据库实际值一致；"
            "确认要保存空结果时请再次确认。"
        )

    existing_type = str(block.get("type") or block.get("template") or "")
    template_hint = existing_type if existing_type in (
        "map", "bar", "bar_h", "bar_multi", "bar_stack", "combo", "line",
        "pie", "scatter", "table", "metric", "radar", "summary",
    ) else None
    question = str(normalized_block.get("title") or qs.get("question") or "分析结果")
    index: SchemaIndex | None = None
    try:
        index = ctx.index()
    except Exception:  # noqa: BLE001
        index = None
    # 层级展开：符合父子两层契约时按父级行推断展示列，再把完整父子行写回结果
    hierarchy, _hierarchy_error = topic_hierarchy.parse_hierarchy_rows(raw_rows)
    inference_rows = topic_hierarchy.prepare_inference_rows(hierarchy, raw_rows)
    raw_columns = [str(k) for k in inference_rows[0].keys()] if inference_rows and isinstance(inference_rows[0], dict) else []
    roles, meanings, types = column_semantics(index, raw_columns) if index is not None else ({}, {}, {})
    params = qs.get("params") if isinstance(qs.get("params"), dict) else {}
    max_rows = resolve_row_limit(
        template_hint,
        params,
        map_limit=int(topic_config.TOPIC_CUSTOM_SQL_MAP_MAX_POINTS),
        normal_limit=int(topic_config.TOPIC_CUSTOM_SQL_MAX_ROWS),
    )
    if hierarchy:
        max_rows = topic_hierarchy.expand_row_limit(max_rows)
    result = infer_generated_result(
        inference_rows,
        template_hint,
        question,
        max_rows=max_rows,
        column_roles=roles,
        column_meanings=meanings,
        column_types=types,
    )
    result["maxRows"] = max_rows
    if raw_meta.get("truncated"):
        result["truncated"] = True
        result["truncatedLimit"] = max_rows
        if not result.get("truncatedReason"):
            result["truncatedReason"] = TRUNCATED_REASON_SOURCE
    dimension = str(params.get("dimension") or "")

    if not result.get("rows") and not result.get("columns"):
        # 用户 SQL 执行成功但无数据：保持看板卡片（空表格）而不是退化为文本板块
        result["result_kind"] = "list"
        result["forced_template"] = "table"
        template = "table"
        template_note = ""
    else:
        template, template_note = choose_template_with_hint(result, template_hint, dimension)
        if template == "text":
            template = "table"
        result["forced_template"] = template
    degrade_hint = ""
    if template_hint == "map" and result.get("result_kind") != "geo":
        # 与生成链路保持一致：地图 SQL 缺坐标统一降级表格并提示原因
        template = "table"
        result["forced_template"] = "table"
        degrade_hint = MAP_DEGRADE_HINT
    elif template_note:
        degrade_hint = template_note
    if hierarchy and template not in topic_hierarchy.SUPPORTED_EXPAND_TEMPLATES:
        coerced, coerce_hint = topic_hierarchy.coerce_supported_template(template)
        template = coerced
        result["forced_template"] = template
        degrade_hint = degrade_hint or coerce_hint
    if hierarchy:
        result = topic_hierarchy.apply_hierarchy_to_result(result, hierarchy, raw_rows)
        result["forced_template"] = template

    result["title"] = normalized_block.get("title") or result.get("title") or "分析结果"
    try:
        tables = extract_sql_tables(cleaned, index) if index is not None else []
    except Exception:  # noqa: BLE001
        tables = []

    result_mapping: dict[str, Any] = {
        "columns": result.get("columns") or [],
        "xField": result.get("x_field", ""),
        "yField": result.get("y_field", ""),
        "unit": result.get("unit", ""),
        "template": template,
        "resultKind": result.get("result_kind") or "numeric",
        "title": result.get("title") or "",
    }
    geo_fields = result.get("geo_fields")
    if result.get("result_kind") == "geo" and isinstance(geo_fields, dict) and geo_fields:
        result_mapping["geoFields"] = dict(geo_fields)

    new_qs = dict(qs)
    new_qs.update({
        "sql": cleaned,
        "sqlSource": "custom",
        "tables": tables,
        "template": template,
        "sqlEditedAt": datetime.now().isoformat(timespec="seconds"),
        "resultMapping": result_mapping,
    })
    if hierarchy:
        new_qs["expandable"] = dict(hierarchy.get("config") or {})
    else:
        new_qs.pop("expandable", None)

    base: dict[str, Any] = {
        **normalized_block,
        "type": template,
        "template": template,
        "title": result["title"],
        "querySpec": new_qs,
        "intent": normalized_block.get("intent") if isinstance(normalized_block.get("intent"), dict) else {},
    }
    base.pop("hint", None)
    updated = apply_query_result(base, result, params)
    updated["id"] = normalized_block.get("id")
    updated["title"] = result["title"]
    if isinstance(normalized_block.get("layout"), dict):
        updated["layout"] = dict(normalized_block["layout"])
    # apply_query_result 已按最终模板重建 config 与 resultMapping（含多指标扩展字段），回写到 new_qs
    applied_mapping = (updated.get("querySpec") or {}).get("resultMapping")
    if isinstance(applied_mapping, dict) and applied_mapping:
        new_qs["resultMapping"] = dict(applied_mapping)
    updated["querySpec"] = new_qs
    updated["source"] = f"业务库 · {ctx.database_name} · 自定义 SQL"
    updated["query"] = str(normalized_block.get("query") or qs.get("question") or "")
    updated["stale"] = False
    updated["refreshError"] = ""
    if str(updated.get("type") or "") == "summary":
        # 文字总结卡片保存自定义 SQL 后，按新结果重新生成文字正文
        updated["text"] = generate_summary_text(
            question=str(new_qs.get("question") or updated.get("query") or ""),
            rows=updated.get("rows") or [],
            columns=updated.get("columns") or [],
            title=str(updated.get("title") or ""),
        )
    if degrade_hint:
        updated["hint"] = degrade_hint
        updated.pop("layers", None)
    elif target_layer is not None and updated.get("type") == "map":
        # 更新对应图层后重新合并为多图层地图板块
        new_layer = dict(target_layer)
        new_layer.update({
            "querySpec": new_qs,
            "geoPoints": updated.get("geoPoints") or [],
            "routes": updated.get("routes") or [],
            "areas": updated.get("areas") or [],
            "circles": updated.get("circles") or [],
            "truncated": bool(updated.get("truncated")),
            "rowCount": int(updated.get("rowCount") or len(updated.get("geoPoints") or [])),
            "refreshedAt": str(updated.get("refreshedAt") or ""),
            "stale": False,
            "refreshError": "",
            "source": updated.get("source") or target_layer.get("source") or "",
        })
        if target_index >= 0:
            layers[target_index] = new_layer
        updated = combine_map_block(updated, layers)
        updated["querySpec"] = layers[0].get("querySpec") or new_qs
    elif updated.get("type") == "map":
        updated = normalize_map_block(updated)
    updated["dataHash"] = compute_block_hash(updated)
    logger.info(
        "自定义 SQL 保存成功 block=%s, layer=%s, tables=%s, rows=%s, template=%s",
        block.get("id"), layer_id or "-", tables, result.get("row_count"), template,
    )
    return updated, ""
