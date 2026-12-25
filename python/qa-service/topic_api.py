"""专题定制接口（对话式，全 SQL 取数 + 意图路由 + 多轮记忆 + 自动刷新）。

文件定位：qa-service 专题定制模块的 HTTP 接口与板块生成编排层。
作用：
    1. 提供会话 CRUD、提问生成板块、专题保存/读取/删除、板块批量刷新接口；
    2. 通过 topic_datasource 绑定用户选择的数据源，彻底移除 CSV 读取与演示模式；
    3. 所有卡片数据一律通过业务 SQL 查询数据库（大模型生成 SQL 或用户自定义 SQL），
       Python 只做 SQL 执行与结果结构归一化，不做任何聚合计算；
    4. 使用专题定制独立记忆模块（agents/topic_memory）与路由内核（agents/router_core）
       实现多轮记忆注入、意图识别和追问修订；
    5. 每个板块持久化 querySpec 与结果快照，支持自动刷新保持数据最新。
"""
from __future__ import annotations

import asyncio
import copy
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
from agents import topic_memory
from agents.session_context import (
    fit_projection_json,
    project_topic_block,
    project_topic_cards,
    _parse_metadata,
)
import topic_config
import topic_hierarchy
import topic_metric_guard
import topic_sql_harness
from topic_datasource import (
    TopicDataContext,
    TopicDataError,
    column_semantics,
    enum_values_for,
    find_table_schema,
    resolve_context,
    role_field_details,
    role_fields_map,
    wrap_query_with_limit,
)
from topic_block_detail import build_block_detail, extract_sql_tables, save_custom_sql
from topic_intent_router import TopicIntent, route_topic_intent
from topic_map_layers import (
    append_layer_to_map,
    find_layer_by_id,
    layer_as_revision_block,
    make_layer_from_block,
    make_map_layer_delta,
    make_map_layer_update_delta,
    map_block_from_layer,
    normalize_map_block,
    replace_layer_in_map,
    slim_map_block,
)
from topic_refresh import apply_query_result, compute_block_hash, refresh_block
from topic_result_infer import MAP_DEGRADE_HINT
from topic_result_infer import (
    CHART_TEMPLATE_LABELS,
    NEW_CHART_TEMPLATES,
    TRUNCATED_REASON_ROW_LIMIT,
    TRUNCATED_REASON_SOURCE,
    build_radar_data,
    build_template_config,
    choose_template as _choose_template,
    choose_template_with_hint as _choose_template_with_hint,
    infer_generated_result as _infer_generated_result,
    make_result_title as _make_result_title,
    new_chart_degrade_hint,
    resolve_row_limit,
    validate_template,
)
from topic_sql_generator import _load_llm_config as _load_sql_llm_config
from topic_sql_generator import _post_llm, _query_tokens, generate_sql
from topic_summary import generate_summary_text

logger = logging.getLogger("topic.api")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOPIC_DIR = os.path.join(BASE_DIR, "data", "topics")
SESSION_TYPE = "topic"

router = APIRouter(prefix="/topic", tags=["专题定制"])

CHART_KEYWORDS: list[tuple[str, list[str]]] = [
    # summary（文字总结）是「按用户提问把指标结果用文字展示」的显式展示方式，排最前避免被对比/表格等词抢走
    ("summary", ["文字总结", "文字汇总", "文字说明", "文字展示", "文字呈现", "文字描述", "文字形式", "文字版", "用文字", "总结一下", "汇总一下"]),
    # 显式图表名称词表需排在"占比/构成/对比/排名"等结果意图词之前，避免用户点名的图表被数据意图词抢走
    ("map", ["地图", "态势图", "上图"]),
    # radar 只用"雷达图/能力对比"完整词，不用裸"雷达"，避免"雷达站"等实体名误判
    ("radar", ["雷达图", "雷达对比", "能力对比"]),
    # 多柱/堆叠/柱线组合均含"柱"字，必须排在 bar_h 与 bar 之前
    ("bar_multi", ["多柱柱状图", "多柱柱形图", "多柱形图", "多柱图", "分组柱状图", "分组柱形图", "簇状柱状图", "簇状柱形图", "并排柱状图", "并排柱形图", "多系列柱状图", "多指标柱状图"]),
    ("bar_stack", ["堆叠柱状图", "堆叠柱形图", "堆叠条形图", "堆积柱状图", "堆积柱形图", "堆叠图", "堆积图"]),
    ("combo", ["柱线组合图", "柱线组合", "柱线图", "柱状折线图", "柱形折线图", "折线柱状图", "折线柱形图", "双轴图"]),
    ("scatter", ["散点图", "散点", "相关性分析", "相关关系图"]),
    # 横向柱状图（条形图）需排在 bar 之前："条形"含"柱"类场景由 bar_h 优先承接
    ("bar_h", ["横向柱", "横向条形", "水平柱", "横条", "条形图", "条形"]),
    ("pie", ["饼", "占比", "构成", "比例"]),
    ("line", ["折线", "趋势", "走势", "变化"]),
    ("table", ["表", "明细", "清单", "列表"]),
    ("bar", ["柱", "对比", "排名"]),
    ("metric", ["指数", "数值", "多少", "得分"]),
]
RANKING_WORDS = ("最多", "最少", "最高", "最低", "最差", "最好", "最强", "最弱",
                 "排名", "排序", "前几", "谁最", "哪个基地最", "最紧张", "最短",
                 "最不足", "最严重", "排行", "哪个最", "最长", "最远")
ASC_WORDS = ("最紧张", "最少", "最低", "最差", "最弱", "最短", "最不足")
_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "两": 2}
TOP_N_RE = re.compile(r"前\s*([0-9]+|[零一二三四五六七八九十百千两]+)\s*(?:个|名|项|位|类|种|条)?")
# 排名类问法中没有"前N"时的数量词兜底（如"距离最长的十个订单"）
TOP_N_RANK_RE = re.compile(r"([0-9]+|[零一二三四五六七八九十百千两]+)\s*(?:个|条|笔|名|项|位)")
# 显式卡片编号引用：第N个图/第N张卡片/第N个板块/第N个图表（支持中文数字与阿拉伯数字）
_CARD_ORDINAL_CN = r"([0-9]+|[零一二两三四五六七八九十百千]+)"
CARD_ORDINAL_RE = re.compile(
    r"第\s*" + _CARD_ORDINAL_CN +
    r"\s*(?:个|张|幅|块)?\s*(?:柱状|折线|饼|条形|雷达|曲线|趋势|数据)?\s*(?:图(?!层)|卡片|板块|图表)"
)
# 地图图层编号引用：地图第N个图层/第N个图层/图层N/地图图层N（支持中文数字与阿拉伯数字）
MAP_LAYER_ORDINAL_RE = re.compile(
    r"(?:(?:地图|地图页|地图上)\s*)?第\s*" + _CARD_ORDINAL_CN +
    r"\s*(?:个)?\s*(?:地图)?\s*图层"
)
MAP_LAYER_PREFIX_RE = re.compile(
    r"(?:地图\s*)?图层\s*" + _CARD_ORDINAL_CN
)

# 前缀式编号引用：图2/卡片2/编号3/图表 2/板块2（排除后接量词单位的普通计数）
CARD_PREFIX_RE = re.compile(
    r"(?:图|卡片|板块|图表|编号)\s*" + _CARD_ORDINAL_CN +
    r"(?![0-9零一二两三四五六七八九十百千]|\s*(?:列|行|条|个|名|项|种|类|倍|年|月|天|日|小时|分钟|秒|元|%|％))"
)
# “按 X 筛选/过滤/切换”类问法：交互式筛选线索（如“按红蓝筛选”“按南北地区筛选”）
_FILTER_SWITCH_RE = re.compile(r"按.{1,12}(?:筛选|过滤|切换)|筛选(?:查看|切换)|切换(?:查看|筛选)")
# 用户明确要求层级展开/下钻的问法线索；仅在命中时启用展开，不默认开启
_EXPAND_RE = re.compile(
    r"(?:可|支持|点击|能)展开|展开(?:按钮|子级|子类|下级|明细|层级|下属)|展开查看|下钻(?:查看|到)?"
)
# 用户要求取消/去掉展开能力的问法线索（用于已有卡片修订）
_REMOVE_EXPAND_RE = re.compile(r"(?:去掉|取消|移除|删除|不要).{0,6}展开|不需要(?:层级)?展开")
# 仅保留真正无法由只读查询完成的能力提示；均值/同比等可由 SQL 表达的能力不再阻断
UNSUPPORTED_RULES: list[tuple[str, list[str]]] = [
    ("导出数据文件", ["导出数据", "导出文件", "下载数据", "下载文件", "另存", "保存为", "生成csv", "生成 excel", "生成excel", "生成csv文件"]),
    ("修改或写入数据", ["插入数据", "更新数据", "删除数据", "写入数据", "建表", "改表", "删表"]),
]
CHAT_WORDS = ("你好", "您好", "谢谢", "在吗", "再见", "你是谁", "你能做什么", "怎么用", "帮助")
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
    return None


def _detect_side(query: str) -> str:
    """提取问题中的阵营线索，未提及时返回空串，不再默认强制红方。"""
    return _detect_side_explicit(query) or ""


def _dimension_keywords() -> dict[str, list[str]]:
    """分组维度提示词表来自可配置词表，避免把特定业务词写死在规则层。"""
    raw = topic_config.get_lexicon().get("dimensionKeywords")
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): [str(w) for w in words if str(w).strip()]
        for key, words in raw.items()
        if isinstance(words, list)
    }


def _detect_dimension_explicit(query: str) -> str | None:
    q = str(query or "").lower()
    for key, words in _dimension_keywords().items():
        if any(w.lower() in q for w in words):
            return key
    return None


def _detect_dimension(query: str) -> str:
    """规则层仅做可能的维度线索提示，未命中返回空串，不再默认 base。"""
    return _detect_dimension_explicit(query) or ""


def _detect_template_hint(query: str) -> str | None:
    q = query.lower()
    for tpl, words in CHART_KEYWORDS:
        if any(w in q for w in words):
            return tpl
    return None


def _detect_expandable(query: str) -> bool:
    """判断用户是否明确要求卡片支持展开查看子级/下钻。"""
    text = str(query or "")
    if not text or _REMOVE_EXPAND_RE.search(text):
        return False
    return bool(_EXPAND_RE.search(text))


def _asks_ranking(query: str) -> bool:
    return any(word in query for word in RANKING_WORDS)


def _parse_count_token(token: str) -> int:
    """解析数量词：支持阿拉伯数字与多字中文数字（如 20、二十、一百五十）。"""
    text = str(token or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    total = 0
    pending = 0
    for char in text:
        if char in _CN_DIGITS:
            pending = _CN_DIGITS[char]
        elif char in _CN_UNITS:
            unit = _CN_UNITS[char]
            if pending == 0:
                pending = 1
            total += pending * unit
            pending = 0
        else:
            return 0
    return total + pending


def _top_n_detail(query: str) -> tuple[int | None, bool]:
    """解析规则兜底 topN，返回 (数量, 是否被上限截断)；超过上限按上限截断而非丢弃。"""
    text = query or ""
    match = TOP_N_RE.search(text)
    if not match and any(word in text for word in RANKING_WORDS):
        # 排名类问法没有"前N"时，用数量词兜底（如"距离最长的十个订单"）
        match = TOP_N_RANK_RE.search(text)
    if not match:
        return None, False
    value = _parse_count_token(match.group(1))
    if value < 1:
        return None, False
    top_max = max(1, int(topic_config.TOPIC_TOP_N_MAX))
    if value > top_max:
        logger.info("规则解析 topN=%s 超过上限 %s，已按上限截断", value, top_max)
        return top_max, True
    return value, False


def _top_n(query: str) -> int | None:
    return _top_n_detail(query)[0]


def _parse_target_block_no(query: str) -> int | None:
    """解析用户问题中的显式卡片编号（第N个图/第N张卡片/图N/编号N），未指定返回 None。

    仅匹配带卡片指代名词的编号表达，避免把“前 3 个”“表格 3 列”等普通计数误判为目标编号。
    """
    text = str(query or "")
    for pattern in (CARD_ORDINAL_RE, CARD_PREFIX_RE):
        match = pattern.search(text)
        if not match:
            continue
        value = _parse_count_token(match.group(1))
        if value >= 1:
            return value
    return None


def _parse_map_layer_no(query: str) -> int | None:
    """解析用户问题中的显式地图图层编号（地图第N个图层/图层N），未指定返回 None。"""
    text = str(query or "")
    for pattern in (MAP_LAYER_ORDINAL_RE, MAP_LAYER_PREFIX_RE):
        match = pattern.search(text)
        if not match:
            continue
        value = _parse_count_token(match.group(1))
        if value >= 1:
            return value
    return None


def _visible_session_blocks(blocks: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """主看板可见卡片：排除已独立到地图页的地图块，编号与前端 boardBlocks 同源。"""
    return [
        b for b in (blocks or [])
        if isinstance(b, dict) and str(b.get("type") or "") != "map"
    ]


def _map_block_of(blocks: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """取会话当前地图块（正常情况下最多一个）。"""
    existing = [b for b in (blocks or []) if isinstance(b, dict) and str(b.get("type") or "") == "map"]
    return existing[-1] if existing else None


def _build_map_layer_catalog(map_block: dict[str, Any] | None) -> list[dict[str, Any]]:
    """构造路由用的地图图层目录（带稳定编号），供按编号/标题修订指定图层。"""
    if not isinstance(map_block, dict):
        return []
    normalized = normalize_map_block(map_block)
    layers = [item for item in (normalized.get("layers") or []) if isinstance(item, dict)]
    catalog: list[dict[str, Any]] = []
    marker = topic_config.TRUNCATION_MARKER
    for idx, layer in enumerate(layers):
        question = str(layer.get("query") or "")
        if len(question) > 60:
            question = question[:60].rstrip() + marker
        catalog.append({
            "no": idx + 1,
            "layerId": str(layer.get("id") or ""),
            "blockId": str(normalized.get("id") or ""),
            "name": str(layer.get("name") or layer.get("title") or f"图层{idx + 1}"),
            "question": question,
        })
    return catalog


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


def _fill_summary_text(block: dict[str, Any], question: str = "") -> None:
    """为文字总结板块生成正文：按用户提问把查询到的指标结果转写为中文文字。

    文字总结只是指标结果的一种可视化展示方式，不输出评估结论；大模型不可用时由
    topic_summary 返回确定性兜底文字，保证卡片不空白。
    """
    if not isinstance(block, dict) or str(block.get("type") or "") != "summary":
        return
    rows = block.get("rows") if isinstance(block.get("rows"), list) else []
    columns = block.get("columns") if isinstance(block.get("columns"), list) else []
    block["text"] = generate_summary_text(
        question=question or str(block.get("query") or ""),
        rows=rows,
        columns=columns,
        title=str(block.get("title") or ""),
    )
    logger.info(
        "文字总结板块正文已生成: block=%s, rows=%s, chars=%s",
        block.get("id"), len(rows), len(str(block.get("text") or "")),
    )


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
    block_id: str = "",
) -> dict[str, Any]:
    """把查询结果组装为板块并写入 querySpec、dataHash、意图信息。

    传入 block_id 时沿用该 id（追问修订原地更新原卡片），否则生成新的卡片 id。
    """
    block_id = str(block_id or "").strip() or f"blk_{uuid.uuid4().hex[:8]}"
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
        # 用户显式要求表格/图表但指标是坐标数据：把点位摊平成表格；文字总结则保留总结模板
        rows = _geo_points_table(result)
        if rows:
            keep_template = "summary" if template == "summary" else "table"
            table_result = {
                **result,
                "result_kind": "list",
                "rows": rows,
                "columns": list(rows[0].keys()),
                "x_field": list(rows[0].keys())[0],
                "y_field": "",
                "forced_template": keep_template,
                "geo_points": [], "geo_routes": [], "geo_circles": [],
                "row_count": len(rows),
                "truncated": False,
            }
            template = keep_template
            base["type"] = keep_template
            base["template"] = keep_template
            base["hint"] = (
                "该指标是点位数据，已按明细整理为文字总结"
                if keep_template == "summary"
                else "该指标是点位数据，已按表格展示坐标明细"
            )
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
    """组装 SQL 生成使用的会话上下文：按字段预算裁剪并带截断标记，避免整串硬切。"""
    parts: list[str] = []
    if memory_bundle is not None:
        prompt_text = memory_bundle.to_prompt_text() if hasattr(memory_bundle, "to_prompt_text") else ""
        if prompt_text:
            parts.append(topic_config.clip_text(
                prompt_text, topic_config.TOPIC_ROUTER_MEMORY_MAX_CHARS, label="SQL会话记忆",
            ))
    projection = project_topic_block(
        previous_block,
        max_rows=3,
        sql_max_chars=int(topic_config.TOPIC_ROUTER_PREVIOUS_SQL_MAX_CHARS),
        max_columns=int(topic_config.TOPIC_ROUTER_PREVIOUS_MAX_COLUMNS),
    )
    if projection:
        projection_text = fit_projection_json(
            projection, int(topic_config.TOPIC_ROUTER_PREVIOUS_MAX_CHARS),
        )
        parts.append("【上一轮板块】\n" + projection_text)
    if previous_question:
        parts.append(
            "【上一轮问题】"
            + topic_config.clip_text(
                previous_question,
                topic_config.TOPIC_PREVIOUS_QUESTION_MAX_CHARS,
                label="上一轮问题",
            )
        )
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


def _faction_uses_red_blue(details: list[dict[str, Any]]) -> bool:
    """判断阵营字段的注释/含义/值映射是否包含红方/蓝方，只有包含时才使用红蓝描述。"""
    for detail in details:
        texts = [
            str(detail.get("comment") or ""),
            str(detail.get("annotation") or ""),
            str(detail.get("businessMeaning") or ""),
        ]
        for semantic_key in ("semantic", "tableSemantic"):
            semantic = detail.get(semantic_key)
            if isinstance(semantic, dict) and semantic.get("valueStyles"):
                try:
                    texts.append(json.dumps(semantic.get("valueStyles"), ensure_ascii=False))
                except (TypeError, ValueError):
                    texts.append(str(semantic.get("valueStyles")))
        joined = " ".join(texts)
        if "红方" in joined or "蓝方" in joined:
            return True
    return False


def _join_field_names(details: list[dict[str, Any]]) -> str:
    """拼接角色字段提示，按配置上限截取，预算内尽量展示全部字段。"""
    limit = max(1, int(topic_config.TOPIC_PARAM_FIELD_LIMIT))
    texts = []
    for detail in details[:limit]:
        name = str(detail.get("name") or "").strip()
        table = str(detail.get("table") or "").strip()
        if not name:
            continue
        texts.append(f"{name}({table})" if table else name)
    return "、".join(texts)


# ─────────────────────────── 交互式筛选 ───────────────────────────

# 阵营类筛选描述词：命中时优先匹配 faction 角色字段（faction 是系统级语义角色，非业务硬编码）
_FACTION_FILTER_WORDS = ("阵营", "红蓝", "红方", "蓝方", "敌我", "敌方", "我方", "双方")


def _match_filter_field(
    ctx: TopicDataContext,
    filter_text: str,
    tables: list[str] | None = None,
) -> tuple[Any, str] | None:
    """按筛选描述文案在语义索引中匹配最合适的筛选字段。

    Args:
        tables: 限定的候选表名列表（通常是本次 SQL 实际涉及的表）；
            传入时只在这些表内匹配，避免跨表串字段；为 None 时在全部已登记表中匹配。

    匹配依据：问题切词与字段名/注释/注解/业务含义的命中长度加权；
    筛选描述命中阵营类词汇时对 faction 角色字段加权。找不到时返回 None。
    """
    try:
        index = ctx.index()
    except Exception:  # noqa: BLE001
        return None
    tokens = _query_tokens(filter_text)
    want_faction = any(w in str(filter_text or "") for w in _FACTION_FILTER_WORDS)
    if not tokens and not want_faction:
        return None
    if tables is not None:
        scoped: list[Any] = []
        for name in tables:
            schema = find_table_schema(index, name)
            if schema is not None:
                scoped.append(schema)
        candidate_tables = scoped
    else:
        candidate_tables = list(getattr(index, "tables", None) or [])
    if not candidate_tables:
        return None
    best: Any = None
    best_table = ""
    best_score = 0.0
    for table in candidate_tables:
        for f in getattr(table, "fields", None) or []:
            text = " ".join([
                str(getattr(f, "name", "") or ""),
                str(getattr(f, "comment", "") or ""),
                str(getattr(f, "annotation", "") or ""),
                str(getattr(f, "business_meaning", "") or ""),
            ]).lower()
            score = sum(float(len(t)) for t in tokens if t and t in text)
            if str(getattr(f, "role", "") or "") == "faction" and (score > 0 or want_faction):
                # 阵营角色加成：仅在问题词命中该字段或筛选描述指向阵营时生效
                score += 2.0 + (2.0 if want_faction else 0.0)
            if score > best_score:
                best, best_table, best_score = f, str(getattr(table, "table_name", "") or ""), score
    if best is None or best_score < 2.0:
        return None
    return best, best_table


def _distinct_from_rows(rows: list[dict[str, Any]], column: str) -> list[str]:
    """提取结果行中某列的去重取值（保持出现顺序，剔除空值）。"""
    values: list[str] = []
    seen: set[str] = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        raw = row.get(column)
        if raw is None:
            continue
        text = str(raw).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        values.append(text)
    return values


def _db_distinct_values(ctx: TopicDataContext, table_name: str, column: str, limit: int = 7) -> list[str]:
    """对筛选字段执行数据库 distinct 兜底查询，取前 limit 个非空取值。"""
    if not table_name or not column:
        return []
    sql = wrap_query_with_limit(ctx.dialect, f"SELECT DISTINCT {column} FROM {table_name}", limit)
    try:
        rows = ctx.execute(sql, timeout=max(1, int(topic_config.TOPIC_SQL_EXEC_TIMEOUT)))
    except TopicDataError as exc:
        logger.warning("交互式筛选 distinct 兜底查询失败: table=%s, column=%s, err=%s", table_name, column, exc)
        return []
    return _distinct_from_rows(rows or [], column)[:limit]


def _zero_row_diagnosis(ctx: TopicDataContext, sql: str) -> str:
    """0 行结果诊断：委托 Harness 检查 WHERE 比较列的真实取值并生成修复反馈。"""
    return topic_sql_harness.zero_row_diagnosis(ctx, sql)


def _field_label(field: Any, fallback: str = "") -> str:
    """取筛选控件展示名：优先字段注释/含义的第一段文字，退回筛选描述或列名。"""
    for text in (str(getattr(field, "comment", "") or ""),
                 str(getattr(field, "business_meaning", "") or ""),
                 str(getattr(field, "annotation", "") or "")):
        text = text.strip()
        if not text:
            continue
        seg = re.split(r"[（(：:，,。；;（）\s]", text)[0].strip()
        if seg:
            return seg[:12]
    return (fallback or str(getattr(field, "name", "") or ""))[:12]


def _row_columns_of(raw_rows: list[dict[str, Any]]) -> list[str]:
    """取结果行的列名列表（保持首行字段顺序）。"""
    if raw_rows and isinstance(raw_rows[0], dict):
        return [str(k) for k in raw_rows[0].keys()]
    return []


def _find_result_column_by_name(row_columns: list[str], name: str) -> str:
    """按字段名在结果列中查找同名/同大小写列。"""
    target = str(name or "").strip().lower()
    if not target:
        return ""
    for col in row_columns:
        if col.strip().lower() == target:
            return col
    return ""


def _find_result_column_by_values(
    row_columns: list[str],
    row_value_map: dict[str, list[str]],
    field_values: list[str],
) -> str:
    """按真实取值集合匹配结果列：列的去重值能对上字段枚举值时认为该列是对应筛选列。

    用于 SQL 对字段起别名（如 side AS 阵营）后仍能定位结果列。
    """
    allowed = {str(v).strip().lower() for v in (field_values or []) if str(v).strip()}
    if not allowed:
        return ""
    for col in row_columns:
        values = row_value_map.get(col) or []
        if not values or len(values) > 30:
            continue
        low_values = {str(v).strip().lower() for v in values}
        if low_values & allowed:
            return col
    return ""


def _infer_interactive_filter(
    ctx: TopicDataContext,
    params: dict[str, Any],
    raw_rows: list[dict[str, Any]],
    sql_tables: list[str] | None = None,
    question_text: str = "",
) -> dict[str, Any] | None:
    """构建卡片交互式筛选配置；无法确定筛选字段或候选值时返回 None。

    字段识别以本次 SQL 涉及的表 + 结果列为准：
      0. 先看结果列：低基数文本列的取值全部出现在候选值或问题原文中（如陆军/空军/火箭军）→ 直接用该结果列本地筛选；
      1. 再在 SQL 涉及的表内匹配筛选语义字段；
      2. 字段名与结果列同名 → 直接命中；不同名（别名/中文别名）→ 用字段真实取值集合匹配结果列；
      3. 结果列命中 → field 使用结果列名、localFilter=True、options 直接取结果行去重值（零 LLM 调用）；
      4. 结果行不含筛选列 → 走重查路径，options 取真实枚举值/值映射/数据库 distinct。
    """
    if not params.get("filterInteractive"):
        return None
    filter_text = str(params.get("filter") or "").strip()
    router_options = [str(x).strip() for x in (params.get("filterOptions") or []) if str(x).strip()]
    row_columns = _row_columns_of(raw_rows)
    row_value_map = {col: _distinct_from_rows(raw_rows, col) for col in row_columns}
    # ── 优先按结果列取值识别筛选维度：模型给的筛选字段偶发错误（如命中编号列）时仍能定位到正确维度 ──
    context_text = f"{question_text} {filter_text}"
    for col in row_columns:
        values = [str(v).strip() for v in (row_value_map.get(col) or []) if str(v).strip()]
        if not (2 <= len(values) <= 6):
            continue
        # 数值/编号类列不作为中文枚举筛选维度
        if all(re.fullmatch(r"[-+]?\d+(?:\.\d+)?", v) or re.fullmatch(r"[A-Za-z]+_[A-Za-z0-9_]+", v) for v in values):
            continue
        if not all(v in context_text for v in values):
            continue
        options = list(values)
        if router_options and set(router_options) <= set(values):
            options = router_options + [v for v in values if v not in router_options]
        return {
            "field": col,
            "label": (filter_text or col)[:12],
            "options": [{"label": v, "value": v} for v in options[:6]],
            "current": "",
            "localFilter": True,
            "moreValues": False,
        }
    matched = _match_filter_field(ctx, filter_text, tables=sql_tables) if filter_text else None
    matched_field, matched_table = (matched if matched else (None, ""))
    actual_column = ""
    if matched_field is not None:
        col_name = str(getattr(matched_field, "name", "") or "").strip()
        actual_column = _find_result_column_by_name(row_columns, col_name)
        if not actual_column and col_name:
            try:
                field_values = enum_values_for(ctx, matched_table, col_name)
            except Exception:  # noqa: BLE001
                field_values = []
            if field_values:
                actual_column = _find_result_column_by_values(row_columns, row_value_map, field_values)
    if not matched_field and filter_text:
        # 自定义 SQL 等场景语义未命中时：按筛选描述直接匹配结果列名
        tokens = _query_tokens(filter_text)
        best_col, best_score = "", 0.0
        for col in row_columns:
            text = col.lower()
            score = sum(float(len(t)) for t in tokens if t and t in text)
            if score > best_score:
                best_col, best_score = col, score
        if best_col and best_score >= 2.0:
            values = row_value_map.get(best_col) or []
            if 1 <= len(values) <= 6:
                actual_column = best_col
    if actual_column:
        row_values = row_value_map.get(actual_column) or []
        if not row_values:
            return None
        options = list(row_values)
        if router_options and set(router_options) <= set(row_values):
            # 路由候选顺序与真实数据一致时保持其顺序，其余取值补在后面
            options = router_options + [v for v in row_values if v not in router_options]
        options = options[:6]
        label = (
            _field_label(matched_field, filter_text or actual_column)
            if matched_field is not None
            else (filter_text or actual_column)[:12]
        )
        return {
            "field": actual_column,
            "label": label,
            "options": [{"label": v, "value": v} for v in options],
            "current": "",
            "localFilter": True,
            "moreValues": len(row_values) > len(options),
        }
    # 结果行不含筛选列：走重查路径，候选值来自数据库真实枚举取值
    if matched_field is None:
        logger.info("交互式筛选未匹配到筛选字段，退化为普通卡片: filter=%s", filter_text)
        return None
    column = str(getattr(matched_field, "name", "") or "").strip()
    if not column:
        return None
    options: list[str] = []
    try:
        options = enum_values_for(ctx, matched_table, column)[:6]
    except Exception:  # noqa: BLE001
        options = []
    if not options:
        semantic = getattr(matched_field, "semantic", None)
        styles = semantic.get("valueStyles") if isinstance(semantic, dict) else None
        if isinstance(styles, dict) and styles:
            options = [str(k).strip() for k in styles.keys() if str(k).strip()][:6]
    if not options and router_options:
        options = router_options[:6]
    if not options and matched_table:
        options = _db_distinct_values(ctx, matched_table, column)[:6]
    if not options:
        logger.info(
            "交互式筛选候选值为空，退化为普通卡片: column=%s, table=%s", column, matched_table,
        )
        return None
    return {
        "field": column,
        "label": _field_label(matched_field, filter_text),
        "options": [{"label": v, "value": v} for v in options],
        "current": "",
        "localFilter": False,
        "moreValues": False,
    }


def _build_param_context(ctx: TopicDataContext, params: dict[str, Any]) -> str:
    """根据路由参数与数据源字段角色生成过滤/分组/排序提示，不硬套红蓝等业务词。"""
    parts: list[str] = []
    try:
        index = ctx.index()
    except Exception:  # noqa: BLE001
        index = None
    if index is None:
        return ""
    side = str(params.get("side") or "").strip().lower()
    filter_text = str(params.get("filter") or "").strip()
    if params.get("filterInteractive"):
        # 交互式筛选约束：SQL 不能把筛选值写死为单值，否则切换时无数据可切
        # 具体筛选列名与取值由表结构事实清单（FactSheet）和结构校验保证，不在此处猜测
        parts.append(
            "交互式筛选：SQL 必须包含用户要求的筛选维度列（聚合统计时按该列一起分组），"
            "不要把筛选值写死为单一取值，保留各取值的完整数据供前端切换筛选；"
            "筛选列取值必须使用表结构中标注的真实取值。"
        )
    if params.get("expandable"):
        expand_hint = str(params.get("expandHint") or "").strip()
        hint_text = f"（用户希望展开：{expand_hint}）" if expand_hint else ""
        parts.append(
            "层级展开：按图表要求同时返回父级汇总行与子级明细行，"
            f"输出固定层级列 {topic_hierarchy.EXPAND_LEVEL_COLUMN}，不要只返回单层；{hint_text}"
        )
    faction_details = role_field_details(index, "faction")
    faction_text = _join_field_names(faction_details)
    if side in ("red", "blue", "both") and faction_details:
        if _faction_uses_red_blue(faction_details):
            side_text = {
                "red": "只保留红方（我方/红军）",
                "blue": "只保留蓝方（敌方/蓝军）",
                "both": "红蓝双方都要",
            }.get(side, "")
            parts.append(f"阵营筛选：{side_text}，使用阵营字段：{faction_text}。")
        else:
            # 字段语义不包含红蓝词时，不硬套红蓝描述，只转述为通用取值筛选
            parts.append(f"筛选条件：按字段 {faction_text} 筛选符合问题要求的记录。")
    if filter_text:
        if faction_details:
            parts.append(f"筛选条件：按字段 {faction_text} 筛选符合“{filter_text}”的记录。")
        else:
            parts.append(f"筛选条件：{filter_text}，请使用数据集中含义匹配的字段进行过滤。")
    dimension = str(params.get("dimension") or "").strip().lower()
    if dimension == "date":
        time_fields = role_fields_map(index, "time")
        if time_fields:
            field_text = "、".join(
                f"{name}({table})" if table else name
                for name, table in list(time_fields.items())[: max(1, int(topic_config.TOPIC_PARAM_FIELD_LIMIT))]
            )
            parts.append(f"分组维度：按时间分组统计，使用时间字段：{field_text}。")
    elif dimension:
        dimension_label = {
            "base": "实体地点/区域/站点等同类维度",
            "type": "类型/类别/品类等同类维度",
        }.get(dimension, dimension)
        parts.append(f"分组维度：按用户维度分组：{dimension_label}，优先使用同名字段或含义匹配的字段。")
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
    target_block_id: str = "",
) -> tuple[dict[str, Any] | None, str]:
    memory_text = _memory_prompt_text(memory_bundle, previous_block, previous_question)
    previous_projection = project_topic_block(
        previous_block,
        max_rows=3,
        sql_max_chars=int(topic_config.TOPIC_ROUTER_PREVIOUS_SQL_MAX_CHARS),
        max_columns=int(topic_config.TOPIC_ROUTER_PREVIOUS_MAX_COLUMNS),
    )
    extra = fit_projection_json(
        previous_projection, int(topic_config.TOPIC_SQL_EXTRA_MAX_CHARS),
    ) if previous_block else ""
    param_context = _build_param_context(ctx, params)
    max_attempts = max(1, int(topic_config.TOPIC_SQL_MAX_ATTEMPTS))
    exec_timeout = max(1, int(topic_config.TOPIC_SQL_EXEC_TIMEOUT))
    chart_hint = explicit_template or params.get("template")
    want_expand = bool(params.get("expandable"))
    row_limit = resolve_row_limit(chart_hint, params)
    if want_expand:
        row_limit = topic_hierarchy.expand_row_limit(row_limit)
    last_error = ""
    last_note = ""
    last_sql = ""
    sql = ""
    raw_rows: list[dict[str, Any]] | None = None
    result: dict[str, Any] | None = None
    hierarchy: dict[str, Any] | None = None
    expand_failed = False
    source_truncated = False
    for attempt in range(1, max_attempts + 1):
        gen = generate_sql(
            question,
            ctx,
            memory_text=memory_text,
            chart_hint=chart_hint,
            previous_error=last_error,
            previous_sql=last_sql,
            previous_note=last_note,
            extra_context=extra,
            param_context=param_context,
            max_rows=row_limit,
            expandable=want_expand,
        )
        if not gen.get("ok"):
            last_error = str(gen.get("error") or "生成 SQL 失败")
            prev_sql = str(gen.get("sql") or "").strip()
            if prev_sql:
                last_sql = prev_sql
            last_note = ""
            if log:
                logger.info(
                    "专题 SQL 生成失败: session=%s, attempt=%s, error=%s",
                    session_id, attempt, last_error[:300],
                )
            if gen.get("fatal"):
                # 结构校验两轮修复仍不通过：直接报错，不再继续外层重试
                if log:
                    logger.warning(
                        "专题 SQL 结构校验修复失败，终止生成: session=%s, error=%s",
                        session_id, last_error[:500],
                    )
                return None, last_error
            continue
        sql = str(gen.get("sql") or "")
        try:
            exec_meta = _execute_meta(ctx, sql, timeout=exec_timeout)
        except TopicDataError as exc:
            # 执行失败时同样回传上一轮 SQL，帮助模型定位失败语句
            last_error = str(exc)
            last_sql = sql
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
        hierarchy = None
        if want_expand and raw_rows:
            hierarchy, hierarchy_error = topic_hierarchy.parse_hierarchy_rows(raw_rows)
            if not hierarchy:
                if attempt < max_attempts:
                    last_error = ""
                    last_sql = sql
                    last_note = (
                        "上一次 SQL 未满足层级展开结果契约："
                        f"{hierarchy_error}。请按层级展开契约重写 SQL，同时返回父级汇总行与子级明细行。"
                    )
                    raw_rows = None
                    result = None
                    if log:
                        logger.info(
                            "专题层级结果不符合契约，触发 SQL 修复重试: session=%s, attempt=%s, reason=%s",
                            session_id, attempt, hierarchy_error[:200],
                        )
                    continue
                expand_failed = True
                logger.warning(
                    "专题层级展开校验重试用尽，降级普通卡片: session=%s, reason=%s",
                    session_id, hierarchy_error[:200],
                )
                raw_rows = topic_hierarchy.strip_expand_helpers(raw_rows)
            else:
                # 父级行必须汇总下级数据：拦截“父行为 0/空但子行有正值”的错误层级结果
                rollup_issues = topic_hierarchy.validate_hierarchy_rollup(hierarchy)
                if rollup_issues:
                    rollup_detail = topic_hierarchy.describe_hierarchy_rollup_issues(rollup_issues)
                    if attempt < max_attempts:
                        last_error = ""
                        last_sql = sql
                        last_note = topic_hierarchy.build_hierarchy_rollup_note(rollup_issues)
                        raw_rows = None
                        result = None
                        if log:
                            logger.info(
                                "专题层级父级未汇总下级数据，触发 SQL 修复重试: session=%s, attempt=%s, detail=%s",
                                session_id, attempt, rollup_detail,
                            )
                        continue
                    if log:
                        logger.warning(
                            "专题层级父级未汇总重试用尽，终止生成: session=%s, detail=%s",
                            session_id, rollup_detail,
                        )
                    return None, (
                        f"层级汇总结果异常：{rollup_detail}。已停止生成卡片与文字总结，"
                        "请检查父级汇总口径（父级应汇总全部下级节点数据）后重试。"
                    )
        inference_rows = topic_hierarchy.prepare_inference_rows(hierarchy, raw_rows)
        roles, meanings, types = _column_semantics(ctx, inference_rows)
        result = _infer_generated_result(
            inference_rows,
            explicit_template,
            question,
            max_rows=row_limit,
            column_roles=roles,
            column_meanings=meanings,
            column_types=types,
        )
        result["maxRows"] = row_limit
        if source_truncated:
            result["truncated"] = True
            result["truncatedLimit"] = row_limit
            if not result.get("truncatedReason"):
                result["truncatedReason"] = TRUNCATED_REASON_SOURCE
        # 普通 0 行结果：多为 WHERE 常量取值与实际数据不匹配（如 red/blue vs 红方/蓝方）或臆测编号常量，
        # 带诊断反馈修复重试；重试后仍为 0 行则按“暂无数据”展示
        if (
            not result.get("rows")
            and not result.get("geo_points")
            and result.get("result_kind") != "geo"
            and attempt < max_attempts
        ):
            diagnosis = _zero_row_diagnosis(ctx, sql)
            base_note = (
                "上一次 SQL 执行成功但返回 0 行数据，很可能是 WHERE 条件中的常量取值与数据库实际存储值不一致。"
                "请根据诊断信息重写 WHERE 条件：描述性中文取值（如红方/蓝方）必须改为列的实际存储值；"
                "没有可靠依据的常量条件（如编号、ID、案例号）请直接去掉，禁止臆测。"
            )
            last_error = ""
            last_sql = sql
            last_note = (
                f"{base_note}诊断：{diagnosis}"
                if diagnosis
                else f"{base_note}（未能取得列取值诊断，请先简化过滤条件验证数据是否存在）"
            )
            raw_rows = None
            result = None
            if log:
                logger.info(
                    "专题查询返回 0 行，触发 SQL 修复重试: session=%s, attempt=%s, diagnosis=%s",
                    session_id, attempt, diagnosis[:200],
                )
            continue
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
            last_sql = sql
            sql = ""
            continue
        # 比率指标结果合理性校验：拦截完成度/占比越界（如把 COUNT(*) 当分母导致 123%）
        guard_columns = list(result.get("columns") or [])
        if not guard_columns and raw_rows and isinstance(raw_rows[0], dict):
            guard_columns = [str(k) for k in raw_rows[0].keys()]
        ratio_guard = topic_metric_guard.validate_result_ratios(
            raw_rows, guard_columns, question,
        )
        if ratio_guard.get("checked") and ratio_guard.get("issues"):
            ratio_issues = ratio_guard["issues"]
            ratio_detail = topic_metric_guard.describe_ratio_issues(ratio_issues)
            if attempt < max_attempts:
                try:
                    guard_tables = extract_sql_tables(sql, ctx.index())
                except Exception:  # noqa: BLE001
                    guard_tables = []
                ratio_candidates = topic_metric_guard.collect_plan_like_candidates(ctx, guard_tables)
                last_error = ""
                last_sql = sql
                last_note = topic_metric_guard.build_ratio_repair_note(ratio_issues, ratio_candidates)
                raw_rows = None
                result = None
                if log:
                    logger.info(
                        "专题结果比率越界，触发 SQL 修复重试: session=%s, attempt=%s, detail=%s",
                        session_id, attempt, ratio_detail,
                    )
                continue
            if log:
                logger.warning(
                    "专题结果比率越界且重试用尽，终止生成: session=%s, detail=%s",
                    session_id, ratio_detail,
                )
            return None, (
                f"比率指标结果超出合理范围：{ratio_detail}。已停止生成卡片与文字总结，"
                "请补充明确的计划/目标分母口径或指定分母字段。"
            )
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
    template, template_hint_note = _choose_template_with_hint(
        result, explicit_template, str(params.get("dimension") or ""),
    )
    degrade_hint = ""
    if explicit_template == "map" and result.get("result_kind") != "geo":
        # 修复重试后仍拿不到坐标：按表格展示明细并提示原因，不再静默退化成条形图
        template = "table"
        degrade_hint = MAP_DEGRADE_HINT
    elif result.get("result_kind") == "list" and template not in (
        "table", "bar", "bar_h", "bar_multi", "bar_stack", "combo", "line", "pie", "scatter", "summary",
    ):
        template = "table"
    elif template_hint_note:
        degrade_hint = template_hint_note
    # 层级展开：只支持柱状图/横向柱状图/饼图/表格，不支持的模板自动降级并提示
    if hierarchy and template not in topic_hierarchy.SUPPORTED_EXPAND_TEMPLATES:
        coerced, coerce_hint = topic_hierarchy.coerce_supported_template(template)
        template = coerced
        degrade_hint = degrade_hint or coerce_hint
    if hierarchy:
        # 推断阶段只用父级行保证横轴/指标列稳定，最终结果恢复父子两层完整行与展示列
        result = topic_hierarchy.apply_hierarchy_to_result(result, hierarchy, raw_rows)
    elif expand_failed:
        degrade_hint = degrade_hint or "当前结果未识别到可展开的层级，未启用展开"
    # 以最终选定模板为准，避免 apply_query_result 使用推断阶段旧模板导致卡片类型与 resultMapping 不一致
    result["forced_template"] = template
    intent = dict(intent)
    intent.update({"sqlSource": "generated"})
    if hierarchy:
        intent["expandable"] = True
    query_spec = _build_query_spec(
        ctx,
        sql_source="generated",
        question=question,
        params={**params, "question": question},
        sql=sql,
        template=template,
        title=str(result.get("title") or ""),
    )
    if hierarchy:
        query_spec["expandable"] = dict(hierarchy.get("config") or {})
        logger.info(
            "专题层级展开配置完成: session=%s, parentField=%s, childField=%s, rows=%s",
            session_id, hierarchy.get("parentField"), hierarchy.get("childField"),
            len(raw_rows or []),
        )
    else:
        query_spec.pop("expandable", None)
    # 交互式筛选：候选值推断成功时写入 querySpec，失败则退化为普通卡片
    try:
        sql_tables = extract_sql_tables(sql, ctx.index())
    except Exception:  # noqa: BLE001
        sql_tables = []
    # 文字总结板块不使用前端本地筛选控件：正文是静态文字，筛选需求通过对话修订重新生成
    filter_rows = topic_hierarchy.prepare_inference_rows(hierarchy, raw_rows) if hierarchy else raw_rows
    interactive_filter = None
    if template != "summary":
        interactive_filter = _infer_interactive_filter(
            ctx, params, filter_rows, sql_tables=sql_tables,
            question_text=f"{question} {query}",
        )
    if interactive_filter:
        query_spec["interactiveFilter"] = interactive_filter
        intent["filterInteractive"] = True
        intent["filterOptions"] = [o["value"] for o in interactive_filter["options"]]
        logger.info(
            "交互式筛选配置完成: session=%s, field=%s, options=%s, localFilter=%s",
            session_id, interactive_filter["field"],
            [o["value"] for o in interactive_filter["options"]],
            interactive_filter["localFilter"],
        )
    else:
        query_spec.pop("interactiveFilter", None)
    block = _assemble_block(
        ctx=ctx,
        result=result,
        template=template,
        query=query,
        intent=intent,
        query_spec=query_spec,
        source_suffix="生成 SQL",
        block_id=target_block_id,
    )
    if target_block_id and block.get("id") != target_block_id:
        block["id"] = target_block_id
    if block.get("type") == "summary":
        # 文字总结板块：取数完成后按用户提问把指标结果转写为文字正文
        _fill_summary_text(block, question=query or question)
    if degrade_hint:
        block["hint"] = degrade_hint
    if log:
        logger.info(
            "专题 SQL 生成成功: session=%s, template=%s, rows=%s, truncated=%s, kind=%s, sql=%s",
            session_id, template, len(raw_rows or []), bool(result.get("truncated")),
            result.get("result_kind"), sql[:1000],
        )
        if degrade_hint:
            logger.info("专题模板已降级: session=%s, hint=%s", session_id, degrade_hint)
    return block, ""


# ─────────────────────────── 板块修订（追问） ───────────────────────────

def _revise_target_block(
    *,
    target_block: dict[str, Any],
    query: str,
    ctx: TopicDataContext,
    router_intent: TopicIntent | None,
    memory_bundle: Any,
    previous_question: str,
    target_block_no: int = 0,
) -> tuple[dict[str, Any] | None, str]:
    """以目标卡片为基线合并本轮修改并重新生成 SQL，保留目标卡片 id。"""
    prev_qs = target_block.get("querySpec") or {}
    if not isinstance(prev_qs, dict) or not prev_qs:
        return None, "目标卡片是旧版快照，无法自动修订，请重新提问生成"
    prev_params = dict(prev_qs.get("params") or {})
    explicit_side = _detect_side_explicit(query)
    side = explicit_side or prev_params.get("side") or ""
    explicit_dim = _detect_dimension_explicit(query)
    dimension = explicit_dim or prev_params.get("dimension") or ""
    filter_text = str((router_intent.filter if router_intent else "") or "").strip()
    explicit_tpl = _detect_template_hint(query)
    prev_tpl = target_block.get("template") or target_block.get("type")
    # 路由模板优先，规则关键词与目标卡片类型依次兜底
    template_hint = (
        (router_intent.template_hint if router_intent else None)
        or explicit_tpl
        or prev_tpl
    )
    rule_top_n, rule_clamped = _top_n_detail(query)
    # 最终以路由给出的 topN 优先，规则解析只做兜底
    if router_intent and router_intent.top_n:
        top_n = router_intent.top_n
        top_n_clamped = bool(router_intent.top_n_clamped)
    else:
        top_n = rule_top_n
        top_n_clamped = rule_clamped
    order = "asc" if any(w in query for w in ASC_WORDS) else (
        router_intent.order if router_intent else prev_params.get("order")
    )
    inherited = str(target_block.get("id") or "").strip()
    target_question = str(prev_qs.get("question") or previous_question or "")
    intent = {
        "intentType": "followup_block",
        "inheritedFromBlockId": inherited,
        "targetBlockId": inherited,
        "side": side,
        "dimension": dimension,
        "method": "rule+router" if router_intent else "rule",
        "routePlan": (
            router_intent.route_plan if router_intent else
            {"source": "rule", "reason": "基于目标卡片修订"}
        ),
    }
    if target_block_no:
        intent["targetBlockNo"] = target_block_no
    if filter_text:
        intent["filter"] = filter_text
    if top_n_clamped:
        intent["topNClamped"] = True

    # 修订统一通过 SQL 重新生成业务查询（不在 Python 中聚合或截断结果）
    modifications: list[str] = []
    prev_expand = bool(prev_params.get("expandable"))
    remove_expand = bool(_REMOVE_EXPAND_RE.search(query))
    requested_expand = bool(router_intent and router_intent.expandable) or _detect_expandable(query)
    expandable = False if remove_expand else (requested_expand or prev_expand)
    expand_hint = (
        (router_intent.expand_hint if router_intent and router_intent.expand_hint else "")
        or str(prev_params.get("expandHint") or "")
    )
    if side != (prev_params.get("side") or ""):
        modifications.append(f"只看{SIDE_LABELS.get(side, side)}")
    if dimension != (prev_params.get("dimension") or ""):
        dim_label = {"date": "日期", "type": "类型", "base": "地点/区域"}.get(dimension, dimension)
        modifications.append(f"按{dim_label}分组")
    if filter_text and filter_text != str(prev_params.get("filter") or ""):
        modifications.append(f"筛选条件：{filter_text}")
    if expandable != prev_expand:
        modifications.append("支持展开查看子级" if expandable else "取消展开只展示父级")
    if template_hint and template_hint != prev_tpl:
        # 模板描述统一使用中文名而非内部代码
        template_label = CHART_TEMPLATE_LABELS.get(template_hint)
        if template_hint == "summary":
            modifications.append("用文字总结展示")
        elif template_label:
            modifications.append(f"用{template_label}展示")
        else:
            modifications.append(f"用{template_hint}图表展示")
    if top_n:
        modifications.append(f"前{top_n}条")
    if order:
        modifications.append("升序排列" if order == "asc" else "降序排列")
    base_q = str(prev_qs.get("question") or target_block.get("title") or previous_question or query)
    normalized = ""
    if router_intent and router_intent.normalized_question and router_intent.normalized_question != query:
        normalized = router_intent.normalized_question
    question = normalized or (
        f"{base_q}；修改要求：{'，'.join([m for m in modifications if m]) or query}"
    )
    if expandable and not _detect_expandable(question):
        question = f"{question or base_q}；支持展开查看子级"
    params = {**prev_params, "side": side, "dimension": dimension}
    if filter_text:
        params["filter"] = filter_text
    if expandable:
        params["expandable"] = True
        if expand_hint:
            params["expandHint"] = expand_hint
        intent["expandable"] = True
    else:
        params.pop("expandable", None)
        params.pop("expandHint", None)
    if router_intent and router_intent.filter_interactive:
        # 修订要求在上一卡片上增加可切换筛选（如“加个红蓝切换”）
        params["filterInteractive"] = True
        intent["filterInteractive"] = True
        if router_intent.filter_options:
            params["filterOptions"] = router_intent.filter_options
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
        previous_block=target_block,
        previous_question=target_question,
        title_question=title_source,
        target_block_id=inherited,
    )
    if block and inherited and block.get("type") != "text":
        block["id"] = inherited
    return block, err


# ─────────────────────────── 板块生成主流程 ───────────────────────────

def _extract_rule_evidence(
    query: str,
    previous_block: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """提取规则特征作为意图路由的辅助线索（可能的筛选/维度/排序线索），不再直接决定执行链路。"""
    side = _detect_side(query)
    dimension = _detect_dimension(query)
    template_hint = _detect_template_hint(query)
    rank_order = None
    if _asks_ranking(query) or any(w in query for w in ASC_WORDS):
        rank_order = "asc" if any(w in query for w in ASC_WORDS) else "desc"
    top_n, top_n_clamped = _top_n_detail(query)
    evidence: dict[str, Any] = {
        "side": side,
        "dimension": dimension,
        "templateHint": template_hint,
        "topN": top_n,
        "order": rank_order,
        "isChat": any(w in query for w in CHAT_WORDS) and len(query) <= 20,
        "hasPreviousBlock": bool(previous_block),
    }
    # “按 X 筛选/切换”类问法线索，供路由判断交互式筛选（不直接决定）
    if _FILTER_SWITCH_RE.search(query):
        evidence["filterInteractive"] = True
    if _detect_expandable(query):
        evidence["expandable"] = True
    if top_n_clamped:
        evidence["topNClamped"] = True
    return evidence


def _generate(
    query: str,
    *,
    database_id: str = "",
    database_name: str = "",
    memory_bundle: Any = None,
    previous_block: dict[str, Any] | None = None,
    previous_question: str = "",
    session_id: str = "",
    conversation_blocks: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """生成一个专题板块（意图识别为唯一决策入口，每轮必调路由，规则仅提供辅助线索）。"""
    query = (query or "").strip()
    if not query:
        block = _make_text_block("请输入问题", "请输入要展示的分析内容。", query)
        return block, block.get("intent") or {}

    # 会话可见卡片目录：地图块已独立到地图页，不参与主看板卡片编号
    block_list = [b for b in (conversation_blocks or []) if isinstance(b, dict)]
    visible_list = _visible_session_blocks(block_list)
    session_map_block = _map_block_of(block_list)
    if previous_block is None and block_list:
        previous_block = block_list[-1]
    cards = project_topic_cards(visible_list) if visible_list else []
    map_layer_catalog = _build_map_layer_catalog(session_map_block)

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
            cards=cards,
            map_layers=map_layer_catalog,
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
    dimension = router_intent.dimension or rule_evidence.get("dimension") or ""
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

    # 显式「修改地图第 N 个图层」确定性归类为地图图层修订，避免路由误判为新增图层
    if (
        session_map_block is not None
        and router_intent.tool != "topic_block_revise"
        and _parse_map_layer_no(query) is not None
    ):
        logger.info(
            "专题显式地图图层编号纠正路由工具: session=%s, from=%s, to=topic_block_revise, query=%s",
            session_id, router_intent.tool, query[:100],
        )
        router_intent.tool = "topic_block_revise"
        router_intent.intent_type = "followup_block"

    # ── 3. 按路由结果执行：说明 / 澄清（正文使用面向用户的 reply，不暴露内部 reason） ──
    if router_intent.tool == "topic_direct_answer" or router_intent.intent_type == "direct_answer":
        intent = {**base_intent, "intentType": "direct_answer", "routePlan": rt_plan}
        reply_text = router_intent.reply or (
            "我是专题定制助手：可以逐个提问生成可视化板块，例如「各区域销售额」「各品类订单数量」。"
            "也可以追问已有板块，如「只看线上渠道」「换成饼图」「按品类看」。"
        )
        block = _make_text_block("专题定制助手", reply_text, query, intent)
        return block, intent
    if router_intent.tool == "topic_clarify" or router_intent.intent_type == "clarify":
        intent = {**base_intent, "intentType": "clarify", "routePlan": rt_plan}
        clarify_question = (router_intent.clarify_question or "").strip()
        clarify_options = list(router_intent.clarify_options or [])
        if clarify_question:
            reply_text = router_intent.reply or clarify_question
            intent["clarifyQuestion"] = clarify_question
            if clarify_options:
                intent["clarifyOptions"] = clarify_options
        else:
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
        target_block: dict[str, Any] | None = None
        target_no = 0
        # 目标绑定层：显式“第 N 个图/编号 N”由后端确定性绑定，不依赖大模型稳定性
        explicit_no = _parse_target_block_no(query)
        explicit_layer_no = _parse_map_layer_no(query)
        map_block_for_revise = _map_block_of(block_list)
        map_revision = False
        target_layer: dict[str, Any] | None = None
        target_layer_no = 0
        if map_block_for_revise is not None:
            normalized_map = normalize_map_block(map_block_for_revise)
            map_layers = [item for item in (normalized_map.get("layers") or []) if isinstance(item, dict)]
            if explicit_layer_no is not None:
                if 1 <= explicit_layer_no <= len(map_layers):
                    map_revision = True
                    target_layer_no = explicit_layer_no
                    target_layer = map_layers[explicit_layer_no - 1]
                else:
                    intent = {
                        **base_intent,
                        "intentType": "clarify",
                        "targetLayerNo": explicit_layer_no,
                        "routePlan": rt_plan,
                    }
                    logger.info(
                        "专题地图图层编号越界，不执行查询: session=%s, layerNo=%s, layerCount=%s",
                        session_id, explicit_layer_no, len(map_layers),
                    )
                    text = f"当前地图只有 {len(map_layers)} 个图层，没有第 {explicit_layer_no} 个图层。请核对图层编号后再试。"
                    block = _make_text_block("地图图层编号不存在", text, query, intent)
                    return block, intent
            else:
                router_layer_id = str(router_intent.layer_id or "").strip()
                router_block_id = str(router_intent.block_id or "").strip()
                map_block_id = str(normalized_map.get("id") or "")
                picked_visible = next(
                    (b for b in visible_list if str(b.get("id") or "") == router_block_id),
                    None,
                ) if router_block_id else None
                if router_layer_id:
                    _, matched_layer = find_layer_by_id(normalized_map, router_layer_id)
                    if matched_layer is not None and str(matched_layer.get("id") or "") == router_layer_id:
                        map_revision = True
                        target_layer = matched_layer
                if not map_revision and explicit_no is None and picked_visible is None:
                    prev_is_map = (
                        isinstance(previous_block, dict)
                        and str(previous_block.get("id") or "") == map_block_id
                    )
                    if (
                        (router_block_id and router_block_id == map_block_id)
                        or prev_is_map
                        or ("图层" in str(query or ""))
                    ):
                        map_revision = True
                if map_revision and target_layer is None:
                    target_layer = map_layers[-1] if map_layers else None
                    if target_layer is not None:
                        if previous_question:
                            matched = next(
                                (item for item in map_layers
                                 if str(item.get("query") or "").strip() == str(previous_question).strip()),
                                None,
                            )
                            if matched is not None:
                                target_layer = matched
                        target_layer_no = map_layers.index(target_layer) + 1 if target_layer in map_layers else len(map_layers)
        if map_revision and isinstance(target_layer, dict):
            target_id = str(map_block_for_revise.get("id") or "")
            target_layer_id = str(target_layer.get("id") or "")
            pseudo_block = layer_as_revision_block(
                map_block_for_revise, target_layer_id, layer=target_layer,
            )
            if pseudo_block is None or not isinstance(pseudo_block.get("querySpec"), dict) or not pseudo_block.get("querySpec"):
                intent = {
                    **base_intent,
                    "intentType": "followup_failed",
                    "targetBlockId": target_id,
                    "targetLayerId": target_layer_id,
                    "error": "目标图层是旧版快照，无法自动修订",
                    "routePlan": rt_plan,
                }
                block = _make_text_block(
                    "修改失败",
                    "目标地图图层是旧版快照，无法自动修订，请重新提问生成该图层。",
                    query,
                    intent,
                )
                return block, intent
            logger.info(
                "专题地图图层修订目标定位: session=%s, layerNo=%s, layerId=%s, name=%s, explicitNo=%s, routerLayerId=%s",
                session_id, target_layer_no, target_layer_id,
                target_layer.get("name") or "", explicit_layer_no if explicit_layer_no is not None else "",
                router_intent.layer_id or "",
            )
            revise_intent = {
                **base_intent,
                "intentType": "followup_block",
                "targetBlockId": target_id,
                "inheritedFromBlockId": target_id,
                "targetLayerId": target_layer_id,
                "targetLayerNo": target_layer_no,
                "routePlan": rt_plan,
            }
            block, err = _revise_target_block(
                target_block=pseudo_block,
                query=query,
                ctx=ctx,
                router_intent=router_intent,
                memory_bundle=memory_bundle,
                previous_question=previous_question,
                target_block_no=0,
            )
            if block:
                if str(block.get("type") or "") != "map":
                    fail_intent = {
                        **revise_intent,
                        "intentType": "followup_failed",
                        "error": "地图图层仅支持地图展示",
                    }
                    fail_block = _make_text_block(
                        "修改失败",
                        "地图图层仅支持以地图方式展示，原图层保持不变。请换一种地图展示要求再试。",
                        query,
                        fail_intent,
                    )
                    return fail_block, fail_intent
                block_intent = dict(block.get("intent") or revise_intent)
                block_intent.update({
                    "intentType": "followup_block",
                    "targetBlockId": target_id,
                    "inheritedFromBlockId": target_id,
                    "targetLayerId": target_layer_id,
                    "targetLayerNo": target_layer_no,
                })
                block["intent"] = block_intent
                logger.info(
                    "专题地图图层修订成功: session=%s, blockId=%s, layerId=%s, layerNo=%s",
                    session_id, target_id, target_layer_id, target_layer_no,
                )
                return block, block_intent
            fail_intent = {**revise_intent, "intentType": "followup_failed", "error": err or ""}
            fail_block = _make_text_block(
                "修改失败",
                f"修改地图图层失败：{err or '未能根据当前提问重新生成查询'}。原图层保持不变，可换种说法再试。",
                query,
                fail_intent,
            )
            return fail_block, fail_intent

        # 普通看板卡片修订：只允许落在主看板可见卡片上
        if explicit_no is not None:
            if 1 <= explicit_no <= len(visible_list):
                target_block = visible_list[explicit_no - 1]
                target_no = explicit_no
                router_pick = str(router_intent.block_id or "")
                if router_pick and router_pick != str(target_block.get("id") or ""):
                    logger.info(
                        "专题修订显式编号绑定覆盖路由目标: session=%s, blockNo=%s, routerBlockId=%s, boundBlockId=%s",
                        session_id, explicit_no, router_pick, target_block.get("id"),
                    )
            else:
                intent = {
                    **base_intent,
                    "intentType": "clarify",
                    "targetBlockNo": explicit_no,
                    "routePlan": rt_plan,
                }
                logger.info(
                    "专题修订编号越界，不执行查询: session=%s, blockNo=%s, cardCount=%s",
                    session_id, explicit_no, len(visible_list),
                )
                text = f"当前会话只有 {len(visible_list)} 张卡片，没有第 {explicit_no} 张。请核对卡片编号后再试。"
                block = _make_text_block("卡片编号不存在", text, query, intent)
                return block, intent
        if target_block is None:
            pick_id = str(router_intent.block_id or "").strip()
            if pick_id:
                matched_idx = next(
                    (idx for idx, b in enumerate(visible_list) if str(b.get("id") or "") == pick_id),
                    None,
                )
                if matched_idx is not None:
                    target_block = visible_list[matched_idx]
                    target_no = matched_idx + 1
                elif previous_block is not None and pick_id != str(previous_block.get("id") or ""):
                    logger.warning(
                        "专题修订 blockId 不在会话可见卡片中，回落上一板块: session=%s, modelBlockId=%s",
                        session_id, pick_id,
                    )
            if target_block is None and previous_block is not None and str(previous_block.get("type") or "") != "map":
                target_block = previous_block
                fallback_id = str(previous_block.get("id") or "")
                for idx, b in enumerate(visible_list):
                    if str(b.get("id") or "") == fallback_id:
                        target_no = idx + 1
                        break
            if target_block is None and visible_list:
                target_block = visible_list[-1]
                target_no = len(visible_list)
        if target_block is None:
            intent = {**base_intent, "intentType": "clarify", "routePlan": rt_plan}
            block = _make_text_block("没有可修订的板块", "当前会话还没有可修改的板块，请先提问生成一个板块。", query, intent)
            return block, intent
        target_id = str(target_block.get("id") or "").strip()
        logger.info(
            "专题修订目标定位: session=%s, targetBlockNo=%s, targetBlockId=%s, title=%s, explicitNo=%s, routerBlockId=%s, routerBlockNo=%s",
            session_id, target_no or "", target_id, target_block.get("title") or "",
            explicit_no if explicit_no is not None else "", router_intent.block_id or "",
            router_intent.block_no if router_intent.block_no is not None else "",
        )
        revise_intent = {
            **base_intent,
            "intentType": "followup_block",
            "targetBlockId": target_id,
            "inheritedFromBlockId": target_id,
            "routePlan": rt_plan,
        }
        if target_no:
            revise_intent["targetBlockNo"] = target_no
        block, err = _revise_target_block(
            target_block=target_block,
            query=query,
            ctx=ctx,
            router_intent=router_intent,
            memory_bundle=memory_bundle,
            previous_question=previous_question,
            target_block_no=target_no,
        )
        if block:
            logger.info(
                "专题追问修订成功: session=%s, blockId=%s, targetBlockNo=%s, type=%s",
                session_id, block.get("id"), target_no or "", block.get("type"),
            )
            return block, block.get("intent", revise_intent)
        # 修订失败不回落生成新板块，保持原卡片不变并返回明确提示
        logger.info(
            "路由选择的板块修订未成功，保持原卡片不变: session=%s, blockId=%s, err=%s",
            session_id, target_id, err,
        )
        fail_intent = {
            **revise_intent,
            "intentType": "followup_failed",
            "error": err or "",
        }
        fail_block = _make_text_block(
            "修改失败",
            f"修改卡片失败：{err or '未能根据当前提问重新生成查询'}。原卡片保持不变，可换种说法再试。",
            query,
            fail_intent,
        )
        return fail_block, fail_intent

    # 新板块一律通过 SQL 生成器查询数据库（Python 不做聚合计算）
    gen_intent = {**base_intent, "intentType": "new_block", "routePlan": rt_plan,
                  "normalizedQuestion": query_for_sql}
    gen_params: dict[str, Any] = {
        "side": side,
        "dimension": dimension,
        "template": explicit_tpl,
    }
    if router_intent.filter:
        gen_params["filter"] = router_intent.filter
        gen_intent["filter"] = router_intent.filter
    if router_intent.filter_interactive:
        gen_params["filterInteractive"] = True
        gen_intent["filterInteractive"] = True
        if router_intent.filter_options:
            gen_params["filterOptions"] = router_intent.filter_options
    # 层级展开：路由判定或规则线索命中用户明确要求时开启，不默认生成
    expandable = bool(router_intent.expandable or rule_evidence.get("expandable"))
    if expandable:
        gen_params["expandable"] = True
        gen_intent["expandable"] = True
        if router_intent.expand_hint:
            gen_params["expandHint"] = router_intent.expand_hint
    if router_intent.top_n:
        gen_params["topN"] = router_intent.top_n
        if router_intent.top_n_clamped:
            gen_params["topNClamped"] = True
            gen_intent["topNClamped"] = True
    elif rule_evidence.get("topN"):
        # 路由未给出数量时用规则解析兜底，超过上限同样按上限截断并标记
        gen_params["topN"] = rule_evidence["topN"]
        if rule_evidence.get("topNClamped"):
            gen_params["topNClamped"] = True
            gen_intent["topNClamped"] = True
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
        if len(out) >= max(1, int(topic_config.TOPIC_METADATA_MAX_BLOCKS)):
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
        max_blocks = max(1, int(topic_config.TOPIC_METADATA_MAX_BLOCKS))
        for key, value in list(raw.items())[:max_blocks]:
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
        max_blocks = max(1, int(topic_config.TOPIC_METADATA_MAX_BLOCKS))
        for key, value in list(raw.items())[:max_blocks]:
            if isinstance(value, dict):
                out[str(key)[:80]] = value
    return out


def _evict_metadata_lru(
    mapping: dict[str, Any],
    limit: int,
    *,
    active_ids: list[str] | None = None,
    label: str = "",
) -> list[str]:
    """按最近使用顺序淘汰超出上限的元数据项，优先淘汰已不在当前卡片集合中的旧 id。"""
    if limit <= 0 or len(mapping) <= limit:
        return []
    active = [str(x) for x in (active_ids or []) if str(x).strip()]
    active_set = set(active)
    evicted: list[str] = []
    # 先淘汰已不存在于当前卡片集合中的最旧条目
    for key in list(mapping.keys()):
        if len(mapping) <= limit:
            break
        if key not in active_set:
            mapping.pop(key, None)
            evicted.append(key)
    # 仍超限时按最旧顺序淘汰
    for key in list(mapping.keys()):
        if len(mapping) <= limit:
            break
        mapping.pop(key, None)
        evicted.append(key)
    if evicted:
        logger.info("会话元数据超限按 LRU 淘汰: %s, evicted=%s", label or "metadata", evicted[:20])
    return evicted


def _save_conv_snapshots(
    conv_id: str,
    blocks: dict[str, dict[str, Any]],
    active_ids: list[str] | None = None,
) -> None:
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
        limit = max(1, int(topic_config.TOPIC_METADATA_MAX_BLOCKS))
        active = list(active_ids or [])
        for block_id, block in blocks.items():
            if not block_id or not isinstance(block, dict):
                continue
            key = str(block_id)[:80]
            snap = dict(block)
            # 布局由 blockLayout 单独管理，快照中不必重复保存
            snap.pop("layout", None)
            snap = slim_map_block(snap)
            # 重新写入时先移除再追加，保证字典顺序即最近使用顺序（LRU）
            snaps.pop(key, None)
            snaps[key] = snap
            if key not in active:
                active.append(key)
        _evict_metadata_lru(snaps, limit, active_ids=active, label="blockSnapshots")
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
        key = str(block_id)
        specs.pop(key, None)
        specs[key] = {"querySpec": query_spec, "refreshedAt": refreshed_at}
        limit = max(1, int(topic_config.TOPIC_METADATA_MAX_BLOCKS))
        _evict_metadata_lru(specs, limit, label="blockQuerySpecs")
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


def _fold_map_layer_delta(blocks: list[dict[str, Any]], delta: dict[str, Any]) -> str:
    """把地图图层增量块折叠到目标地图卡片；返回本次实际作用的地图卡片 id。"""
    layer = delta.get("layer") if isinstance(delta.get("layer"), dict) else {}
    if not layer:
        return ""
    target_id = str(delta.get("targetBlockId") or "")
    is_update = str(delta.get("type") or "") == "map_layer_update"
    target_idx = next(
        (idx for idx, b in enumerate(blocks) if str(b.get("id") or "") == target_id and b.get("type") == "map"),
        None,
    )
    if target_idx is None and not is_update:
        target_idx = next((idx for idx, b in enumerate(blocks) if b.get("type") == "map"), None)
    if target_idx is not None:
        if is_update:
            blocks[target_idx] = replace_layer_in_map(
                blocks[target_idx], str(delta.get("layerId") or ""), layer,
            )
        else:
            blocks[target_idx] = append_layer_to_map(blocks[target_idx], layer)
        return str(blocks[target_idx].get("id") or target_id)
    new_block = map_block_from_layer(
        layer,
        block_id=target_id or str(delta.get("id") or ""),
        title=str(delta.get("title") or ""),
    )
    blocks.append(new_block)
    return str(new_block.get("id") or "")


def _parse_extra_hidden_ids(session: dict[str, Any]) -> set[str]:
    """解析会话 extraData 中持久化隐藏（已删除）的卡片 id 集合。"""
    extra = _parse_metadata(session.get("extraData"))
    raw = extra.get("hiddenBlockIds") if isinstance(extra, dict) else None
    if not isinstance(raw, list):
        return set()
    limit = max(1, int(topic_config.TOPIC_METADATA_MAX_BLOCKS))
    return {
        str(item).strip() for item in raw[:limit]
        if str(item).strip()
    }


def _load_conversation_state(conv_id: str) -> tuple[dict[str, Any], str]:
    """加载会话并返回 (会话信息, 最近一次生成或修订触达的卡片 id)。"""
    resp = chat_client.get_session(conv_id)
    if not resp.get("success") or not resp.get("data"):
        raise HTTPException(status_code=404, detail="会话不存在")
    session = resp["data"]
    layouts = _parse_extra_layouts(session)
    block_specs = _parse_extra_block_specs(session)
    snapshots = _parse_extra_snapshots(session)
    hidden_ids = _parse_extra_hidden_ids(session)
    messages = (chat_client.get_messages(conv_id).get("data") or [])
    blocks: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    last_touched = ""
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
            if str(raw_block.get("type") or "") in ("map_layer", "map_layer_update"):
                if str(raw_block.get("targetBlockId") or "") in hidden_ids:
                    continue
                touched = _fold_map_layer_delta(blocks, raw_block)
                if touched:
                    last_touched = touched
                continue
            if str(raw_block.get("id") or "") in hidden_ids:
                continue
            merged_block = _apply_layout(raw_block, layouts)
            merged_block = _apply_query_override(merged_block, block_specs)
            merged_block = normalize_map_block(merged_block)
            # 相同 id 的块后出现的覆盖先出现的（兼容历史合并快照与原地修订）
            same_idx = next(
                (idx for idx, b in enumerate(blocks) if str(b.get("id") or "") == str(merged_block.get("id") or "")),
                None,
            )
            if same_idx is not None:
                blocks[same_idx] = merged_block
            else:
                blocks.append(merged_block)
            last_touched = str(merged_block.get("id") or last_touched)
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
    # 最近触达卡片被隐藏或不存在时，回落到最后一个可见卡片
    visible_ids = {str(b.get("id") or "") for b in blocks}
    if last_touched not in visible_ids:
        last_touched = str(blocks[-1].get("id") or "") if blocks else ""
    info = _conversation_from_session(session)
    info["messages"] = history
    info["blocks"] = blocks
    return info, last_touched


def _load_conversation(conv_id: str) -> dict[str, Any]:
    info, _ = _load_conversation_state(conv_id)
    return info


def _clear_conv_block_overrides(conv_id: str, block_id: str) -> None:
    """清理指定卡片残留的刷新快照与查询覆盖，避免旧数据/旧 SQL 覆盖原地修订结果。"""
    if not conv_id or not block_id:
        return
    try:
        resp = chat_client.get_session(conv_id)
        if not resp.get("success") or not isinstance(resp.get("data"), dict):
            return
        extra = _parse_metadata(resp["data"].get("extraData"))
        changed = False
        for key in ("blockSnapshots", "blockQuerySpecs"):
            mapping = extra.get(key)
            if isinstance(mapping, dict) and str(block_id) in mapping:
                cleaned = dict(mapping)
                cleaned.pop(str(block_id), None)
                extra[key] = cleaned
                changed = True
        if changed:
            chat_client.update_session(conv_id, extraData=json.dumps(extra, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        logger.warning("清理专题卡片旧覆盖失败: conv=%s, block=%s, err=%s", conv_id, block_id, exc)


def _load_memory_for_session(conv_id: str, query: str) -> topic_memory.MemoryBundle:
    try:
        return topic_memory.prepare_memory(conv_id, query)
    except Exception as exc:  # noqa: BLE001
        logger.warning("专题记忆加载失败，降级无记忆: %s", exc)
        return topic_memory.MemoryBundle()


def _load_conversation_context(conv_id: str) -> dict[str, Any]:
    """一次加载会话上下文：可见卡片目录、最近触达卡片与默认上一板块。

    避免同一轮中多次读取会话造成卡片状态不一致，供意图路由按编号选卡与修订目标绑定共用。
    """
    try:
        conv, last_touched = _load_conversation_state(conv_id)
        blocks = [
            dict(b) for b in (conv.get("blocks") or []) if isinstance(b, dict)
        ]
        block: dict[str, Any] | None = None
        if last_touched:
            found = next(
                (b for b in blocks if str(b.get("id") or "") == str(last_touched)),
                None,
            )
            if isinstance(found, dict):
                block = dict(found)
        if block is None and blocks:
            block = dict(blocks[-1])
        previous_question = ""
        for msg in reversed(conv.get("messages") or []):
            if str(msg.get("role") or "") == "user":
                previous_question = str(msg.get("content") or "")
                break
        return {
            "blocks": blocks,
            "last_touched": last_touched,
            "previous_block": block,
            "previous_question": previous_question,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取会话上下文失败: conv=%s, err=%s", conv_id, exc)
        return {
            "blocks": [],
            "last_touched": "",
            "previous_block": None,
            "previous_question": "",
        }


def _prepare_previous_block(conv_id: str) -> tuple[dict[str, Any] | None, str]:
    """读取最近一次生成或修订触达的看板卡片（兼容旧调用，内部复用会话上下文加载）。"""
    context = _load_conversation_context(conv_id)
    return context.get("previous_block"), str(context.get("previous_question") or "")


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


@router.get("/conversations/{conv_id}/map")
def get_conversation_map(conv_id: str):
    """读取会话当前地图块（精简结构），供独立地图页打开时自动恢复已有图层。"""
    conv = _load_conversation(conv_id)
    map_block = _map_block_of(conv.get("blocks") or [])
    slim_block = None
    if isinstance(map_block, dict):
        slim_block = slim_map_block(normalize_map_block(map_block))
    return {
        "success": True,
        "serverTime": _now_iso(),
        "data": {
            "convId": conv_id,
            "databaseId": str(conv.get("databaseId") or ""),
            "databaseName": str(conv.get("databaseName") or ""),
            "mapBlock": slim_block,
        },
    }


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


@router.delete("/conversations/{conv_id}/blocks/{block_id}")
def delete_conversation_block(conv_id: str, block_id: str):
    """持久化隐藏会话中的指定卡片并清理旧快照与记忆产物，保持前后端编号一致。"""
    target_id = str(block_id or "").strip()
    if not target_id:
        raise HTTPException(status_code=400, detail="卡片 id 不能为空")
    resp = chat_client.get_session(conv_id)
    if not resp.get("success") or not isinstance(resp.get("data"), dict):
        raise HTTPException(status_code=404, detail="会话不存在")
    extra = _parse_metadata(resp["data"].get("extraData"))
    limit = max(1, int(topic_config.TOPIC_METADATA_MAX_BLOCKS))
    raw_hidden = extra.get("hiddenBlockIds")
    hidden = (
        [str(item).strip() for item in raw_hidden if str(item).strip()]
        if isinstance(raw_hidden, list)
        else []
    )
    if target_id not in hidden:
        hidden.append(target_id)
    extra["hiddenBlockIds"] = hidden[-limit:]
    for key in ("blockSnapshots", "blockQuerySpecs"):
        mapping = extra.get(key)
        if isinstance(mapping, dict) and str(target_id) in mapping:
            cleaned = dict(mapping)
            cleaned.pop(str(target_id), None)
            extra[key] = cleaned
    if not chat_client.update_session(
        conv_id, extraData=json.dumps(extra, ensure_ascii=False)
    ).get("success"):
        raise HTTPException(status_code=503, detail="删除卡片失败")
    try:
        topic_memory.remove_block_artifacts(conv_id, target_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("删除卡片后清理记忆产物失败: conv=%s, block=%s, err=%s", conv_id, target_id, exc)
    logger.info("专题卡片已持久化隐藏: session=%s, block=%s", conv_id, target_id)
    return {"success": True, "message": "卡片已删除", "data": {"blockId": target_id}}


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
    # 一次加载会话卡片目录与默认上一板块，供目标绑定与后续地图/修订落库复用
    context = await asyncio.to_thread(_load_conversation_context, conv_id)
    previous_block = context.get("previous_block")
    previous_question = str(context.get("previous_question") or "")
    conv_blocks: list[dict[str, Any]] = [
        b for b in (context.get("blocks") or []) if isinstance(b, dict)
    ]
    block, intent = await asyncio.to_thread(
        _generate,
        payload.query,
        database_id=database_id,
        database_name=database_name,
        memory_bundle=memory,
        previous_block=previous_block,
        previous_question=previous_question,
        session_id=conv_id,
        conversation_blocks=conv_blocks,
    )
    is_revision_intent = str(intent.get("intentType") or "") == "followup_block"
    revision_target_id = str(intent.get("targetBlockId") or "").strip() if is_revision_intent else ""
    revision_applied = False
    reply = _assistant_reply(block)
    stored_block: dict[str, Any] = block
    response_block: dict[str, Any] = block
    merged_snapshot: dict[str, Any] | None = None
    merged_snapshot_id = ""

    if is_revision_intent and revision_target_id and _is_dashboard_block(block):
        target_card = next(
            (b for b in conv_blocks if str(b.get("id") or "") == revision_target_id),
            None,
        )
        if block.get("type") == "map":
            existing_map = _map_block_of(conv_blocks)
            if target_card is not None and target_card.get("type") == "map":
                # 地图图层修订：按目标图层 id 精确替换，其他图层保持不变
                normalized_target = normalize_map_block(target_card)
                layers = [item for item in (normalized_target.get("layers") or []) if isinstance(item, dict)]
                target_layer_id = str(intent.get("targetLayerId") or "").strip()
                if not target_layer_id and layers:
                    matched = next(
                        (item for item in layers
                         if previous_question
                         and str(item.get("query") or "").strip() == str(previous_question).strip()),
                        None,
                    ) or layers[-1]
                    target_layer_id = str(matched.get("id") or "")
                layer = make_layer_from_block(block, name=str(block.get("title") or ""))
                merged_map = replace_layer_in_map(target_card, target_layer_id, layer)
                stored_block = make_map_layer_update_delta(
                    revision_target_id, target_layer_id, layer, title=str(block.get("title") or ""),
                )
                response_block = merged_map
                merged_snapshot = merged_map
                merged_snapshot_id = revision_target_id
                revision_applied = True
                reply = f"已更新地图图层：{layer.get('name') or '地图图层'}"
                logger.info(
                    "专题地图图层修订: session=%s, target=%s, layerId=%s, totalLayers=%s",
                    conv_id, revision_target_id, target_layer_id, len(merged_map.get("layers") or []),
                )
            else:
                # 非地图卡片改为地图：原图表保持不变，结果追加为地图页新图层
                layer = make_layer_from_block(block, name=str(block.get("title") or ""))
                if existing_map is not None:
                    merged_map = append_layer_to_map(existing_map, layer)
                    stored_block = make_map_layer_delta(
                        str(existing_map.get("id") or ""), layer, title=str(block.get("title") or ""),
                    )
                    response_block = merged_map
                    merged_snapshot = merged_map
                    merged_snapshot_id = str(existing_map.get("id") or "")
                    reply = f"已在地图页面添加图层：{layer.get('name') or '地图图层'}（原卡片保持不变）"
                else:
                    new_map_block = map_block_from_layer(
                        layer,
                        block_id=f"blk_{uuid.uuid4().hex[:8]}",
                        title=str(block.get("title") or "地图"),
                    )
                    stored_block = new_map_block
                    response_block = new_map_block
                    reply = f"已在地图页面添加图层：{layer.get('name') or '地图图层'}（原卡片保持不变）"
                # 原卡片未被修改：不清空其覆盖，不标记 revision_applied
                revision_applied = False
                is_revision_intent = False
                intent = {
                    **intent,
                    "intentType": "new_block",
                    "originalRevisionTargetId": revision_target_id,
                }
                logger.info(
                    "非地图卡片改地图已转为地图图层: session=%s, originalTarget=%s, layer=%s",
                    conv_id, revision_target_id, layer.get("name"),
                )
        else:
            # 普通看板卡片修订：沿用目标卡片 id 原地替换
            if block.get("id") != revision_target_id:
                block["id"] = revision_target_id
            stored_block = block
            response_block = block
            revision_applied = True
            reply = f"已更新卡片：{block.get('title') or '分析卡片'}"
    elif isinstance(block, dict) and block.get("type") == "map":
        # 新地图提问：一个问题对应一个图层，已有地图块则追加新图层
        existing_map = _map_block_of(conv_blocks)
        if existing_map:
            layer = make_layer_from_block(block, name=str(block.get("title") or ""))
            merged_map = append_layer_to_map(existing_map, layer)
            stored_block = make_map_layer_delta(
                str(existing_map.get("id") or ""), layer, title=str(block.get("title") or ""),
            )
            response_block = merged_map
            merged_snapshot = merged_map
            merged_snapshot_id = str(existing_map.get("id") or "")
            reply = f"已在地图页面添加图层：{layer.get('name') or '地图图层'}"
            logger.info(
                "专题地图图层合并: session=%s, target=%s, layer=%s, totalLayers=%s",
                conv_id, existing_map.get("id"), layer.get("name"),
                len(merged_map.get("layers") or []),
            )
        else:
            normalized_block = normalize_map_block(block)
            response_block = normalized_block
            stored_block = normalized_block
            first_layers = [item for item in (normalized_block.get("layers") or []) if isinstance(item, dict)]
            first_layer_name = str((first_layers[0] if first_layers else {}).get("name") or normalized_block.get("title") or "地图图层")
            reply = f"已在地图页面添加图层：{first_layer_name}"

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
        _make_result_title(payload.query, max_len=int(topic_config.TOPIC_FIRST_TITLE_MAX_CHARS)) if is_first else "",
    )
    if not batch_resp.get("success"):
        raise HTTPException(
            status_code=503,
            detail=f"写入对话消息失败：{batch_resp.get('error') or batch_resp.get('message') or ''}",
        )
    # 原地修订落库后先清理旧快照/旧查询覆盖，避免重载时被旧数据覆盖
    if revision_applied and revision_target_id:
        await asyncio.to_thread(_clear_conv_block_overrides, conv_id, revision_target_id)
    # 图层合并/修订成功落库后同步保存合并快照，保证后续刷新与重载基于最新完整图层集合
    if merged_snapshot is not None and merged_snapshot_id:
        active_ids = [
            str(b.get("id") or "") for b in conv_blocks if isinstance(b, dict) and b.get("id")
        ]
        for extra_block in (block, response_block):
            if isinstance(extra_block, dict) and extra_block.get("id"):
                extra_id = str(extra_block.get("id"))
                if extra_id not in active_ids:
                    active_ids.append(extra_id)
        await asyncio.to_thread(
            _save_conv_snapshots, conv_id, {merged_snapshot_id: merged_snapshot}, active_ids,
        )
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
            artifacts = topic_memory.extract_topic_artifacts(block, intent)
            if artifacts:
                topic_memory.save_turn_memory(
                    conv_id,
                    artifacts,
                    asst_seq,
                    llm_call_fn=_topic_async_llm_call,
                    summary_label="专题定制系统",
                    replaces_block_id=revision_target_id if revision_applied else "",
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("专题记忆回写失败（不影响本轮结果）: %s", exc)

    return {
        "success": True,
        "block": response_block,
        "intent": intent,
        "reply": reply,
        "conversationId": conv_id,
        # 澄清意图时附带结构化问题与候选选项，供前端渲染可点选 chips
        "clarify": (
            {
                "question": intent.get("clarifyQuestion", ""),
                "options": intent.get("clarifyOptions", []),
            }
            if isinstance(intent, dict) and intent.get("clarifyQuestion")
            else None
        ),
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
    # 交互式筛选切换（单板块）：行不含筛选列时由后端按新取值重查
    filterField: str = Field(default="", max_length=120)
    filterValue: str = Field(default="", max_length=200)


def _filter_switch_refresh(
    conv_id: str,
    blocks: list[dict[str, Any]],
    block_id: str,
    filter_field: str,
    filter_value: str,
) -> dict[str, Any]:
    """按交互式筛选新取值刷新单个板块并持久化快照，返回与批量刷新一致的响应结构。"""
    target = next(
        (b for b in blocks if isinstance(b, dict) and str(b.get("id") or "") == str(block_id)),
        None,
    )
    if not isinstance(target, dict):
        return {
            "success": True, "serverTime": _now_iso(), "blocks": [],
            "errors": [{"id": block_id, "message": "板块不存在", "stale": True}],
        }
    result = refresh_block(target, {"field": filter_field, "value": filter_value})
    if not result.get("ok") or not isinstance(result.get("block"), dict):
        logger.warning(
            "交互式筛选切换失败: session=%s, block=%s, value=%s, err=%s",
            conv_id, block_id, filter_value, result.get("error"),
        )
        return {
            "success": True, "serverTime": _now_iso(), "blocks": [],
            "errors": [{"id": block_id, "message": result.get("error") or "筛选切换失败", "stale": True}],
        }
    new_block = result["block"]
    new_hash = compute_block_hash(new_block)
    new_block["dataHash"] = new_hash
    new_block["refreshedAt"] = _now_iso()
    active_ids = [str(b.get("id") or "") for b in blocks if isinstance(b, dict) and b.get("id")]
    _save_conv_snapshots(conv_id, {block_id: new_block}, active_ids)
    logger.info(
        "交互式筛选切换完成: session=%s, block=%s, field=%s, value=%s",
        conv_id, block_id, filter_field, filter_value,
    )
    return {
        "success": True,
        "serverTime": _now_iso(),
        "blocks": [{
            "id": block_id,
            "unchanged": False,
            "block": new_block,
            "refreshedAt": new_block["refreshedAt"],
            "stale": False,
        }],
        "errors": [],
    }


@router.post("/conversations/{conv_id}/refresh")
def refresh_conversation_blocks(conv_id: str, payload: RefreshRequest | None = None):
    try:
        conv = _load_conversation(conv_id)
    except HTTPException:
        raise
    blocks = conv.get("blocks") or []
    body = payload or RefreshRequest()
    filter_value = str(body.filterValue or "").strip()
    if filter_value and len(body.blockIds or []) == 1:
        # 交互式筛选切换：仅针对单个板块按新取值重查
        return _filter_switch_refresh(
            conv_id, blocks, body.blockIds[0], str(body.filterField or "").strip(), filter_value,
        )
    result, updated_blocks = _refresh_collect(blocks, body.blockIds, body.knownHashes)
    if updated_blocks:
        active_ids = [
            str(b.get("id") or "") for b in blocks if isinstance(b, dict) and b.get("id")
        ]
        _save_conv_snapshots(conv_id, updated_blocks, active_ids)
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


def _normalize_topic_saved_blocks(blocks: list[dict]) -> list[dict]:
    """规范化待保存专题板块：地图块精简掉顶层重复平铺字段，仅保留 layers 结构。"""
    saved: list[dict] = []
    for block in blocks or []:
        if isinstance(block, dict) and str(block.get("type") or "") == "map":
            saved.append(slim_map_block(normalize_map_block(block)))
        else:
            saved.append(block)
    return saved


@router.post("/save")
def save_topic(payload: TopicSaveRequest, request: Request):
    _ensure_dir()
    now = datetime.now().isoformat(timespec="seconds")
    existing: dict | None = None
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
    saved_blocks = _normalize_topic_saved_blocks(payload.blocks)
    # 兼容旧页面/旧客户端：提交中未携带地图块但原专题已有地图块时保留原地图图层，避免保存时丢失
    has_map_block = any(
        isinstance(b, dict) and str(b.get("type") or "") == "map" for b in saved_blocks
    )
    if not has_map_block and isinstance(existing, dict):
        existing_map = _map_block_of(existing.get("blocks") or [])
        if isinstance(existing_map, dict):
            saved_blocks.append(slim_map_block(normalize_map_block(existing_map)))
    document = {
        "id": topic_id, "title": payload.title, "blocks": saved_blocks,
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
            blocks = doc.get("blocks", [])
            board_count = sum(
                1 for b in blocks
                if isinstance(b, dict) and str(b.get("type") or "") != "map"
            )
            items.append({
                "id": doc.get("id"), "title": doc.get("title"),
                "blockCount": board_count,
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
    # 试跑返回 0 行时默认阻止覆盖原卡片；用户确认后传 true 仍保存空结果
    allowEmpty: bool = False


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


class BlockTemplateRequest(BlockLocatorRequest):
    template: str = Field(min_length=1, max_length=32)


# 允许在卡片右上角手动切换的展示模板；summary/metric/map 有特殊结构，不通过该接口切换
_SWITCHABLE_TEMPLATES = {
    "bar", "bar_h", "bar_multi", "bar_stack", "combo",
    "line", "pie", "scatter", "table", "radar",
}


def _apply_block_template_switch(block: dict[str, Any], template: str) -> tuple[dict[str, Any] | None, str]:
    """把已有卡片切换为指定图表模板，不重新执行 SQL，仅重建展示配置与映射。"""
    target = str(template or "").strip().lower()
    if target not in _SWITCHABLE_TEMPLATES:
        return None, f"不支持的图表类型：{template}"
    rows = block.get("rows") if isinstance(block.get("rows"), list) else []
    if not rows:
        return None, "当前卡片没有可用于切换的明细数据，请重新生成卡片"
    columns = [str(c) for c in (block.get("columns") or [])]
    if not columns and rows and isinstance(rows[0], dict):
        columns = [str(k) for k in rows[0].keys()]
    qs = block.get("querySpec") if isinstance(block.get("querySpec"), dict) else {}
    mapping = qs.get("resultMapping") if isinstance(qs.get("resultMapping"), dict) else {}
    result_like = {
        "rows": rows,
        "columns": columns,
        "result_kind": str(mapping.get("resultKind") or "numeric"),
        "geo_points": [],
        "geo_routes": [],
    }
    if target in NEW_CHART_TEMPLATES or target == "radar":
        if validate_template(target, result_like) != target:
            reason = new_chart_degrade_hint(target, rows, columns) or (
                f"当前数据不满足{CHART_TEMPLATE_LABELS.get(target, target)}展示条件"
            )
            return None, reason
    existing_cfg = block.get("config") if isinstance(block.get("config"), dict) else {}
    unit = str(existing_cfg.get("unit") or block.get("unit") or "")
    question = str(qs.get("question") or block.get("query") or block.get("title") or "")
    cfg = build_template_config(
        target, rows, columns, existing_cfg, question=question, unit=unit,
    )
    updated = copy.deepcopy(block)
    updated["type"] = target
    updated["template"] = target
    updated["config"] = cfg
    updated.pop("hint", None)
    if target == "radar":
        indicators, series = build_radar_data(rows, columns, str(cfg.get("xField") or ""))
        if not (indicators and series):
            return None, "当前数据不满足雷达图展示条件，请重新生成卡片"
        updated["indicators"] = indicators
        updated["series"] = series
    else:
        updated.pop("indicators", None)
        updated.pop("series", None)
    new_mapping = dict(mapping)
    new_mapping.update({
        "template": target,
        "xField": cfg.get("xField", ""),
        "yField": cfg.get("yField", ""),
        "unit": cfg.get("unit", ""),
    })
    for key in ("yFields", "seriesField", "nameField", "barFields", "lineFields"):
        if key in cfg:
            new_mapping[key] = cfg[key]
        else:
            new_mapping.pop(key, None)
    qs["resultMapping"] = new_mapping
    qs["template"] = target
    updated["querySpec"] = qs
    updated["stale"] = False
    updated["refreshError"] = ""
    updated["dataHash"] = compute_block_hash(updated)
    return updated, ""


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


@router.post("/blocks/template")
def switch_block_template(payload: BlockTemplateRequest):
    """切换已有卡片的图表类型并持久化到会话快照或专题 JSON。"""
    block_id = payload.blockId.strip()
    topic_id = payload.topicId.strip()
    conv_id = payload.conversationId.strip()
    topic_doc, topic_idx = _find_topic_block_entry(topic_id, block_id)
    conv_block = _find_conversation_block(conv_id, block_id)
    source_block = topic_doc["blocks"][topic_idx] if topic_doc is not None else conv_block
    if not isinstance(source_block, dict):
        raise HTTPException(status_code=404, detail="板块不存在或已删除")
    updated, err = _apply_block_template_switch(source_block, payload.template)
    if updated is None:
        raise HTTPException(status_code=400, detail=err or "图表类型切换失败")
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
    logger.info("专题板块图表类型已切换: block=%s, template=%s", block_id, payload.template)
    return {"success": True, "message": "图表类型已切换", "data": {"block": updated}}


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

    updated, err = save_custom_sql(
        source_block, payload.sql, layer_id=payload.layerId.strip(), allow_empty=bool(payload.allowEmpty),
    )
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


@router.get("/{topic_id}/map")
def get_topic_map(topic_id: str):
    """读取已保存专题的地图块（精简结构），供历史专题与分享页地图页恢复图层。"""
    document = _read_topic(topic_id)
    if document is None:
        raise HTTPException(status_code=404, detail="专题不存在")
    map_block = _map_block_of(document.get("blocks") or [])
    slim_block = None
    if isinstance(map_block, dict):
        slim_block = slim_map_block(normalize_map_block(map_block))
    return {
        "success": True,
        "serverTime": _now_iso(),
        "data": {
            "topicId": topic_id,
            "databaseId": str(document.get("databaseId") or ""),
            "databaseName": str(document.get("databaseName") or ""),
            "mapBlock": slim_block,
        },
    }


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
