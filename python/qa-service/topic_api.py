"""专题定制接口（对话式，全 SQL 取数 + 意图路由 + 多轮记忆 + 自动刷新）。

文件定位：qa-service 专题定制模块的 HTTP 接口与板块生成编排层。
作用：
    1. 提供会话 CRUD、提问生成板块、专题保存/读取/删除、板块批量刷新接口；
    2. 通过 topic_datasource 绑定用户选择的数据源，彻底移除 CSV 读取与演示模式；
    3. 所有卡片数据一律通过业务 SQL 查询数据库（大模型生成 SQL 或用户自定义 SQL），
       Python 只做 SQL 执行与结果结构归一化，不做任何聚合计算；
    4. 复用评估分析公共记忆模块（agents/conversation_memory）与路由内核（agents/router_core）
       实现多轮记忆注入、意图识别和追问修订；
    5. 每个板块持久化 querySpec 与结果快照，支持自动刷新保持数据最新。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

import chat_client
from agents import conversation_memory as shared_memory
from agents.session_context import project_topic_block, _parse_metadata
from topic_datasource import (
    TopicDataContext,
    TopicDataError,
    column_semantics,
    resolve_context,
    role_fields_map,
)
from topic_block_detail import build_block_detail, extract_sql_tables, save_custom_sql
from topic_intent_router import TopicIntent, route_topic_intent
from topic_map_layers import (
    append_layer_to_map,
    make_layer_from_block,
    make_map_layer_delta,
    map_block_from_layer,
    normalize_map_block,
    slim_map_block,
)
from topic_refresh import apply_query_result, compute_block_hash, refresh_block
from topic_result_infer import MAP_DEGRADE_HINT
from topic_result_infer import (
    choose_template as _choose_template,
    infer_generated_result as _infer_generated_result,
    make_result_title as _make_result_title,
)
from topic_sql_generator import _load_llm_config as _load_sql_llm_config
from topic_sql_generator import _post_llm, generate_sql

logger = logging.getLogger("topic.api")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOPIC_DIR = os.path.join(BASE_DIR, "data", "topics")
SESSION_TYPE = "topic"

router = APIRouter(prefix="/topic", tags=["专题定制"])

CHART_KEYWORDS: list[tuple[str, list[str]]] = [
    ("map", ["地图", "态势图", "上图"]),
    ("pie", ["饼", "占比", "构成", "比例"]),
    ("line", ["折线", "趋势", "走势", "变化"]),
    ("table", ["表", "明细", "清单", "列表"]),
    ("bar", ["柱", "条形", "对比", "排名"]),
    ("metric", ["指数", "数值", "多少", "得分"]),
]
RANKING_WORDS = ("最多", "最少", "最高", "最低", "最差", "最好", "最强", "最弱",
                 "排名", "排序", "前几", "谁最", "哪个基地最", "最紧张", "最短",
                 "最不足", "最严重", "排行", "哪个最")
ASC_WORDS = ("最紧张", "最少", "最低", "最差", "最弱", "最短", "最不足")
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "两": 2}
TOP_N_RE = re.compile(r"前\s*([0-9]+|[一二三四五六七八九十两])\s*(?:个|名|项|位|类|种|条)?")
UNSUPPORTED_RULES: list[tuple[str, list[str]]] = [
    ("时间范围过滤", ["之后", "之前", "以后", "以前", "以来", "截至", "截止", "最近", "过去"]),
    ("按具体机型筛选", ["j-20", "j-16", "j-10", "f-35", "f-16", "h-6k", "kj-500", "歼-20", "歼-16", "歼-10"]),
    ("统计聚合（标准差/同比/环比等）", ["标准差", "方差", "中位数", "同比", "环比", "增长率", "均值", "平均值", "求和", "总计", "累计"]),
]
CHAT_WORDS = ("你好", "您好", "谢谢", "在吗", "再见", "你是谁", "你能做什么", "怎么用", "帮助")
DIM_KEYWORDS: list[tuple[str, list[str]]] = [
    ("type", ["机型", "机种", "型号", "j-20", "j-16", "j-10", "f-35", "f-16", "按飞机"]),
    ("date", ["日期", "每天", "每日", "逐日", "趋势", "走势", "变化", "时间"]),
    ("base", ["基地", "机场", "各场站"]),
]
SIDE_LABELS = {"red": "红方", "blue": "蓝方", "both": "红蓝双方"}


# ─────────────────────────── 规则解析辅助 ───────────────────────────

def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _detect_side_explicit(query: str) -> str | None:
    red_hit = any(k in query for k in ("红方", "我方", "己方", "红军"))
    blue_hit = any(k in query for k in ("蓝方", "敌方", "对手", "对方", "蓝军"))
    if any(k in query for k in ("红蓝", "双方", "两边", "各方")) or (red_hit and blue_hit):
        return "both"
    if blue_hit:
        return "blue"
    if red_hit:
        return "red"
    if "对比" in query:
        return "both"
    return None


def _detect_side(query: str) -> str:
    """提取问题中的阵营线索，未提及时返回空串，不再默认强制红方。"""
    return _detect_side_explicit(query) or ""


def _detect_dimension_explicit(query: str) -> str | None:
    q = query.lower()
    for key, words in DIM_KEYWORDS:
        if any(w in q for w in words):
            return key
    return None


def _detect_dimension(query: str) -> str:
    return _detect_dimension_explicit(query) or "base"


def _detect_template_hint(query: str) -> str | None:
    q = query.lower()
    for tpl, words in CHART_KEYWORDS:
        if any(w in q for w in words):
            return tpl
    return None


def _asks_ranking(query: str) -> bool:
    return any(word in query for word in RANKING_WORDS)


def _top_n(query: str) -> int | None:
    match = TOP_N_RE.search(query or "")
    if not match:
        return None
    token = match.group(1)
    value = int(token) if token.isdigit() else CN_NUM.get(token, 0)
    return value if 1 <= value <= 20 else None


def _unsupported_notes(query: str, intent: dict[str, Any]) -> list[str]:
    q = query.lower()
    return [label for label, words in UNSUPPORTED_RULES if any(w.lower() in q for w in words)]


# ─────────────────────────── 结果后处理与模板 ───────────────────────────

def _geo_points_table(result: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in result.get("geo_points") or []:
        props = p.get("props") or {}
        row: dict[str, Any] = {"名称": p.get("name", ""), "经度": p.get("lng"), "纬度": p.get("lat")}
        for key in ("阵营", "时间", "目标", "类别", "高度(m)", "速度(km/h)"):
            if key in props:
                row[key] = props[key]
        rows.append(row)
    if rows:
        return rows
    for route in result.get("geo_routes") or []:
        pts = route.get("points") or [{}]
        rows.append({"名称": route.get("name", ""), "经度": pts[0].get("lng"),
                     "纬度": pts[0].get("lat"), "轨迹点数": len(route.get("points") or [])})
    return rows


def _make_text_block(title: str, text: str, query: str,
                     intent: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": f"blk_{uuid.uuid4().hex[:8]}",
        "type": "text",
        "template": "text",
        "title": title,
        "text": text,
        "query": query,
        "intent": intent or {},
        "refreshedAt": _now_iso(),
        "stale": False,
        "refreshError": "",
        "dataHash": "",
    }


def _build_query_spec(
    ctx: TopicDataContext,
    *,
    sql_source: str,
    question: str,
    params: dict[str, Any],
    sql: str,
    template: str,
    title: str,
    bindings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        fingerprint = f"sha1:{ctx.index().version()}"
    except Exception:
        fingerprint = ""
    try:
        tables = extract_sql_tables(sql, ctx.index())
    except Exception:  # noqa: BLE001
        tables = []
    return {
        "version": 1,
        "databaseId": ctx.database_id,
        "databaseName": ctx.database_name,
        "databaseType": ctx.database_type,
        "dialect": ctx.dialect,
        "sqlSource": sql_source,
        "question": question,
        "params": params,
        "sql": sql,
        "tables": tables,
        "bindings": bindings or {},
        "schemaFingerprint": fingerprint,
        "resultMapping": {},
        "template": template,
    }


def _assemble_block(
    *,
    ctx: TopicDataContext,
    result: dict[str, Any],
    template: str,
    query: str,
    intent: dict[str, Any],
    query_spec: dict[str, Any],
    source_suffix: str = "",
) -> dict[str, Any]:
    """把查询结果组装为板块并写入 querySpec、dataHash、意图信息。"""
    block_id = f"blk_{uuid.uuid4().hex[:8]}"
    title = result.get("title") or _make_result_title(query)
    source = f"业务库 · {ctx.database_name}" + (f" · {source_suffix}" if source_suffix else "")
    base: dict[str, Any] = {
        "id": block_id,
        "type": template,
        "template": template,
        "title": title,
        "source": source,
        "query": query,
        "intent": intent,
        "querySpec": query_spec,
        "refreshedAt": _now_iso(),
        "stale": False,
        "refreshError": "",
        "dataHash": "",
        "truncated": bool(result.get("truncated")),
    }
    notes = _unsupported_notes(query, intent)
    if result.get("result_kind") == "geo" and template != "map":
        # 用户显式要求表格/图表但指标是坐标数据：把点位摊平成表格
        rows = _geo_points_table(result)
        if rows:
            table_result = {
                **result,
                "result_kind": "list",
                "rows": rows,
                "columns": list(rows[0].keys()),
                "x_field": list(rows[0].keys())[0],
                "y_field": "",
                "forced_template": "table",
                "geo_points": [], "geo_routes": [], "geo_circles": [],
                "row_count": len(rows),
                "truncated": False,
            }
            template = "table"
            base["type"] = "table"
            base["template"] = "table"
            base["hint"] = "该指标是点位数据，已按表格展示坐标明细"
            result = table_result
        else:
            template = "map"
            base["type"] = "map"
            base["template"] = "map"
    if result.get("result_kind") != "geo" and not result.get("rows") and not result.get("geo_points"):
        text = "该指标在当前数据源下没有可用数据"
        if notes:
            text += "\n当前未实现：" + "、".join(notes)
        return _make_text_block("暂无数据", text, query, intent)
    if notes and template != "map":
        base["hint"] = "当前未实现：" + "、".join(notes) + "；结果按全量数据展示。"
    if result.get("geo_params"):
        query_spec["geoParams"] = result["geo_params"]
    query_spec["resultMapping"] = {
        "columns": result.get("columns") or [],
        "xField": result.get("x_field", ""),
        "yField": result.get("y_field", ""),
        "unit": result.get("unit", ""),
        "template": template,
        "resultKind": result.get("result_kind") or "numeric",
        "title": title,
    }
    # 地图板块保存识别出的经纬度字段，刷新时按此字段重建点位
    geo_fields = result.get("geo_fields")
    if result.get("result_kind") == "geo" and isinstance(geo_fields, dict) and geo_fields:
        query_spec["resultMapping"]["geoFields"] = dict(geo_fields)
    block = apply_query_result(base, result, query_spec.get("params") or {})
    # apply_query_result 在深拷贝上更新了 resultMapping，这里回写到 query_spec，
    # 保证落库的 resultMapping 模板/结果类型与实际卡片类型一致（自动刷新按它还原类型）。
    applied_spec = block.get("querySpec")
    if isinstance(applied_spec, dict) and isinstance(applied_spec.get("resultMapping"), dict):
        query_spec["resultMapping"] = dict(applied_spec["resultMapping"])
    query_spec["resultMapping"]["template"] = block.get("template") or block.get("type") or template
    block["id"] = block_id
    block["query"] = query
    block["intent"] = intent
    block["source"] = source
    block["querySpec"] = query_spec
    block["title"] = title
    if block.get("type") == "map":
        # 统一地图板块为图层结构，首张地图卡片即单层地图
        block = normalize_map_block(block)
    return block


# ─────────────────────────── SQL 生成取数 ───────────────────────────

def _memory_prompt_text(memory_bundle: Any, previous_block: dict[str, Any] | None,
                        previous_question: str) -> str:
    parts: list[str] = []
    if memory_bundle is not None:
        prompt_text = memory_bundle.to_prompt_text() if hasattr(memory_bundle, "to_prompt_text") else ""
        if prompt_text:
            parts.append(prompt_text)
    projection = project_topic_block(previous_block)
    if projection:
        parts.append("【上一轮板块】\n" + json.dumps(projection, ensure_ascii=False)[:1500])
    if previous_question:
        parts.append("【上一轮问题】" + previous_question[:200])
    return "\n\n".join(parts)


def _column_semantics(
    ctx: TopicDataContext,
    rows: list[dict[str, Any]],
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """从数据源语义索引解析结果列的角色、含义与数据类型，供地理识别与消歧使用。"""
    columns = [str(k) for k in rows[0].keys()] if rows and isinstance(rows[0], dict) else []
    if not columns:
        return {}, {}, {}
    try:
        index = ctx.index()
    except Exception:  # noqa: BLE001
        return {}, {}, {}
    return column_semantics(index, columns)


def _execute_meta(
    ctx: TopicDataContext,
    sql: str,
    timeout: int = 30,
) -> dict[str, Any]:
    """执行查询并返回行数据与数据源侧截断标记，兼容测试桩仅重写 execute 的情况。"""
    meta_fn = getattr(ctx, "execute_meta", None)
    if callable(meta_fn):
        try:
            return meta_fn(sql, timeout=timeout)
        except AttributeError:
            pass
    rows = ctx.execute(sql, timeout=timeout)
    return {"rows": rows, "columns": [], "truncated": False}


def _build_param_context(ctx: TopicDataContext, params: dict[str, Any]) -> str:
    """根据路由参数与数据源字段角色生成过滤/分组/排序提示，避免对无阵营字段的业务库强塞条件。"""
    parts: list[str] = []
    try:
        index = ctx.index()
    except Exception:  # noqa: BLE001
        index = None
    if index is None:
        return ""
    side = str(params.get("side") or "").strip().lower()
    if side in ("red", "blue", "both"):
        faction_fields = role_fields_map(index, "faction")
        if faction_fields:
            field_text = "、".join(
                f"{name}({table})" if table else name
                for name, table in list(faction_fields.items())[:3]
            )
            side_text = {"red": "只保留红方（我方/红军）", "blue": "只保留蓝方（敌方/蓝军）", "both": "红蓝双方都要"}.get(side, "")
            parts.append(f"阵营筛选：{side_text}，使用阵营字段：{field_text}。")
    dimension = str(params.get("dimension") or "base").strip().lower()
    if dimension == "date":
        time_fields = role_fields_map(index, "time")
        if time_fields:
            field_text = "、".join(
                f"{name}({table})" if table else name
                for name, table in list(time_fields.items())[:3]
            )
            parts.append(f"分组维度：按时间分组统计，使用时间字段：{field_text}。")
    top_n_raw = params.get("topN") if params.get("topN") is not None else params.get("top_n")
    top_n: int | None = None
    if isinstance(top_n_raw, int):
        top_n = top_n_raw
    elif isinstance(top_n_raw, str) and top_n_raw.strip().isdigit():
        top_n = int(top_n_raw.strip())
    order = str(params.get("order") or "").strip().lower()
    if top_n:
        order_text = "降序" if order != "asc" else "升序"
        parts.append(f"排序与数量：按数值{order_text}排序，只取前 {top_n} 条。")
    elif order in ("asc", "desc"):
        order_text = "降序" if order == "desc" else "升序"
        parts.append(f"排序：按数值{order_text}排列。")
    return "\n".join(parts)


def _generate_via_sql(
    *,
    question: str,
    ctx: TopicDataContext,
    query: str,
    intent: dict[str, Any],
    params: dict[str, Any],
    explicit_template: str | None,
    memory_bundle: Any,
    previous_block: dict[str, Any] | None,
    previous_question: str,
    title_question: str = "",
    session_id: str = "",
    log: bool = True,
) -> tuple[dict[str, Any] | None, str]:
    memory_text = _memory_prompt_text(memory_bundle, previous_block, previous_question)
    extra = json.dumps(project_topic_block(previous_block), ensure_ascii=False) if previous_block else ""
    param_context = _build_param_context(ctx, params)
    max_attempts = 2
    last_error = ""
    last_note = ""
    sql = ""
    raw_rows: list[dict[str, Any]] | None = None
    result: dict[str, Any] | None = None
    source_truncated = False
    for attempt in range(1, max_attempts + 1):
        gen = generate_sql(
            question,
            ctx,
            memory_text=memory_text,
            chart_hint=explicit_template or params.get("template"),
            previous_error=last_error,
            previous_note=last_note,
            extra_context=extra,
            param_context=param_context,
        )
        if not gen.get("ok"):
            last_error = str(gen.get("error") or "生成 SQL 失败")
            last_note = ""
            if log:
                logger.info(
                    "专题 SQL 生成失败: session=%s, attempt=%s, error=%s",
                    session_id, attempt, last_error[:300],
                )
            continue
        sql = str(gen.get("sql") or "")
        try:
            exec_meta = _execute_meta(ctx, sql, timeout=30)
        except TopicDataError as exc:
            last_error = str(exc)
            raw_rows = None
            last_note = ""
            if log:
                logger.info(
                    "专题 SQL 执行失败: session=%s, attempt=%s, sql=%s, error=%s",
                    session_id, attempt, sql[:1000], last_error[:300],
                )
            continue
        raw_rows = exec_meta.get("rows") or []
        source_truncated = bool(exec_meta.get("truncated"))
        roles, meanings, types = _column_semantics(ctx, raw_rows)
        result = _infer_generated_result(
            raw_rows,
            explicit_template,
            question,
            column_roles=roles,
            column_meanings=meanings,
            column_types=types,
        )
        if source_truncated:
            result["truncated"] = True
        # 目标是地图却未识别到经纬度列（多为对坐标做了聚合），带反馈再修复一次 SQL
        if (
            explicit_template == "map"
            and result.get("result_kind") != "geo"
            and attempt < max_attempts
        ):
            cols_text = "、".join(str(c) for c in (result.get("columns") or [])) or "无"
            last_error = ""
            last_note = (
                f"上一次 SQL 返回列 [{cols_text}]，未能识别出经纬度列或对坐标做了聚合。"
                "请返回逐条点位明细，直接选出经度列和纬度列并保留含 lng/lat 的列名或别名，"
                "禁止对经纬度使用 AVG、ROUND、GROUP BY 等聚合。"
            )
            if log:
                logger.info(
                    "专题地图结果缺少坐标，触发 SQL 修复重试: session=%s, attempt=%s, columns=%s",
                    session_id, attempt, cols_text,
                )
            raw_rows = None
            result = None
            sql = ""
            continue
        break
    if raw_rows is None or result is None:
        if log:
            logger.warning(
                "专题 SQL 生成或执行最终失败: session=%s, error=%s",
                session_id, (last_error or "未知错误")[:300],
            )
        return None, last_error or "SQL 生成或执行失败"
    # 卡片标题取用户原始提问并按自然断句裁剪，不直接使用大模型补全/改写后的长问题
    result["title"] = _make_result_title(title_question or query or question)
    template = _choose_template(result, explicit_template, str(params.get("dimension") or "base"))
    degrade_hint = ""
    if explicit_template == "map" and result.get("result_kind") != "geo":
        # 修复重试后仍拿不到坐标：按表格展示明细并提示原因，不再静默退化成条形图
        template = "table"
        degrade_hint = MAP_DEGRADE_HINT
    elif result.get("result_kind") == "list" and template not in ("table", "bar", "line", "pie"):
        template = "table"
    # 以最终选定模板为准，避免 apply_query_result 使用推断阶段旧模板导致卡片类型与 resultMapping 不一致
    result["forced_template"] = template
    intent = dict(intent)
    intent.update({"sqlSource": "generated"})
    query_spec = _build_query_spec(
        ctx,
        sql_source="generated",
        question=question,
        params={**params, "question": question},
        sql=sql,
        template=template,
        title=str(result.get("title") or ""),
    )
    block = _assemble_block(
        ctx=ctx,
        result=result,
        template=template,
        query=query,
        intent=intent,
        query_spec=query_spec,
        source_suffix="生成 SQL",
    )
    if degrade_hint:
        block["hint"] = degrade_hint
    if log:
        logger.info(
            "专题 SQL 生成成功: session=%s, template=%s, rows=%s, truncated=%s, kind=%s, sql=%s",
            session_id, template, len(raw_rows or []), bool(result.get("truncated")),
            result.get("result_kind"), sql[:1000],
        )
        if degrade_hint:
            logger.info("专题地图缺少坐标已降级为表格: session=%s", session_id)
    return block, ""


# ─────────────────────────── 板块修订（追问） ───────────────────────────

def _revise_previous_block(
    *,
    previous_block: dict[str, Any],
    query: str,
    ctx: TopicDataContext,
    router_intent: TopicIntent | None,
    memory_bundle: Any,
    previous_question: str,
) -> tuple[dict[str, Any] | None, str]:
    prev_qs = previous_block.get("querySpec") or {}
    if not isinstance(prev_qs, dict) or not prev_qs:
        return None, "上一板块是旧版快照，无法自动修订，请重新提问生成"
    prev_params = dict(prev_qs.get("params") or {})
    explicit_side = _detect_side_explicit(query)
    side = explicit_side or prev_params.get("side") or ""
    explicit_dim = _detect_dimension_explicit(query)
    dimension = explicit_dim or prev_params.get("dimension") or "base"
    explicit_tpl = _detect_template_hint(query)
    prev_tpl = previous_block.get("template") or previous_block.get("type")
    # 路由模板优先，规则关键词与上一板块类型依次兜底
    template_hint = (
        (router_intent.template_hint if router_intent else None)
        or explicit_tpl
        or prev_tpl
    )
    top_n = _top_n(query) or (router_intent.top_n if router_intent else None)
    order = "asc" if any(w in query for w in ASC_WORDS) else (
        router_intent.order if router_intent else prev_params.get("order")
    )
    inherited = previous_block.get("id", "")
    intent = {
        "intentType": "followup_block",
        "inheritedFromBlockId": inherited,
        "side": side,
        "dimension": dimension,
        "method": "rule+router" if router_intent else "rule",
        "routePlan": (
            router_intent.route_plan if router_intent else
            {"source": "rule", "reason": "基于上一板块修订"}
        ),
    }

    # 修订统一通过 SQL 重新生成业务查询（不在 Python 中聚合或截断结果）
    modifications: list[str] = []
    if side != (prev_params.get("side") or ""):
        modifications.append(f"只看{SIDE_LABELS.get(side, side)}")
    if dimension != (prev_params.get("dimension") or "base"):
        modifications.append({"base": "按基地分组", "type": "按机型分组", "date": "按日期分组"}.get(dimension, ""))
    if template_hint and template_hint != prev_tpl:
        modifications.append(f"用{template_hint}图表展示")
    if top_n:
        modifications.append(f"前{top_n}条")
    if order:
        modifications.append("升序排列" if order == "asc" else "降序排列")
    base_q = str(prev_qs.get("question") or previous_block.get("title") or previous_question or query)
    normalized = ""
    if router_intent and router_intent.normalized_question and router_intent.normalized_question != query:
        normalized = router_intent.normalized_question
    question = normalized or (
        f"{base_q}；修改要求：{'，'.join([m for m in modifications if m]) or query}"
    )
    params = {**prev_params, "side": side, "dimension": dimension}
    if top_n:
        params["topN"] = top_n
    if order:
        params["order"] = order
    # 卡片标题优先使用路由给出的纠正后短标题，其次使用补全问题，最后兜底原始提问
    title_source = ""
    if router_intent:
        title_source = router_intent.display_title or router_intent.normalized_question or ""
    title_source = title_source or question or query
    block, err = _generate_via_sql(
        question=question,
        ctx=ctx,
        query=query,
        intent=intent,
        params=params,
        explicit_template=template_hint,
        memory_bundle=memory_bundle,
        previous_block=previous_block,
        previous_question=previous_question,
        title_question=title_source,
    )
    return block, err


# ─────────────────────────── 板块生成主流程 ───────────────────────────

def _extract_rule_evidence(
    query: str,
    previous_block: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """提取规则特征作为意图路由的辅助线索，不再直接决定执行链路。"""
    side = _detect_side(query)
    dimension = _detect_dimension(query)
    template_hint = _detect_template_hint(query)
    rank_order = None
    if _asks_ranking(query) or any(w in query for w in ASC_WORDS):
        rank_order = "asc" if any(w in query for w in ASC_WORDS) else "desc"
    return {
        "side": side,
        "dimension": dimension,
        "templateHint": template_hint,
        "topN": _top_n(query),
        "order": rank_order,
        "isChat": any(w in query for w in CHAT_WORDS) and len(query) <= 20,
        "hasPreviousBlock": bool(previous_block),
    }


def _generate(
    query: str,
    *,
    database_id: str = "",
    database_name: str = "",
    memory_bundle: Any = None,
    previous_block: dict[str, Any] | None = None,
    previous_question: str = "",
    session_id: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """生成一个专题板块（意图识别为唯一决策入口，每轮必调路由，规则仅提供辅助线索）。"""
    query = (query or "").strip()
    if not query:
        block = _make_text_block("请输入问题", "请输入要展示的分析内容。", query)
        return block, block.get("intent") or {}

    # 数据源上下文仅做解析，不产生返回分支；未选择/不可用由路由结果与后续分支处理
    ctx: TopicDataContext | None = None
    context_error = ""
    if database_id:
        try:
            ctx = resolve_context(database_id, database_name)
        except TopicDataError as exc:
            ctx = None
            context_error = str(exc)

    # ── 1. 规则特征提取：只作为路由提示词参考线索 ──
    rule_evidence = _extract_rule_evidence(query, previous_block)

    # ── 2. 意图识别路由：每轮必调，是唯一决策入口 ──
    try:
        router_intent: TopicIntent = route_topic_intent(
            query,
            session_id=session_id,
            database_id=database_id,
            database_name=database_name,
            memory_bundle=memory_bundle,
            previous_block=previous_block,
            previous_question=previous_question,
            rule_evidence=rule_evidence,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("专题意图识别失败，返回失败提示: session=%s, err=%s", session_id, exc)
        fail_intent = {
            "intentType": "router_failed",
            "routePlan": {"source": "router", "failed": True, "reason": str(exc)[:200]},
        }
        block = _make_text_block(
            "意图识别失败",
            f"意图识别服务不可用：{exc}，请稍后重试。",
            query,
            fail_intent,
        )
        return block, fail_intent

    base_intent: dict[str, Any] = {
        "databaseId": database_id,
        "databaseName": database_name,
        "databaseType": ctx.database_type if ctx else "",
        "dialect": ctx.dialect if ctx else "",
        "side": router_intent.side,
        "dimension": router_intent.dimension,
        "displayTitle": router_intent.display_title,
    }
    rt_plan = router_intent.route_plan or {
        "source": "router", "tool": router_intent.tool,
        "confidence": router_intent.confidence, "reason": router_intent.reason,
    }
    side = router_intent.side or rule_evidence.get("side") or ""
    dimension = router_intent.dimension or rule_evidence.get("dimension") or "base"
    # 模板提示以大模型路由为准，规则关键词只在路由未给出时兜底
    explicit_tpl = router_intent.template_hint or rule_evidence.get("templateHint") or None
    query_for_sql = router_intent.normalized_question or query
    logger.info(
        "专题意图路由完成: session=%s, intent=%s, tool=%s, templateHint=%s, side=%s, dimension=%s, confidence=%s, displayTitle=%s, normalizedQuestion=%s, reason=%s",
        session_id, router_intent.intent_type, router_intent.tool,
        router_intent.template_hint or "", side, dimension,
        router_intent.confidence, router_intent.display_title or "",
        query_for_sql, router_intent.reason or "",
    )

    # ── 3. 按路由结果执行：说明 / 澄清（正文使用面向用户的 reply，不暴露内部 reason） ──
    if router_intent.tool == "topic_direct_answer" or router_intent.intent_type == "direct_answer":
        intent = {**base_intent, "intentType": "direct_answer", "routePlan": rt_plan}
        reply_text = router_intent.reply or (
            "我是专题定制助手：可以逐个提问生成可视化板块，例如「红方各基地战备完好率」「红方舰船分布」。"
            "也可以追问已有板块，如「那蓝方呢」「换成饼图」「按机型看」。"
        )
        block = _make_text_block("专题定制助手", reply_text, query, intent)
        return block, intent
    if router_intent.tool == "topic_clarify" or router_intent.intent_type == "clarify":
        intent = {**base_intent, "intentType": "clarify", "routePlan": rt_plan}
        reply_text = router_intent.reply or "问题信息不足，请补充要查询的指标、范围或分组方式。"
        block = _make_text_block("需要补充信息", reply_text, query, intent)
        return block, intent

    # ── 4. 数据源上下文不可用时，查询类意图直接返回可读提示 ──
    if ctx is None:
        intent = {**base_intent, "intentType": "clarify", "routePlan": rt_plan}
        if database_id:
            block = _make_text_block("数据源不可用", context_error or "当前数据源不可用，请更换数据源。", query, intent)
        else:
            block = _make_text_block("请选择数据源", "请先在页面顶部选择可用的数据源，再生成板块。", query, intent)
        return block, intent

    # ── 5. 按路由结果执行：修订已有板块 / 新板块统一走 SQL 生成 ──

    if router_intent.tool == "topic_block_revise":
        if not previous_block:
            intent = {**base_intent, "intentType": "clarify", "routePlan": rt_plan}
            block = _make_text_block("没有可修订的板块", "当前会话还没有可修改的板块，请先提问生成一个板块。", query, intent)
            return block, intent
        revise_intent = {
            **base_intent,
            "intentType": "followup_block",
            "routePlan": rt_plan,
        }
        block, err = _revise_previous_block(
            previous_block=previous_block,
            query=query,
            ctx=ctx,
            router_intent=router_intent,
            memory_bundle=memory_bundle,
            previous_question=previous_question,
        )
        if block:
            logger.info("专题追问修订成功: session=%s, blockId=%s", session_id, block.get("id"))
        if block:
            return block, block.get("intent", revise_intent)
        logger.info("路由选择的板块修订未成功，按补全问题走 SQL 生成器: %s", err)

    # 新板块一律通过 SQL 生成器查询数据库（Python 不做聚合计算）
    gen_intent = {**base_intent, "intentType": "new_block", "routePlan": rt_plan,
                  "normalizedQuestion": query_for_sql}
    gen_params: dict[str, Any] = {
        "side": side,
        "dimension": dimension,
        "template": explicit_tpl,
    }
    if router_intent.top_n:
        gen_params["topN"] = router_intent.top_n
    if router_intent.order:
        gen_params["order"] = router_intent.order
    block, err = _generate_via_sql(
        question=query_for_sql,
        ctx=ctx,
        query=query,
        intent=gen_intent,
        params=gen_params,
        explicit_template=explicit_tpl,
        memory_bundle=memory_bundle,
        previous_block=previous_block,
        previous_question=previous_question,
        # 标题优先使用路由纠正后的短标题，其次补全问题，最后兜底原始提问
        title_question=router_intent.display_title or query_for_sql or query,
        session_id=session_id,
    )
    if block:
        return block, block["intent"]
    fail_intent = {**gen_intent, "error": err}
    return _make_text_block("生成失败", err or "未能生成查询，请换种说法试试。", query, fail_intent), fail_intent


# ─────────────────────────── 会话接口 ───────────────────────────

class ConversationCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    title: str = Field(default="", max_length=200)
    databaseId: str = Field(default="", max_length=100)
    databaseName: str = Field(default="", max_length=200)


class ConversationRename(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    title: str = Field(min_length=1, max_length=200)


class AskRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    query: str = Field(min_length=1, max_length=500)
    databaseId: str = Field(default="", max_length=100)
    databaseName: str = Field(default="", max_length=200)


def _parse_extra_database(session: dict[str, Any]) -> tuple[str, str]:
    raw = session.get("extraData")
    extra = _parse_metadata(raw)
    return str(extra.get("databaseId") or ""), str(extra.get("databaseName") or "")


def _save_extra_database(conv_id: str, database_id: str, database_name: str) -> None:
    if not database_id:
        return
    try:
        # 合并写入，保留 extraData 中已有的画布布局等其他字段
        extra: dict[str, Any] = {}
        resp = chat_client.get_session(conv_id)
        if resp.get("success") and isinstance(resp.get("data"), dict):
            extra = _parse_metadata(resp["data"].get("extraData"))
        extra.update({"databaseId": database_id, "databaseName": database_name or ""})
        chat_client.update_session(
            conv_id,
            extraData=json.dumps(extra, ensure_ascii=False),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("保存会话数据源绑定失败: %s", exc)


def _normalize_layout_map(layouts: Any) -> dict[str, dict[str, int]]:
    """规范化画布布局映射（blockId -> {x,y,w,h}），非法项丢弃并限制数量。"""
    out: dict[str, dict[str, int]] = {}
    if not isinstance(layouts, dict):
        return out
    for key, val in layouts.items():
        if not isinstance(val, dict):
            continue
        try:
            x = int(val.get("x", 0))
            y = int(val.get("y", 0))
            w = int(val.get("w", 6))
            h = int(val.get("h", 8))
        except (TypeError, ValueError):
            continue
        w = max(3, min(12, w))
        h = max(3, min(16, h))
        x = max(0, min(12 - w, x))
        y = max(0, y)
        out[str(key)[:80]] = {"x": x, "y": y, "w": w, "h": h}
        if len(out) >= 200:
            break
    return out


def _parse_extra_layouts(session: dict[str, Any]) -> dict[str, dict[str, int]]:
    extra = _parse_metadata(session.get("extraData"))
    return _normalize_layout_map(extra.get("blockLayout")) if isinstance(extra, dict) else {}


def _apply_layout(block: dict[str, Any], layouts: dict[str, dict[str, int]]) -> dict[str, Any]:
    """把会话保存的最新画布布局应用到板块上（优先于板块快照中的旧布局）。"""
    layout = layouts.get(str(block.get("id") or ""))
    if not layout:
        return block
    return {**block, "layout": dict(layout)}


def _parse_extra_block_specs(session: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """解析会话 extraData 中保存的板块查询定义覆盖（自定义 SQL 等）。"""
    extra = _parse_metadata(session.get("extraData"))
    raw = extra.get("blockQuerySpecs") if isinstance(extra, dict) else None
    out: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        for key, value in list(raw.items())[:200]:
            if isinstance(value, dict) and isinstance(value.get("querySpec"), dict):
                out[str(key)[:80]] = value
    return out


def _apply_query_override(block: dict[str, Any], specs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """应用会话级板块查询定义覆盖；清空 dataHash 以便前端加载后立即按新 SQL 重查。"""
    spec = specs.get(str(block.get("id") or ""))
    if not isinstance(spec, dict):
        return block
    query_spec = spec.get("querySpec")
    if not isinstance(query_spec, dict) or not query_spec:
        return block
    updated = {
        **block,
        "querySpec": query_spec,
        "dataHash": "",
        "refreshedAt": spec.get("refreshedAt") or block.get("refreshedAt") or "",
    }
    layers = block.get("layers")
    if isinstance(layers, list) and layers and isinstance(layers[0], dict):
        new_layers = [dict(layer) for layer in layers]
        new_layers[0]["querySpec"] = query_spec
        updated["layers"] = new_layers
    return updated


def _parse_extra_snapshots(session: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """解析会话 extraData 中保存的板块刷新快照（blockId -> 最新完整板块）。"""
    extra = _parse_metadata(session.get("extraData"))
    raw = extra.get("blockSnapshots") if isinstance(extra, dict) else None
    out: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        for key, value in list(raw.items())[:200]:
            if isinstance(value, dict):
                out[str(key)[:80]] = value
    return out


def _save_conv_snapshots(conv_id: str, blocks: dict[str, dict[str, Any]]) -> None:
    """把刷新后的板块快照批量写入会话 extraData.blockSnapshots，保证重新打开页面仍是最新数据。"""
    if not conv_id or not blocks:
        return
    try:
        resp = chat_client.get_session(conv_id)
        if not resp.get("success") or not isinstance(resp.get("data"), dict):
            return
        extra = _parse_metadata(resp["data"].get("extraData"))
        snaps = extra.get("blockSnapshots")
        snaps = dict(snaps) if isinstance(snaps, dict) else {}
        for block_id, block in blocks.items():
            if not block_id or not isinstance(block, dict):
                continue
            snap = dict(block)
            # 布局由 blockLayout 单独管理，快照中不必重复保存
            snap.pop("layout", None)
            snap = slim_map_block(snap)
            snaps[str(block_id)[:80]] = snap
            if len(snaps) > 200:
                for old_key in list(snaps.keys())[: len(snaps) - 200]:
                    snaps.pop(old_key, None)
        extra["blockSnapshots"] = snaps
        chat_client.update_session(conv_id, extraData=json.dumps(extra, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        logger.warning("保存会话板块快照失败: conv=%s, err=%s", conv_id, exc)


def _save_conv_block_spec(conv_id: str, block_id: str, query_spec: dict[str, Any], refreshed_at: str = "") -> None:
    """把板块最新查询定义写入会话 extraData.blockQuerySpecs（不存大结果集）。"""
    try:
        resp = chat_client.get_session(conv_id)
        if not resp.get("success") or not isinstance(resp.get("data"), dict):
            return
        extra = _parse_metadata(resp["data"].get("extraData"))
        specs = extra.get("blockQuerySpecs")
        specs = dict(specs) if isinstance(specs, dict) else {}
        specs[str(block_id)] = {"querySpec": query_spec, "refreshedAt": refreshed_at}
        extra["blockQuerySpecs"] = specs
        chat_client.update_session(conv_id, extraData=json.dumps(extra, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        logger.warning("保存会话板块查询定义失败: %s", exc)


def _conversation_from_session(session: dict[str, Any]) -> dict[str, Any]:
    db_id, db_name = _parse_extra_database(session)
    if not db_id and session.get("databaseId"):
        db_id = str(session.get("databaseId") or "")
        db_name = str(session.get("databaseName") or db_name)
    return {
        "id": session.get("sessionId") or session.get("id"),
        "title": session.get("title") or "新对话",
        "summary": session.get("summary") or "",
        "messageCount": int(session.get("messageCount") or session.get("message_count") or 0),
        "databaseId": db_id,
        "databaseName": db_name,
        "createdAt": session.get("createTime") or session.get("createdAt"),
        "updatedAt": session.get("lastActiveAt") or session.get("updateTime") or session.get("createTime"),
    }


def _is_dashboard_block(block: Any) -> bool:
    """判断是否为可展示在右侧动态看板的板块（文本回复类 block 不进入看板）。"""
    return isinstance(block, dict) and str(block.get("type") or "").lower() != "text"


def _assistant_reply(block: dict[str, Any]) -> str:
    """提取写入对话记录的助手回复文本：文本板块取正文，看板板块取标题。"""
    if not _is_dashboard_block(block):
        return str(block.get("text") or "专题定制助手")
    return str(block.get("title") or "已生成板块")


def _fold_map_layer_delta(blocks: list[dict[str, Any]], delta: dict[str, Any]) -> None:
    """把地图图层增量块折叠到目标地图卡片；目标不存在时退化为新建地图卡片。"""
    layer = delta.get("layer") if isinstance(delta.get("layer"), dict) else {}
    if not layer:
        return
    target_id = str(delta.get("targetBlockId") or "")
    target_idx = next(
        (idx for idx, b in enumerate(blocks) if str(b.get("id") or "") == target_id and b.get("type") == "map"),
        None,
    )
    if target_idx is None:
        target_idx = next((idx for idx, b in enumerate(blocks) if b.get("type") == "map"), None)
    if target_idx is not None:
        blocks[target_idx] = append_layer_to_map(blocks[target_idx], layer)
        return
    blocks.append(map_block_from_layer(
        layer,
        block_id=target_id or str(delta.get("id") or ""),
        title=str(delta.get("title") or ""),
    ))


def _load_conversation(conv_id: str) -> dict[str, Any]:
    resp = chat_client.get_session(conv_id)
    if not resp.get("success") or not resp.get("data"):
        raise HTTPException(status_code=404, detail="会话不存在")
    session = resp["data"]
    layouts = _parse_extra_layouts(session)
    block_specs = _parse_extra_block_specs(session)
    snapshots = _parse_extra_snapshots(session)
    messages = (chat_client.get_messages(conv_id).get("data") or [])
    blocks: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role") or "assistant"
        history.append({"role": role, "content": msg.get("content") or "", "sequence": msg.get("sequenceNum")})
        raw_meta = msg.get("metadata")
        if not raw_meta:
            continue
        try:
            meta = json.loads(raw_meta) if isinstance(raw_meta, str) else raw_meta
            if not isinstance(meta, dict):
                continue
            raw_block = meta.get("block")
            if not _is_dashboard_block(raw_block):
                continue
            if str(raw_block.get("type") or "") == "map_layer":
                _fold_map_layer_delta(blocks, raw_block)
                continue
            merged_block = _apply_layout(raw_block, layouts)
            merged_block = _apply_query_override(merged_block, block_specs)
            merged_block = normalize_map_block(merged_block)
            # 相同 id 的块后出现的覆盖先出现的（兼容历史合并快照）
            same_idx = next(
                (idx for idx, b in enumerate(blocks) if str(b.get("id") or "") == str(merged_block.get("id") or "")),
                None,
            )
            if same_idx is not None:
                blocks[same_idx] = merged_block
            else:
                blocks.append(merged_block)
        except (json.JSONDecodeError, TypeError):
            continue
    # 应用最近一次刷新/自定义 SQL 保存后的完整板块快照
    if snapshots:
        for idx, block in enumerate(blocks):
            snap = snapshots.get(str(block.get("id") or ""))
            if not isinstance(snap, dict):
                continue
            merged_snap = normalize_map_block({**snap})
            if block.get("layout") and not merged_snap.get("layout"):
                merged_snap["layout"] = block["layout"]
            blocks[idx] = merged_snap
    info = _conversation_from_session(session)
    info["messages"] = history
    info["blocks"] = blocks
    return info


def _load_memory_for_session(conv_id: str, query: str) -> shared_memory.MemoryBundle:
    try:
        return shared_memory.prepare_memory(conv_id, query)
    except Exception as exc:  # noqa: BLE001
        logger.warning("专题记忆加载失败，降级无记忆: %s", exc)
        return shared_memory.MemoryBundle()


def _prepare_previous_block(conv_id: str) -> tuple[dict[str, Any] | None, str]:
    """读取会话当前最后一块看板板块（已折叠地图图层并应用快照覆盖）。"""
    try:
        conv = _load_conversation(conv_id)
        blocks = [b for b in (conv.get("blocks") or []) if isinstance(b, dict)]
        block = dict(blocks[-1]) if blocks else None
        previous_question = ""
        for msg in reversed(conv.get("messages") or []):
            if str(msg.get("role") or "") == "user":
                previous_question = str(msg.get("content") or "")
                break
        return block, previous_question
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取上一板块失败: %s", exc)
        return None, ""


async def _topic_async_llm_call(system_prompt: str, user_message: str) -> str:
    """专题记忆压缩使用的异步大模型调用。"""
    def _sync() -> str:
        cfg = _load_sql_llm_config()
        if not cfg:
            return ""
        body = {
            "temperature": 0.2,
            "max_tokens": 900,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
        }
        payload = _post_llm(cfg, body, timeout=40)
        if not payload:
            return ""
        try:
            return str(payload["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError):
            return ""
    return await asyncio.to_thread(_sync)


@router.post("/conversations")
def create_conversation(payload: ConversationCreate):
    conv_id = uuid.uuid4().hex
    resp = chat_client.create_session(conv_id, SESSION_TYPE, payload.title or "新对话")
    if not resp.get("success"):
        raise HTTPException(status_code=503, detail=f"创建会话失败：{resp.get('error') or resp}")
    if payload.databaseId:
        _save_extra_database(conv_id, payload.databaseId, payload.databaseName)
    return {
        "success": True,
        "data": {
            "id": conv_id,
            "title": payload.title or "新对话",
            "databaseId": payload.databaseId,
            "databaseName": payload.databaseName,
            "messages": [],
            "blocks": [],
        },
    }


@router.get("/conversations")
def list_conversations(page: int = 1, size: int = 50):
    resp = chat_client.list_sessions(SESSION_TYPE, page=page, size=size)
    if not resp.get("success"):
        raise HTTPException(status_code=503, detail="读取会话列表失败")
    items = [_conversation_from_session(s) for s in (resp.get("items") or [])]
    total = int(resp.get("total") or len(items))
    return {"success": True, "total": total, "page": page, "size": size, "items": items}


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str):
    return {"success": True, "data": _load_conversation(conv_id)}


@router.put("/conversations/{conv_id}")
def rename_conversation(conv_id: str, payload: ConversationRename):
    if not chat_client.update_session(conv_id, title=payload.title).get("success"):
        raise HTTPException(status_code=503, detail="重命名失败")
    return {"success": True, "data": {"id": conv_id, "title": payload.title}}


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str):
    # 先显式清理记忆上下文，避免会话删除后残留 artifact/summary
    try:
        chat_client.update_context(conv_id, content="[]", context_type="artifact", token_estimate=1)
        chat_client.update_context(conv_id, content="", context_type="summary", token_estimate=1)
    except Exception:
        pass
    if not chat_client.delete_session(conv_id).get("success"):
        raise HTTPException(status_code=503, detail="删除失败")
    return {"success": True, "message": "会话已删除"}


class LayoutUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    layouts: dict[str, dict[str, Any]] = Field(default_factory=dict)


@router.put("/conversations/{conv_id}/layout")
def save_conversation_layout(conv_id: str, payload: LayoutUpdateRequest):
    """保存会话画布布局到 extraData，页面刷新或自动刷新后保持拖拽位置。"""
    resp = chat_client.get_session(conv_id)
    if not resp.get("success") or not resp.get("data"):
        raise HTTPException(status_code=404, detail="会话不存在")
    extra = _parse_metadata(resp["data"].get("extraData"))
    extra["blockLayout"] = _normalize_layout_map(payload.layouts)
    if not chat_client.update_session(
        conv_id, extraData=json.dumps(extra, ensure_ascii=False)
    ).get("success"):
        raise HTTPException(status_code=503, detail="保存画布布局失败")
    return {"success": True, "message": "画布布局已保存"}


@router.post("/conversations/{conv_id}/ask")
async def ask_in_conversation(conv_id: str, payload: AskRequest):
    """提指标 → 记忆加载 → 意图路由 → 取数 → 选模板 → 原子落库 → 记忆回写。"""
    session_resp = await asyncio.to_thread(chat_client.get_session, conv_id)
    if not session_resp.get("success") or not session_resp.get("data"):
        raise HTTPException(status_code=404, detail="会话不存在")
    bound_db_id, bound_db_name = _parse_extra_database(session_resp["data"])
    database_id = payload.databaseId or bound_db_id
    database_name = payload.databaseName or bound_db_name
    if payload.databaseId and payload.databaseId != bound_db_id:
        await asyncio.to_thread(_save_extra_database, conv_id, payload.databaseId, payload.databaseName)

    last_seq = await asyncio.to_thread(chat_client.get_last_seq, conv_id)
    if last_seq is None:
        last_seq = -1
    is_first = last_seq < 0
    logger.info(
        "专题提问开始: session=%s, databaseId=%s, query=%s",
        conv_id, database_id or "", payload.query[:200],
    )

    memory = await asyncio.to_thread(_load_memory_for_session, conv_id, payload.query)
    previous_block, previous_question = await asyncio.to_thread(_prepare_previous_block, conv_id)
    block, intent = await asyncio.to_thread(
        _generate,
        payload.query,
        database_id=database_id,
        database_name=database_name,
        memory_bundle=memory,
        previous_block=previous_block,
        previous_question=previous_question,
        session_id=conv_id,
    )
    reply = _assistant_reply(block)
    stored_block: dict[str, Any] = block
    response_block: dict[str, Any] = block
    merged_snapshot: dict[str, Any] | None = None
    merged_snapshot_id = ""

    # 地图类板块合并：已有地图卡片则只追加图层，不再新增地图卡片
    if isinstance(block, dict) and block.get("type") == "map":
        existing_map: dict[str, Any] | None = None
        try:
            conv = await asyncio.to_thread(_load_conversation, conv_id)
            existing_map = next(
                (b for b in (conv.get("blocks") or []) if isinstance(b, dict) and b.get("type") == "map"),
                None,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取已有地图卡片失败，按新地图卡片处理: session=%s, err=%s", conv_id, exc)
        if existing_map:
            layer = make_layer_from_block(block, name=str(block.get("title") or ""))
            merged_map = append_layer_to_map(existing_map, layer)
            stored_block = make_map_layer_delta(
                str(existing_map.get("id") or ""), layer, title=str(block.get("title") or ""),
            )
            response_block = merged_map
            merged_snapshot = merged_map
            merged_snapshot_id = str(existing_map.get("id") or "")
            reply = f"已在地图卡片上叠加图层：{layer.get('name') or '地图图层'}"
            logger.info(
                "专题地图图层合并: session=%s, target=%s, layer=%s, totalLayers=%s",
                conv_id, existing_map.get("id"), layer.get("name"),
                len(merged_map.get("layers") or []),
            )

    meta_payload = {
        # 地图板块落库前去掉顶层重复平铺要素，加载时按图层重建，避免 metadata 双份存储
        "block": slim_map_block(stored_block) if isinstance(stored_block, dict) else stored_block,
        "intent": intent,
        "memory": {
            "tier": (memory.budget_info or {}).get("tier"),
            "contextWindow": (memory.budget_info or {}).get("contextWindow"),
            "remainingForMemory": (memory.budget_info or {}).get("remainingForMemory"),
        },
    }
    metadata = json.dumps(meta_payload, ensure_ascii=False)
    batch_messages = [
        {"role": "user", "content": payload.query},
        {"role": "assistant", "content": reply, "metadata": metadata},
    ]
    batch_resp = await asyncio.to_thread(
        chat_client.add_message_batch,
        conv_id,
        batch_messages,
        payload.query[:30] if is_first else "",
    )
    if not batch_resp.get("success"):
        raise HTTPException(
            status_code=503,
            detail=f"写入对话消息失败：{batch_resp.get('error') or batch_resp.get('message') or ''}",
        )
    # 图层合并成功落库后同步保存合并快照，保证后续刷新与新图层叠加基于最新完整图层集合
    if merged_snapshot is not None and merged_snapshot_id:
        await asyncio.to_thread(_save_conv_snapshots, conv_id, {merged_snapshot_id: merged_snapshot})
    asst_seq = last_seq + 2
    batch_data = batch_resp.get("data")
    if isinstance(batch_data, dict):
        saved_messages = batch_data.get("messages")
        if isinstance(saved_messages, list) and saved_messages:
            try:
                seq_val = saved_messages[-1].get("sequenceNum")
                if seq_val is not None:
                    asst_seq = int(seq_val)
            except (TypeError, ValueError):
                pass

    # 记忆回写：仅看板板块提取产物（文本回复无查询产物，避免污染后续路由上下文）
    # 在主事件循环中调用，超预算时可 create_task 异步压缩而不阻塞本轮响应
    try:
        if _is_dashboard_block(block):
            artifacts = shared_memory.extract_topic_artifacts(block, intent)
            if artifacts:
                shared_memory.save_turn_memory(
                    conv_id,
                    artifacts,
                    asst_seq,
                    llm_call_fn=_topic_async_llm_call,
                    summary_label="专题定制系统",
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("专题记忆回写失败（不影响本轮结果）: %s", exc)

    return {
        "success": True,
        "block": response_block,
        "intent": intent,
        "reply": reply,
        "conversationId": conv_id,
    }


# ─────────────────────────── 板块刷新 ───────────────────────────

def _refresh_collect(
    blocks: list[dict[str, Any]],
    block_ids: list[str] | None,
    known_hashes: dict[str, str] | None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """执行板块刷新，返回接口响应体与刷新后的完整板块映射（供快照持久化）。"""
    wanted = {str(x) for x in (block_ids or []) if str(x).strip()}
    known = {str(k): str(v) for k, v in (known_hashes or {}).items()}
    selected = [b for b in blocks if isinstance(b, dict) and (not wanted or b.get("id") in wanted)]
    if not selected:
        return {"success": True, "serverTime": _now_iso(), "blocks": [], "errors": []}, {}

    def _do(block: dict[str, Any]) -> dict[str, Any]:
        return refresh_block(block)

    results: list[tuple[dict[str, Any], dict[str, Any]]] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(block, pool.submit(_do, block)) for block in selected]
        for block, future in futures:
            try:
                results.append((block, future.result(timeout=30)))
            except Exception as exc:  # noqa: BLE001
                results.append((block, {
                    "ok": False, "block": None, "refreshable": True,
                    "error": f"刷新超时或失败：{str(exc)[:150]}",
                }))

    out_blocks: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    updated_blocks: dict[str, dict[str, Any]] = {}
    for old_block, result in results:
        block_id = str(old_block.get("id") or "")
        if not result.get("refreshable", True):
            out_blocks.append({
                "id": block_id,
                "refreshable": False,
                "stale": True,
                "message": result.get("error") or "该板块为旧版快照，请重新生成",
            })
            continue
        if not result.get("ok") or not isinstance(result.get("block"), dict):
            errors.append({
                "id": block_id,
                "message": result.get("error") or "刷新失败",
                "stale": True,
            })
            continue
        new_block = result["block"]
        new_hash = compute_block_hash(new_block)
        new_block["dataHash"] = new_hash
        new_block["refreshedAt"] = _now_iso()
        updated_blocks[block_id] = new_block
        if known.get(block_id) == new_hash:
            out_blocks.append({
                "id": block_id,
                "unchanged": True,
                "refreshedAt": new_block["refreshedAt"],
                "stale": bool(new_block.get("stale")),
            })
        else:
            out_blocks.append({
                "id": block_id,
                "unchanged": False,
                "block": new_block,
                "refreshedAt": new_block["refreshedAt"],
                "stale": bool(new_block.get("stale")),
            })
    payload = {"success": True, "serverTime": _now_iso(), "blocks": out_blocks, "errors": errors}
    return payload, updated_blocks


def _refresh_payload(
    blocks: list[dict[str, Any]],
    block_ids: list[str] | None,
    known_hashes: dict[str, str] | None,
) -> dict[str, Any]:
    return _refresh_collect(blocks, block_ids, known_hashes)[0]


class RefreshRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    blockIds: list[str] = Field(default_factory=list)
    knownHashes: dict[str, str] = Field(default_factory=dict)


@router.post("/conversations/{conv_id}/refresh")
def refresh_conversation_blocks(conv_id: str, payload: RefreshRequest | None = None):
    try:
        conv = _load_conversation(conv_id)
    except HTTPException:
        raise
    blocks = conv.get("blocks") or []
    body = payload or RefreshRequest()
    result, updated_blocks = _refresh_collect(blocks, body.blockIds, body.knownHashes)
    if updated_blocks:
        _save_conv_snapshots(conv_id, updated_blocks)
    logger.info(
        "专题板块刷新完成: session=%s, requested=%s, updated=%s, errors=%s",
        conv_id, len(body.blockIds or []), len(updated_blocks), len(result.get("errors") or []),
    )
    return result


# ─────────────────────────── 无状态生成 + 专题 ───────────────────────────

class TopicGenerateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    query: str = Field(min_length=2, max_length=500)
    title: str = Field(default="", max_length=200)
    databaseId: str = Field(default="", max_length=100)
    databaseName: str = Field(default="", max_length=200)


@router.post("/generate")
def generate_block(payload: TopicGenerateRequest, request: Request):
    block, intent = _generate(
        payload.query,
        database_id=payload.databaseId,
        database_name=payload.databaseName,
    )
    return {"success": True, "block": block, "intent": intent}


class TopicSaveRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: str = Field(default="", max_length=64)
    title: str = Field(default="未命名专题", max_length=200)
    databaseId: str = Field(default="", max_length=100)
    databaseName: str = Field(default="", max_length=200)
    blocks: list[dict] = Field(default_factory=list)


def _ensure_dir() -> None:
    os.makedirs(TOPIC_DIR, exist_ok=True)


def _read_topic(topic_id: str) -> dict | None:
    if not topic_id or "/" in topic_id or "\\" in topic_id or ".." in topic_id:
        return None
    path = os.path.join(TOPIC_DIR, f"{topic_id}.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _atomic_write(path: str, document: dict) -> None:
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fh:
        json.dump(document, fh, ensure_ascii=False)
    os.replace(tmp_path, path)


@router.post("/save")
def save_topic(payload: TopicSaveRequest, request: Request):
    _ensure_dir()
    now = datetime.now().isoformat(timespec="seconds")
    if payload.id:
        topic_id = payload.id
        existing = _read_topic(topic_id)
        created_at = existing.get("createdAt", now) if existing else now
        database_id = payload.databaseId or (existing or {}).get("databaseId", "")
        database_name = payload.databaseName or (existing or {}).get("databaseName", "")
    else:
        topic_id = f"tpc_{uuid.uuid4().hex[:12]}"
        created_at = now
        database_id = payload.databaseId
        database_name = payload.databaseName
    document = {
        "id": topic_id, "title": payload.title, "blocks": payload.blocks,
        "databaseId": database_id, "databaseName": database_name,
        "createdAt": created_at, "updatedAt": now,
    }
    _atomic_write(os.path.join(TOPIC_DIR, f"{topic_id}.json"), document)
    return {"success": True, "id": topic_id, "title": payload.title}


@router.get("/list")
def list_topics():
    _ensure_dir()
    items: list[dict] = []
    for name in sorted(os.listdir(TOPIC_DIR)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(TOPIC_DIR, name), encoding="utf-8") as fh:
                doc = json.load(fh)
            items.append({
                "id": doc.get("id"), "title": doc.get("title"),
                "blockCount": len(doc.get("blocks", [])),
                "databaseId": doc.get("databaseId", ""),
                "databaseName": doc.get("databaseName", ""),
                "createdAt": doc.get("createdAt"),
                "updatedAt": doc.get("updatedAt"),
            })
        except Exception:
            continue
    items.sort(key=lambda item: item.get("updatedAt") or item.get("createdAt") or "", reverse=True)
    return {"success": True, "total": len(items), "topics": items}


class BlockLocatorRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    blockId: str = Field(min_length=1, max_length=80)
    conversationId: str = Field(default="", max_length=80)
    topicId: str = Field(default="", max_length=80)
    layerId: str = Field(default="", max_length=80)


class BlockSqlSaveRequest(BlockLocatorRequest):
    sql: str = Field(min_length=1, max_length=20000)


def _find_topic_block_entry(topic_id: str, block_id: str) -> tuple[dict[str, Any] | None, int]:
    """在专题 JSON 中查找板块，返回 (专题文档, 板块下标)。"""
    if not topic_id:
        return None, -1
    document = _read_topic(topic_id)
    if not document:
        return None, -1
    for idx, block in enumerate(document.get("blocks") or []):
        if isinstance(block, dict) and str(block.get("id") or "") == block_id:
            return document, idx
    return None, -1


def _find_conversation_block(conv_id: str, block_id: str) -> dict[str, Any] | None:
    """在会话板块中查找指定 id 的板块。"""
    if not conv_id:
        return None
    try:
        conv = _load_conversation(conv_id)
    except HTTPException:
        return None
    for block in conv.get("blocks") or []:
        if isinstance(block, dict) and str(block.get("id") or "") == block_id:
            return block
    return None


@router.post("/blocks/detail")
def get_block_detail(payload: BlockLocatorRequest):
    """返回卡片涉及的数据表（结构 + 样本）与当前 SQL。"""
    block_id = payload.blockId.strip()
    topic_doc, topic_idx = _find_topic_block_entry(payload.topicId.strip(), block_id)
    block = topic_doc["blocks"][topic_idx] if topic_doc is not None else _find_conversation_block(
        payload.conversationId.strip(), block_id
    )
    if not isinstance(block, dict):
        raise HTTPException(status_code=404, detail="板块不存在或已删除")
    try:
        detail = build_block_detail(block, layer_id=payload.layerId.strip())
    except TopicDataError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "data": detail}


@router.post("/blocks/sql")
def save_block_sql(payload: BlockSqlSaveRequest):
    """校验并试跑用户自定义 SQL，成功后更新卡片并持久化。"""
    block_id = payload.blockId.strip()
    topic_id = payload.topicId.strip()
    conv_id = payload.conversationId.strip()
    topic_doc, topic_idx = _find_topic_block_entry(topic_id, block_id)
    conv_block = _find_conversation_block(conv_id, block_id)
    source_block = topic_doc["blocks"][topic_idx] if topic_doc is not None else conv_block
    if not isinstance(source_block, dict):
        raise HTTPException(status_code=404, detail="板块不存在或已删除")

    updated, err = save_custom_sql(source_block, payload.sql, layer_id=payload.layerId.strip())
    if updated is None:
        raise HTTPException(status_code=400, detail=err or "SQL 执行失败")

    if topic_doc is not None:
        blocks = list(topic_doc.get("blocks") or [])
        blocks[topic_idx] = updated
        topic_doc["blocks"] = blocks
        topic_doc["updatedAt"] = _now_iso()
        _ensure_dir()
        _atomic_write(os.path.join(TOPIC_DIR, f"{topic_id}.json"), topic_doc)
    if isinstance(conv_block, dict) and conv_id:
        _save_conv_block_spec(
            conv_id, block_id,
            updated.get("querySpec") or {},
            str(updated.get("refreshedAt") or _now_iso()),
        )
        _save_conv_snapshots(conv_id, {block_id: updated})
    logger.info("专题板块自定义 SQL 已保存: block=%s, layer=%s", block_id, payload.layerId.strip() or "-")
    return {"success": True, "message": "SQL 已保存并执行成功", "data": {"block": updated}}


@router.post("/{topic_id}/refresh")
def refresh_topic_blocks(topic_id: str, payload: RefreshRequest | None = None):
    document = _read_topic(topic_id)
    if document is None:
        raise HTTPException(status_code=404, detail="专题不存在")
    blocks = document.get("blocks") or []
    body = payload or RefreshRequest()
    result, updated_blocks = _refresh_collect(blocks, body.blockIds, body.knownHashes)
    if updated_blocks:
        new_blocks: list[dict[str, Any]] = []
        for block in blocks:
            if isinstance(block, dict) and str(block.get("id") or "") in updated_blocks:
                new_blocks.append(updated_blocks[str(block.get("id") or "")])
            else:
                new_blocks.append(block)
        document["blocks"] = new_blocks
        document["updatedAt"] = _now_iso()
        _ensure_dir()
        _atomic_write(os.path.join(TOPIC_DIR, f"{topic_id}.json"), document)
    return result


@router.put("/{topic_id}/layout")
def save_topic_layout(topic_id: str, payload: LayoutUpdateRequest):
    """保存已保存专题的画布布局到专题 JSON，重新打开后保持拖拽位置。"""
    document = _read_topic(topic_id)
    if document is None:
        raise HTTPException(status_code=404, detail="专题不存在")
    normalized = _normalize_layout_map(payload.layouts)
    blocks = document.get("blocks") or []
    document["blocks"] = [
        _apply_layout(b, normalized) if isinstance(b, dict) else b
        for b in blocks
    ]
    document["updatedAt"] = datetime.now().isoformat(timespec="seconds")
    _atomic_write(os.path.join(TOPIC_DIR, f"{topic_id}.json"), document)
    return {"success": True, "message": "画布布局已保存"}


@router.get("/{topic_id}")
def get_topic(topic_id: str):
    _ensure_dir()
    document = _read_topic(topic_id)
    if document is None:
        raise HTTPException(status_code=404, detail="专题不存在")
    return {"success": True, "data": document}


@router.delete("/{topic_id}")
def delete_topic(topic_id: str):
    _ensure_dir()
    document = _read_topic(topic_id)
    if document is None:
        raise HTTPException(status_code=404, detail="专题不存在")
    os.remove(os.path.join(TOPIC_DIR, f"{topic_id}.json"))
    return {"success": True, "message": "专题已删除"}
