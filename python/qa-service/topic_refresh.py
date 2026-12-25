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
import topic_config
import topic_hierarchy
import topic_metric_guard
import topic_sql_harness
from topic_result_infer import (
    CHART_TEMPLATE_LABELS,
    MAP_DEGRADE_HINT,
    NEW_CHART_TEMPLATES,
    TRUNCATED_REASON_ROW_LIMIT,
    TRUNCATED_REASON_SOURCE,
    build_geo_result,
    build_radar_data,
    build_template_config,
    detect_geo_columns,
    make_result_title,
    new_chart_degrade_hint,
    resolve_row_limit,
    validate_template,
)
from topic_sql_generator import generate_sql
from topic_summary import generate_summary_text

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
        # 文字总结板块的正文变化也需要被前端感知
        "text": block.get("text"),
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
    map_limit: int | None = None,
    normal_limit: int | None = None,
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
    max_rows = resolve_row_limit(
        "map" if is_map_target else None,
        params,
        map_limit=map_limit,
        normal_limit=normal_limit,
    )
    exceeded = len(normalized_rows) > max_rows
    truncated = source_truncated or exceeded
    truncation_meta: dict[str, Any] = {"maxRows": max_rows}
    if truncated:
        truncation_meta["truncatedLimit"] = max_rows
        truncation_meta["truncatedReason"] = (
            TRUNCATED_REASON_ROW_LIMIT if exceeded else TRUNCATED_REASON_SOURCE
        )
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
                column_roles=column_roles,
                # 优先复用首次生成时保存的轨迹字段，保证刷新后路线分组与顺序稳定
                route_fields={
                    "group": str(geo_fields.get("group") or ""),
                    "seq": str(geo_fields.get("seq") or ""),
                    "time": str(geo_fields.get("time") or ""),
                    "type": str(geo_fields.get("type") or ""),
                },
            )
            if geo is not None:
                geo["title"] = title or geo.get("title") or ""
                geo.update(truncation_meta)
                return geo
        # 拿不到坐标时降级为表格明细，避免地图图层刷新后空白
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
            **truncation_meta,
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
        **truncation_meta,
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
    existing_type = out.get("type")
    # 文字总结：有结果模板或原卡片即文字总结时保持 summary，不被 list/geo 分支强制改成表格或地图
    is_summary_target = bool(
        forced_template == "summary"
        or (not forced_template and str(existing_type or "") == "summary")
    )
    has_geo_result = bool(
        result_kind == "geo" or result.get("geo_points") or result.get("geo_routes")
    )

    if is_summary_target and not has_geo_result:
        # 文字总结板块：保留 rows/columns/config 供数据下钻与刷新比对，正文 text 由刷新编排按数据变化重建
        out["type"] = "summary"
        out["template"] = "summary"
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
        out.pop("indicators", None)
        out.pop("series", None)
        out.pop("geoPoints", None)
        out.pop("routes", None)
        out.pop("circles", None)
        out.pop("layers", None)
        out["rowCount"] = int(result.get("row_count") or len(rows))
        out["truncated"] = bool(result.get("truncated"))
    elif result_kind == "geo" or result.get("geo_points") or result.get("geo_routes"):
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
        if result_kind == "status":
            target_type = forced_template or "pie"
        elif forced_template:
            target_type = forced_template
        elif existing_type in (
            "bar", "bar_h", "bar_multi", "bar_stack", "combo", "line", "pie",
            "scatter", "table", "metric", "map", "radar", "summary",
        ):
            target_type = existing_type
        else:
            target_type = "bar"
        degrade_hint = ""
        # 新图表模板刷新时按最新结果重新校验，条件不满足则降级柱状图并给出中文提示
        if target_type in NEW_CHART_TEMPLATES:
            check_columns = list(
                result.get("columns") or (list(rows[0].keys()) if rows and isinstance(rows[0], dict) else [])
            )
            check_result = {
                "rows": rows, "columns": check_columns, "result_kind": result_kind,
                "geo_points": [], "geo_routes": [],
            }
            if validate_template(target_type, check_result) != target_type:
                degrade_hint = new_chart_degrade_hint(target_type, rows, check_columns) or (
                    f"当前数据不满足{CHART_TEMPLATE_LABELS.get(target_type, target_type)}展示条件，已改用柱状图展示"
                )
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
            existing_cfg = out.get("config") if isinstance(out.get("config"), dict) else {}
            question = str(
                (out.get("querySpec") or {}).get("question") or out.get("query") or title or ""
            )
            if target_type in NEW_CHART_TEMPLATES:
                cfg = build_template_config(
                    target_type, rows, columns, existing_cfg,
                    question=question, unit=str(result.get("unit", "") or ""),
                )
                out["config"] = cfg
                x_field = str(cfg.get("xField") or x_field)
                y_field = str(cfg.get("yField") or y_field)
            else:
                out["config"] = {
                    "xField": x_field,
                    "yField": y_field,
                    "unit": result.get("unit", ""),
                }
            if degrade_hint:
                out["hint"] = degrade_hint
            # 雷达板块：从最新 rows 推导维度与系列（indicators/series）供前端渲染；
            # rows/columns 保留，保证刷新后可切回柱状图且 dataHash 仍由数据变化驱动
            if target_type == "radar":
                indicators, series = build_radar_data(rows, columns, x_field)
                if indicators and series:
                    out["indicators"] = indicators
                    out["series"] = series
                else:
                    # 数据形态不再满足雷达条件（数值列不足/系列过多）：降级柱状图
                    out["type"] = "bar"
                    out["template"] = "bar"
                    out["hint"] = "结果不再满足雷达图条件（需多个数值列且系列不过多），已改为柱状图"
                    out.pop("indicators", None)
                    out.pop("series", None)
            else:
                out.pop("indicators", None)
                out.pop("series", None)
            out["rowCount"] = int(result.get("row_count") or len(rows))
            out["truncated"] = bool(result.get("truncated"))
            if result_kind == "index" or not rows:
                out["hint"] = out.get("hint", "") if out.get("hint") else ""
        out.pop("geoPoints", None) if not result.get("geo_points") else None

    # 统一回写截断信息与生效上限，便于前端展示明确提示
    truncated = bool(result.get("truncated"))
    out["truncated"] = truncated
    if truncated:
        if result.get("truncatedLimit") is not None:
            out["truncatedLimit"] = int(result.get("truncatedLimit") or 0)
        if result.get("truncatedReason"):
            out["truncatedReason"] = str(result.get("truncatedReason"))
    else:
        out.pop("truncatedLimit", None)
        out.pop("truncatedReason", None)
    if result.get("maxRows"):
        out["limits"] = {"maxRows": int(result.get("maxRows") or 0)}
    out["refreshedAt"] = out.get("refreshedAt") or ""
    out["stale"] = False
    out["refreshError"] = ""
    out["dataHash"] = compute_block_hash(out)

    query_spec = out.get("querySpec")
    if isinstance(query_spec, dict):
        out_cfg = out.get("config") if isinstance(out.get("config"), dict) else {}
        mapping = {
            "columns": out.get("columns") or [],
            "xField": out_cfg.get("xField", result.get("x_field", "")),
            "yField": out_cfg.get("yField", result.get("y_field", "")),
            "unit": result.get("unit", ""),
            "template": out.get("template") or out.get("type"),
            "resultKind": result_kind if result_kind != "list" else "list",
            "title": out.get("title", ""),
        }
        for extra_key in ("yFields", "seriesField", "nameField", "barFields", "lineFields"):
            if extra_key in out_cfg:
                mapping[extra_key] = out_cfg[extra_key]
        if result.get("result_kind") == "geo":
            mapping["columns"] = []
        query_spec["resultMapping"] = {**(query_spec.get("resultMapping") or {}), **mapping}
        if result.get("geo_params"):
            query_spec["geoParams"] = result["geo_params"]
        # 层级展开配置：结果校验通过时写入 querySpec，失效时移除，前端据此显示/隐藏展开按钮
        expand_cfg = result.get("expandable")
        if isinstance(expand_cfg, dict) and expand_cfg.get("enabled"):
            query_spec["expandable"] = dict(expand_cfg)
        else:
            query_spec.pop("expandable", None)
    return out


def _refresh_generated(
    block: dict[str, Any],
    ctx: TopicDataContext,
    filter_override: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    qs = block.get("querySpec") or {}
    sql = str(qs.get("sql") or "").strip()
    question = str(qs.get("question") or block.get("query") or "").strip()
    if not sql:
        raise TopicDataError("板块缺少可执行 SQL")
    mapping = qs.get("resultMapping") or {}
    params = qs.get("params") or {}
    existing_expand = qs.get("expandable") if isinstance(qs.get("expandable"), dict) else {}
    want_expand = bool(params.get("expandable")) or bool(existing_expand.get("enabled"))
    template_hint = str(mapping.get("template") or "") or None
    fingerprint = ctx.index().version()
    need_regen = bool(qs.get("schemaFingerprint") and qs.get("schemaFingerprint") != f"sha1:{fingerprint}")
    exec_timeout = max(1, int(topic_config.TOPIC_SQL_EXEC_TIMEOUT))
    row_limit = resolve_row_limit(template_hint, params)
    if want_expand:
        row_limit = topic_hierarchy.expand_row_limit(row_limit)
    # 交互式筛选切换：强制按新筛选值重新生成 SQL（行不含筛选列时的重查路径）
    filter_param_context = ""
    if isinstance(filter_override, dict) and str(filter_override.get("value") or "").strip():
        field = str(filter_override.get("field") or "").strip()
        value = str(filter_override.get("value") or "").strip()
        filter_param_context = (
            f"筛选要求：只保留筛选列 {field} 取值为“{value}”的记录，禁止输出其他取值的数据。"
            if field else f"筛选要求：只保留符合“{value}”的记录。"
        )
        interactive = qs.get("interactiveFilter")
        if isinstance(interactive, dict):
            interactive["current"] = value
            qs["interactiveFilter"] = interactive
        logger.info(
            "交互式筛选切换触发重查: block=%s, field=%s, value=%s",
            block.get("id"), field, value,
        )
    # 首次是否需要重新生成 SQL：结构变化，或交互式筛选切换（按新取值重查）
    must_generate = bool(question) and (need_regen or bool(filter_param_context))
    max_attempts = max(1, int(topic_config.TOPIC_SQL_MAX_ATTEMPTS))
    pending_error = ""
    pending_note = ""
    raw_meta: dict[str, Any] | None = None
    for attempt in range(1, max_attempts + 1):
        if must_generate or pending_error or pending_note:
            gen = generate_sql(
                question, ctx, chart_hint=template_hint,
                previous_error=pending_error,
                previous_note=pending_note,
                previous_sql=sql if (pending_error or pending_note) else "",
                extra_context=(
                    "请按当前数据源最新结构重新生成 SQL"
                    if (need_regen and attempt == 1) else ""
                ),
                param_context=filter_param_context,
                max_rows=row_limit,
                expandable=want_expand,
            )
            if gen.get("ok"):
                sql = gen["sql"]
                qs["sql"] = sql
                qs["schemaFingerprint"] = f"sha1:{fingerprint}"
            elif filter_param_context:
                raise TopicDataError(f"筛选重查生成 SQL 失败：{gen.get('error')}")
            elif pending_error:
                raise TopicDataError(f"{pending_error}；重新生成 SQL 也失败：{gen.get('error')}")
            else:
                raise TopicDataError(f"数据源结构变化且重新生成 SQL 失败：{gen.get('error')}")
            must_generate = False
            pending_error = ""
            pending_note = ""
        try:
            raw_meta = ctx.execute_meta(sql, timeout=exec_timeout)
        except TopicDataError as exc:
            if not question:
                raise
            if attempt >= max_attempts:
                raise TopicDataError(f"{exc}；重新生成 SQL 也失败") from exc
            pending_error = str(exc)
            pending_note = ""
            continue
        raw_rows = raw_meta.get("rows") or []
        # 层级展开卡片：刷新结果仍需满足父子两层契约，不满足时反馈重试；重试用尽则保留普通结果
        if want_expand and raw_rows and question:
            hierarchy, hierarchy_error = topic_hierarchy.parse_hierarchy_rows(raw_rows)
            if not hierarchy and attempt < max_attempts:
                pending_error = ""
                pending_note = (
                    "上一次 SQL 未满足层级展开结果契约："
                    f"{hierarchy_error}。请按层级展开契约重写 SQL，同时返回父级汇总行与子级明细行。"
                )
                logger.info(
                    "专题刷新层级结果不符合契约，触发 SQL 修复重试: block=%s, attempt=%s, reason=%s",
                    block.get("id"), attempt, hierarchy_error[:200],
                )
                continue
        if want_expand and raw_rows:
            # 父级汇总校验不依赖 question：即使定时刷新没有用户问题，也要拦截父行未汇总下级的数据
            loop_hierarchy, _ = topic_hierarchy.parse_hierarchy_rows(raw_rows)
            if loop_hierarchy:
                rollup_issues = topic_hierarchy.validate_hierarchy_rollup(loop_hierarchy)
                if rollup_issues:
                    rollup_detail = topic_hierarchy.describe_hierarchy_rollup_issues(rollup_issues)
                    if question and attempt < max_attempts:
                        pending_error = ""
                        pending_note = topic_hierarchy.build_hierarchy_rollup_note(rollup_issues)
                        logger.info(
                            "专题刷新层级父级未汇总下级数据，触发 SQL 修复重试: block=%s, attempt=%s, detail=%s",
                            block.get("id"), attempt, rollup_detail,
                        )
                        continue
                    logger.warning(
                        "专题刷新层级父级未汇总下级数据，保留原有数据: block=%s, detail=%s",
                        block.get("id"), rollup_detail,
                    )
                    raise TopicDataError(
                        f"刷新结果层级汇总异常：{rollup_detail}，已保留原有数据"
                    )
        if raw_rows:
            refresh_cols = list(mapping.get("columns") or [])
            if not refresh_cols and isinstance(raw_rows[0], dict):
                refresh_cols = [str(k) for k in raw_rows[0].keys()]
            ratio_guard = topic_metric_guard.validate_result_ratios(
                raw_rows, refresh_cols, question,
            )
            if ratio_guard.get("checked") and ratio_guard.get("issues"):
                ratio_issues = ratio_guard["issues"]
                ratio_detail = topic_metric_guard.describe_ratio_issues(ratio_issues)
                if question and attempt < max_attempts:
                    ratio_candidates = topic_metric_guard.collect_plan_like_candidates(ctx)
                    pending_error = ""
                    pending_note = topic_metric_guard.build_ratio_repair_note(
                        ratio_issues, ratio_candidates,
                    )
                    logger.info(
                        "专题刷新结果比率越界，触发 SQL 修复重试: block=%s, attempt=%s, detail=%s",
                        block.get("id"), attempt, ratio_detail,
                    )
                    continue
                logger.warning(
                    "专题刷新结果比率越界，保留原有数据: block=%s, detail=%s",
                    block.get("id"), ratio_detail,
                )
                raise TopicDataError(
                    f"刷新结果比率指标超出合理范围：{ratio_detail}，已保留原有数据"
                )
            break
        # 0 行结果：诊断 WHERE 条件列的真实取值并触发修复重试；重试用尽则报错（保留旧数据）
        diagnosis = topic_sql_harness.zero_row_diagnosis(ctx, sql)
        if not question or attempt >= max_attempts:
            detail = f"诊断：{diagnosis}" if diagnosis else "未取得列取值诊断"
            raise TopicDataError(f"重新查询返回 0 行数据（已保留原有数据）：{detail}")
        logger.info(
            "专题刷新查询返回 0 行，触发 SQL 修复重试: block=%s, attempt=%s, diagnosis=%s",
            block.get("id"), attempt, diagnosis[:200],
        )
        pending_error = ""
        pending_note = (
            "上一次 SQL 执行成功但返回 0 行数据，很可能是 WHERE 条件中的常量取值与数据库实际存储值不一致。"
            "请根据诊断信息重写 WHERE 条件：描述性中文取值必须改为列的实际存储值；"
            "没有可靠依据的常量条件请直接去掉，禁止臆测。"
            + (
                f"诊断：{diagnosis}"
                if diagnosis
                else "（未能取得列取值诊断，请先简化过滤条件验证数据是否存在）"
            )
        )
    if raw_meta is None:
        raise TopicDataError("刷新查询未取得结果")
    raw_rows = raw_meta.get("rows") or []
    hierarchy = None
    if want_expand and raw_rows:
        hierarchy, _hierarchy_error = topic_hierarchy.parse_hierarchy_rows(raw_rows)
        if hierarchy:
            # 使用规范化后的行（层级列统一小写），与 expandable.levelField 保持一致
            raw_rows = hierarchy.get("allRows") or raw_rows
        else:
            raw_rows = topic_hierarchy.strip_expand_helpers(raw_rows)
    roles, meanings, types = _column_semantics(ctx, raw_rows)
    result = normalize_generated_result(
        raw_rows, mapping, params,
        column_roles=roles, column_meanings=meanings, column_types=types,
        source_truncated=bool(raw_meta.get("truncated")),
        normal_limit=(
            topic_hierarchy.expand_row_limit(int(topic_config.TOPIC_DEFAULT_MAX_ROWS))
            if hierarchy else None
        ),
    )
    if hierarchy:
        result["expandable"] = dict(hierarchy.get("config") or {})
    else:
        result.pop("expandable", None)
    result["title"] = block.get("title") or ""
    return result, sql


def _refresh_custom(block: dict[str, Any], ctx: TopicDataContext) -> dict[str, Any]:
    """按用户自定义 SQL 重新查询，不自动改写用户 SQL。"""
    qs = block.get("querySpec") or {}
    sql = str(qs.get("sql") or "").strip()
    if not sql:
        raise TopicDataError("板块缺少可执行 SQL")
    raw_meta = ctx.execute_meta(sql, timeout=max(1, int(topic_config.TOPIC_SQL_EXEC_TIMEOUT)))
    raw_rows = raw_meta.get("rows") or []
    mapping = qs.get("resultMapping") or {}
    custom_question = str(qs.get("question") or block.get("query") or "").strip()
    custom_cols = list(mapping.get("columns") or [])
    if not custom_cols and raw_rows and isinstance(raw_rows[0], dict):
        custom_cols = [str(k) for k in raw_rows[0].keys()]
    ratio_guard = topic_metric_guard.validate_result_ratios(
        raw_rows, custom_cols, custom_question,
    )
    if ratio_guard.get("checked") and ratio_guard.get("issues"):
        ratio_detail = topic_metric_guard.describe_ratio_issues(ratio_guard["issues"])
        raise TopicDataError(
            f"刷新结果比率指标超出合理范围：{ratio_detail}，已保留原有数据"
        )
    hierarchy, _hierarchy_error = topic_hierarchy.parse_hierarchy_rows(raw_rows)
    if hierarchy:
        rollup_issues = topic_hierarchy.validate_hierarchy_rollup(hierarchy)
        if rollup_issues:
            rollup_detail = topic_hierarchy.describe_hierarchy_rollup_issues(rollup_issues)
            raise TopicDataError(
                f"刷新结果层级汇总异常：{rollup_detail}，已保留原有数据"
            )
        raw_rows = hierarchy.get("allRows") or raw_rows
    roles, meanings, types = _column_semantics(ctx, raw_rows)
    result = normalize_generated_result(
        raw_rows, mapping, qs.get("params") or {},
        column_roles=roles, column_meanings=meanings, column_types=types,
        source_truncated=bool(raw_meta.get("truncated")),
        map_limit=int(topic_config.TOPIC_CUSTOM_SQL_MAP_MAX_POINTS),
        normal_limit=(
            topic_hierarchy.expand_row_limit(int(topic_config.TOPIC_CUSTOM_SQL_MAX_ROWS))
            if hierarchy else int(topic_config.TOPIC_CUSTOM_SQL_MAX_ROWS)
        ),
    )
    if hierarchy:
        result["expandable"] = dict(hierarchy.get("config") or {})
    else:
        result.pop("expandable", None)
    result["title"] = block.get("title") or result.get("title") or ""
    return result


def _refresh_single_block(
    block: dict[str, Any],
    filter_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """刷新单个板块（单次查询定义，不含多图层编排），filter_override 存在时按筛选新取值重查。"""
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
            result, _ = _refresh_generated(block, ctx, filter_override)
        new_block = apply_query_result(block, result, qs.get("params") or {})
        # 文字总结板块：仅当查询结果变化或正文缺失时用新数据重建文字，避免定时刷新重复调用大模型
        if str(new_block.get("type") or "") == "summary":
            old_hash = compute_block_hash(block)
            new_hash = compute_block_hash(new_block)
            has_text = bool(str(new_block.get("text") or "").strip())
            if old_hash != new_hash or not has_text:
                question = str(
                    (new_block.get("querySpec") or {}).get("question")
                    or new_block.get("query")
                    or ""
                )
                new_block["text"] = generate_summary_text(
                    question=question,
                    rows=new_block.get("rows") or [],
                    columns=new_block.get("columns") or [],
                    title=str(new_block.get("title") or ""),
                )
                new_block["dataHash"] = compute_block_hash(new_block)
                logger.info(
                    "文字总结刷新重建正文: block=%s, dataChanged=%s, rows=%s, chars=%s",
                    new_block.get("id"), old_hash != new_hash, len(new_block.get("rows") or []),
                    len(str(new_block.get("text") or "")),
                )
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


def refresh_block(block: dict[str, Any], filter_override: dict[str, Any] | None = None) -> dict[str, Any]:
    """刷新单个板块：普通板块单查询刷新，多图层地图逐层刷新。

    Args:
        filter_override: 交互式筛选切换覆盖 {"field": 列名, "value": 取值}；
            多图层地图不支持筛选切换，传入时忽略并记录日志。

    Returns:
        {"ok": bool, "block": dict|None, "error": str, "refreshable": bool}
    """
    if str(block.get("type") or "") == "map":
        normalized = normalize_map_block(block)
        layers = normalized.get("layers") or []
        if isinstance(layers, list) and len(layers) >= 2:
            if filter_override:
                logger.info(
                    "多图层地图暂不支持筛选切换，忽略 filter_override: block=%s, value=%s",
                    block.get("id"), filter_override.get("value"),
                )
            try:
                return _refresh_map_layers(normalized)
            except TopicDataError as exc:
                return {"ok": False, "block": None, "refreshable": True, "error": str(exc)[:300]}
            except Exception as exc:  # noqa: BLE001
                logger.warning("多图层地图刷新失败 block=%s: %s", block.get("id"), exc)
                return {"ok": False, "block": None, "refreshable": True, "error": f"刷新失败：{str(exc)[:200]}"}
        return _refresh_single_block(normalized, filter_override)
    return _refresh_single_block(block, filter_override)
