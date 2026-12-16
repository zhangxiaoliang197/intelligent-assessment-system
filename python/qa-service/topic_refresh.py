"""专题板块批量刷新服务。

文件定位：qa-service 专题定制模块的自动刷新编排层。
作用：
    1. 读取板块的 querySpec，按板块各自绑定的数据源重新执行查询；
    2. 统一把查询结果写回板块数据字段并计算 dataHash，用于前端判断是否变化；
    3. 单个板块失败不影响其他板块，保留上次数据由前端展示；
    4. 生成 SQL 类板块在执行失败或数据结构变化时尝试重新生成一次 SQL。

说明：
    本模块只负责执行与结果归一化，接口路由在 topic_api.py。
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
from typing import Any

from topic_datasource import (
    TopicDataContext,
    TopicDataError,
    column_semantics,
    resolve_context,
)
from topic_map_layers import combine_map_block, normalize_map_block
from topic_result_infer import (
    MAP_DEGRADE_HINT,
    TOPIC_MAP_MAX_POINTS,
    TOPIC_MAX_ROWS,
    build_geo_result,
    detect_geo_columns,
    make_result_title,
)
from topic_sql_generator import generate_sql

logger = logging.getLogger("topic.refresh")


def _json_hash(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def compute_block_hash(block: dict[str, Any]) -> str:
    """只对数据展示相关字段做哈希，避免 refreshedAt 等变化触发误判。"""
    payload = {
        "type": block.get("type"),
        "rows": block.get("rows"),
        "geoPoints": block.get("geoPoints"),
        "routes": block.get("routes"),
        "circles": block.get("circles"),
        "value": block.get("value"),
        "unit": block.get("unit"),
    }
    return _json_hash(payload)


def _column_semantics(
    ctx: TopicDataContext,
    rows: list[dict[str, Any]],
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """按结果列名从数据源语义索引解析字段角色、含义与数据类型，供地理字段重建使用。"""
    columns = [str(k) for k in rows[0].keys()] if rows and isinstance(rows[0], dict) else []
    if not columns:
        return {}, {}, {}
    try:
        index = ctx.index()
    except Exception:  # noqa: BLE001
        return {}, {}, {}
    return column_semantics(index, columns)


def normalize_generated_result(
    rows: list[dict[str, Any]],
    mapping: dict[str, Any],
    params: dict[str, Any],
    column_roles: dict[str, str] | None = None,
    column_meanings: dict[str, str] | None = None,
    column_types: dict[str, str] | None = None,
    source_truncated: bool = False,
) -> dict[str, Any]:
    """把生成 SQL 的原始行结果按保存的 resultMapping 还原成统一结果结构。"""
    mapping = mapping or {}
    raw_columns = [str(k) for k in rows[0].keys()] if rows and isinstance(rows[0], dict) else []
    columns = list(mapping.get("columns") or [])
    if not columns:
        columns = raw_columns
    x_field = str(mapping.get("xField") or mapping.get("x_field") or (columns[0] if columns else "项目"))
    y_field = str(mapping.get("yField") or mapping.get("y_field") or (columns[1] if len(columns) > 1 else (columns[0] if columns else "数值")))
    unit = str(mapping.get("unit") or "")
    template = str(mapping.get("template") or "bar")
    result_kind = str(mapping.get("resultKind") or "numeric")
    title = str(mapping.get("title") or "")
    # 生成 SQL 可能用英文别名，这里按 mapping 保持原名；若列不存在做兜底
    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            normalized_rows.append(dict(row))
    is_map_target = result_kind == "geo" or template == "map"
    default_max = TOPIC_MAP_MAX_POINTS if is_map_target else TOPIC_MAX_ROWS
    max_rows = int(params.get("max_rows") or default_max) if isinstance(params, dict) else default_max
    truncated = source_truncated or len(normalized_rows) > max_rows
    normalized_rows = normalized_rows[:max_rows]

    # 地图板块：按保存的坐标字段（或语义注解兜底）从最新行数据重建点位
    if is_map_target:
        lookup_cols = raw_columns or columns
        question = str(mapping.get("question") or (params or {}).get("question") or title or "")
        geo_fields = mapping.get("geoFields") if isinstance(mapping.get("geoFields"), dict) else {}
        lng_field = str(geo_fields.get("lng") or mapping.get("lngField") or "")
        lat_field = str(geo_fields.get("lat") or mapping.get("latField") or "")
        name_field = str(geo_fields.get("name") or mapping.get("nameField") or "")
        if not (lng_field and lat_field and lng_field in lookup_cols and lat_field in lookup_cols):
            lng_field, lat_field = detect_geo_columns(
                lookup_cols, column_roles, column_meanings, question, column_types,
            )
            name_field = ""
        if lng_field and lat_field:
            geo = build_geo_result(
                normalized_rows,
                lookup_cols,
                lng_field,
                lat_field,
                question,
                truncated,
                name_col=name_field or None,
                meanings=column_meanings,
            )
            if geo is not None:
                geo["title"] = title or geo.get("title") or ""
                return geo
        # 拿不到坐标时降级为表格明细，避免地图卡片刷新后空白
        return {
            "ok": True,
            "rows": normalized_rows,
            "columns": lookup_cols,
            "x_field": lookup_cols[0] if lookup_cols else "项目",
            "y_field": lookup_cols[1] if len(lookup_cols) > 1 else (lookup_cols[0] if lookup_cols else "数值"),
            "unit": unit,
            "title": title or make_result_title(question),
            "result_kind": "list",
            "forced_template": "table",
            "geo_points": [],
            "geo_routes": [],
            "geo_circles": [],
            "truncated": truncated,
            "row_count": len(normalized_rows),
        }

    return {
        "ok": True,
        "rows": normalized_rows,
        "columns": columns,
        "x_field": x_field,
        "y_field": y_field,
        "unit": unit,
        "title": title,
        "result_kind": result_kind,
        "forced_template": template,
        "geo_points": [],
        "geo_routes": [],
        "geo_circles": [],
        "geo_params": {},
        "truncated": truncated,
        "row_count": len(normalized_rows),
    }


def apply_query_result(
    block: dict[str, Any],
    result: dict[str, Any],
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把统一查询结果写回板块数据字段并重新计算 dataHash。"""
    out = copy.deepcopy(block)
    result_kind = result.get("result_kind") or "numeric"
    rows = result.get("rows") or []
    forced_template = result.get("forced_template")
    title = result.get("title") or out.get("title") or "分析结果"

    if result_kind == "geo" or result.get("geo_points") or result.get("geo_routes"):
        out["type"] = "map"
        out["template"] = "map"
        out["title"] = title
        out["geoPoints"] = result.get("geo_points") or []
        out["routes"] = result.get("geo_routes") or []
        out["circles"] = result.get("geo_circles") or []
        out["rows"] = []
        out["columns"] = []
        out.pop("config", None)
        out["rowCount"] = len(out["geoPoints"])
        out["truncated"] = bool(result.get("truncated"))
        out["hint"] = out.get("hint", "") if out.get("hint") else ""
    elif result_kind == "list":
        out["type"] = "table"
        out["template"] = "table"
        out["title"] = title
        out["rows"] = rows
        out["columns"] = list(result.get("columns") or (list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []))
        out["rowCount"] = int(result.get("row_count") or len(rows))
        out["truncated"] = bool(result.get("truncated"))
        out.pop("geoPoints", None)
        out.pop("routes", None)
        out.pop("circles", None)
        out.pop("layers", None)
    else:
        existing_type = out.get("type")
        if result_kind == "status":
            target_type = forced_template or "pie"
        elif forced_template:
            target_type = forced_template
        elif existing_type in ("bar", "line", "pie", "table", "metric", "map", "radar"):
            target_type = existing_type
        else:
            target_type = "bar"
        # 指标卡类：单行结果
        if target_type == "metric":
            out["type"] = "metric"
            out["template"] = "metric"
            out["title"] = title
            first = rows[0] if rows else {}
            y_field = result.get("y_field") or "数值"
            out["value"] = first.get(y_field) if isinstance(first, dict) else None
            out["unit"] = result.get("unit", "")
            if len(rows) > 1:
                extra_parts = []
                for r in rows[1:]:
                    if isinstance(r, dict):
                        label = r.get(result.get("x_field") or "阵营") or r.get("项目") or ""
                        extra_parts.append(f"{label} {r.get(y_field, '')}")
                out["extra"] = " / ".join(extra_parts)
            out.pop("rows", None)
            out.pop("columns", None)
        else:
            out["type"] = target_type
            out["template"] = target_type
            out["title"] = title
            out["rows"] = rows
            columns = list(result.get("columns") or (list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []))
            out["columns"] = columns
            x_field = result.get("x_field") or (columns[0] if columns else "项目")
            y_field = result.get("y_field") or (columns[1] if len(columns) > 1 else "数值")
            out["config"] = {
                "xField": x_field,
                "yField": y_field,
                "unit": result.get("unit", ""),
            }
            out["rowCount"] = int(result.get("row_count") or len(rows))
            out["truncated"] = bool(result.get("truncated"))
            if result_kind == "index" or not rows:
                out["hint"] = out.get("hint", "") if out.get("hint") else ""
        out.pop("geoPoints", None) if not result.get("geo_points") else None

    out["refreshedAt"] = out.get("refreshedAt") or ""
    out["stale"] = False
    out["refreshError"] = ""
    out["dataHash"] = compute_block_hash(out)

    query_spec = out.get("querySpec")
    if isinstance(query_spec, dict):
        mapping = {
            "columns": out.get("columns") or [],
            "xField": (out.get("config") or {}).get("xField", result.get("x_field", "")),
            "yField": (out.get("config") or {}).get("yField", result.get("y_field", "")),
            "unit": result.get("unit", ""),
            "template": out.get("template") or out.get("type"),
            "resultKind": result_kind if result_kind != "list" else "list",
            "title": out.get("title", ""),
        }
        if result.get("result_kind") == "geo":
            mapping["columns"] = []
        query_spec["resultMapping"] = {**(query_spec.get("resultMapping") or {}), **mapping}
        if result.get("geo_params"):
            query_spec["geoParams"] = result["geo_params"]
    return out


def _refresh_generated(block: dict[str, Any], ctx: TopicDataContext) -> tuple[dict[str, Any], str]:
    qs = block.get("querySpec") or {}
    sql = str(qs.get("sql") or "").strip()
    question = str(qs.get("question") or block.get("query") or "").strip()
    if not sql:
        raise TopicDataError("板块缺少可执行 SQL")
    mapping = qs.get("resultMapping") or {}
    params = qs.get("params") or {}
    template_hint = str(mapping.get("template") or "") or None
    fingerprint = ctx.index().version()
    need_regen = bool(qs.get("schemaFingerprint") and qs.get("schemaFingerprint") != f"sha1:{fingerprint}")
    if need_regen and question:
        gen = generate_sql(
            question, ctx, chart_hint=template_hint,
            extra_context="请按当前数据源最新结构重新生成 SQL",
        )
        if gen.get("ok"):
            sql = gen["sql"]
            qs["sql"] = sql
            qs["schemaFingerprint"] = f"sha1:{fingerprint}"
        else:
            raise TopicDataError(f"数据源结构变化且重新生成 SQL 失败：{gen.get('error')}")
    try:
        raw_meta = ctx.execute_meta(sql, timeout=20)
    except TopicDataError as exc:
        if not question:
            raise
        gen = generate_sql(question, ctx, chart_hint=template_hint, previous_error=str(exc))
        if not gen.get("ok"):
            raise TopicDataError(f"{exc}；重新生成 SQL 也失败：{gen.get('error')}") from exc
        sql = gen["sql"]
        qs["sql"] = sql
        qs["schemaFingerprint"] = f"sha1:{fingerprint}"
        raw_meta = ctx.execute_meta(sql, timeout=20)
    raw_rows = raw_meta.get("rows") or []
    roles, meanings, types = _column_semantics(ctx, raw_rows)
    result = normalize_generated_result(
        raw_rows, mapping, params,
        column_roles=roles, column_meanings=meanings, column_types=types,
        source_truncated=bool(raw_meta.get("truncated")),
    )
    result["title"] = block.get("title") or ""
    return result, sql


def _refresh_custom(block: dict[str, Any], ctx: TopicDataContext) -> dict[str, Any]:
    """按用户自定义 SQL 重新查询，不自动改写用户 SQL。"""
    qs = block.get("querySpec") or {}
    sql = str(qs.get("sql") or "").strip()
    if not sql:
        raise TopicDataError("板块缺少可执行 SQL")
    raw_meta = ctx.execute_meta(sql, timeout=20)
    raw_rows = raw_meta.get("rows") or []
    mapping = qs.get("resultMapping") or {}
    roles, meanings, types = _column_semantics(ctx, raw_rows)
    result = normalize_generated_result(
        raw_rows, mapping, qs.get("params") or {},
        column_roles=roles, column_meanings=meanings, column_types=types,
        source_truncated=bool(raw_meta.get("truncated")),
    )
    result["title"] = block.get("title") or result.get("title") or ""
    return result


def _refresh_single_block(block: dict[str, Any]) -> dict[str, Any]:
    """刷新单个板块（单次查询定义，不含多图层编排）。"""
    qs = block.get("querySpec")
    if not isinstance(qs, dict) or not qs:
        return {
            "ok": False,
            "block": None,
            "refreshable": False,
            "error": "该板块为旧版快照，请重新生成",
        }
    database_id = str(qs.get("databaseId") or "").strip()
    if not database_id:
        return {"ok": False, "block": None, "refreshable": False, "error": "板块未绑定数据源，请重新生成"}
    try:
        ctx = resolve_context(database_id, str(qs.get("databaseName") or ""))
        source = str(qs.get("sqlSource") or "generated")
        if source == "prebuilt":
            # 历史预置卡片已废弃（Python 聚合逻辑已删除），提示重新生成
            return {
                "ok": False,
                "block": None,
                "refreshable": False,
                "error": "该板块为旧版预置卡片，已停止自动刷新，请重新生成",
            }
        if source == "custom":
            result = _refresh_custom(block, ctx)
        else:
            result, _ = _refresh_generated(block, ctx)
        new_block = apply_query_result(block, result, qs.get("params") or {})
        # 地图板块刷新后同步图层结构与降级提示
        if str(block.get("type") or "") == "map":
            if new_block.get("type") == "map":
                normalized = normalize_map_block(block)
                layers = [dict(item) for item in (normalized.get("layers") or []) if isinstance(item, dict)]
                if layers:
                    first = layers[0]
                    first.update({
                        "querySpec": new_block.get("querySpec") or first.get("querySpec") or {},
                        "geoPoints": new_block.get("geoPoints") or [],
                        "routes": new_block.get("routes") or [],
                        "areas": new_block.get("areas") or [],
                        "circles": new_block.get("circles") or [],
                        "truncated": bool(new_block.get("truncated")),
                        "rowCount": int(new_block.get("rowCount") or len(new_block.get("geoPoints") or [])),
                        "refreshedAt": str(new_block.get("refreshedAt") or ""),
                        "stale": False,
                        "refreshError": "",
                    })
                    layers[0] = first
                    new_block = combine_map_block(new_block, layers)
            else:
                new_block["hint"] = MAP_DEGRADE_HINT
                new_block.pop("layers", None)
        return {"ok": True, "block": new_block, "error": "", "refreshable": True}
    except TopicDataError as exc:
        return {"ok": False, "block": None, "refreshable": True, "error": str(exc)[:300]}
    except Exception as exc:  # noqa: BLE001
        logger.warning("刷新板块失败 block=%s: %s", block.get("id"), exc)
        return {"ok": False, "block": None, "refreshable": True, "error": f"刷新失败：{str(exc)[:200]}"}


def _refresh_map_layers(block: dict[str, Any]) -> dict[str, Any]:
    """多图层地图板块逐层刷新：单层失败保留旧数据并标 stale，不影响其他图层。"""
    normalized = normalize_map_block(block)
    layers = [dict(item) for item in (normalized.get("layers") or []) if isinstance(item, dict)]
    new_layers: list[dict[str, Any]] = []
    for layer in layers:
        pseudo = {
            "id": layer.get("id") or "",
            "type": "map",
            "template": "map",
            "title": layer.get("title") or layer.get("name") or "",
            "query": layer.get("query") or "",
            "querySpec": copy.deepcopy(layer.get("querySpec") or {}),
            "geoPoints": layer.get("geoPoints") or [],
            "routes": layer.get("routes") or [],
            "areas": layer.get("areas") or [],
            "circles": layer.get("circles") or [],
            "truncated": bool(layer.get("truncated")),
            "rowCount": int(layer.get("rowCount") or 0),
            "refreshedAt": layer.get("refreshedAt") or "",
            "stale": False,
            "refreshError": "",
        }
        res = _refresh_single_block(pseudo)
        if not res.get("ok") or not isinstance(res.get("block"), dict):
            failed = dict(layer)
            failed["stale"] = True
            failed["refreshError"] = str(res.get("error") or "刷新失败")[:200]
            logger.warning(
                "地图图层刷新失败: block=%s, layer=%s, err=%s",
                block.get("id"), layer.get("id"), failed["refreshError"],
            )
            new_layers.append(failed)
            continue
        new_block = res["block"]
        if new_block.get("type") != "map":
            # 该层 SQL 不再返回坐标：保留旧点位并标记错误，避免整张地图空白
            failed = dict(layer)
            failed["stale"] = True
            failed["refreshError"] = MAP_DEGRADE_HINT
            logger.warning(
                "地图图层刷新缺少坐标: block=%s, layer=%s", block.get("id"), layer.get("id"),
            )
            new_layers.append(failed)
            continue
        updated_layer = dict(layer)
        updated_layer.update({
            "querySpec": new_block.get("querySpec") or layer.get("querySpec") or {},
            "geoPoints": new_block.get("geoPoints") or [],
            "routes": new_block.get("routes") or [],
            "areas": new_block.get("areas") or [],
            "circles": new_block.get("circles") or [],
            "truncated": bool(new_block.get("truncated")),
            "rowCount": int(new_block.get("rowCount") or 0),
            "refreshedAt": str(new_block.get("refreshedAt") or ""),
            "stale": False,
            "refreshError": "",
        })
        new_layers.append(updated_layer)
    merged = combine_map_block(normalized, new_layers)
    logger.info(
        "地图多图层刷新完成: block=%s, layers=%s, staleLayers=%s",
        block.get("id"), len(new_layers),
        sum(1 for item in new_layers if item.get("stale")),
    )
    return {"ok": True, "block": merged, "error": "", "refreshable": True}


def refresh_block(block: dict[str, Any]) -> dict[str, Any]:
    """刷新单个板块：普通板块单查询刷新，多图层地图逐层刷新。

    Returns:
        {"ok": bool, "block": dict|None, "error": str, "refreshable": bool}
    """
    if str(block.get("type") or "") == "map":
        normalized = normalize_map_block(block)
        layers = normalized.get("layers") or []
        if isinstance(layers, list) and len(layers) >= 2:
            try:
                return _refresh_map_layers(normalized)
            except TopicDataError as exc:
                return {"ok": False, "block": None, "refreshable": True, "error": str(exc)[:300]}
            except Exception as exc:  # noqa: BLE001
                logger.warning("多图层地图刷新失败 block=%s: %s", block.get("id"), exc)
                return {"ok": False, "block": None, "refreshable": True, "error": f"刷新失败：{str(exc)[:200]}"}
        return _refresh_single_block(normalized)
    return _refresh_single_block(block)
