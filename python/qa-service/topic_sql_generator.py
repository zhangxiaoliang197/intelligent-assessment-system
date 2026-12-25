"""专题定制 SQL 生成器适配层。

文件定位：qa-service 专题定制模块中「无现成 SQL 的指标」的大模型 SQL 生成入口。
作用：
    1. 将当前数据源的数据集语义索引拼装为表结构上下文；
    2. 复用评估分析 agents/text_to_sql.py 的系统提示词、方言提示、SQL 提取与只读安全校验；
    3. 调用管理后台配置的活跃大模型生成只读 SELECT，并返回最终 SQL 与错误信息；
    4. 支持注入多轮对话记忆与上一板块摘要，用于补全省略/追问问题。

说明：
    本模块只生成并校验 SQL，不执行；执行与执行失败重试由上层 topic_api 完成。
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from typing import Any

from agents.sql_dialect import sql_dialect_prompt
from topic_hierarchy import EXPAND_SQL_CONTRACT
from agents.sql_caliber import render_caliber_block, split_description, validate_sql_caliber
from agents.text_to_sql import (
    TEXT_TO_SQL_SYSTEM_PROMPT,
    _clean_sql,
    _extract_sql,
    _validate_sql,
)
import topic_config
import topic_sql_harness
import topic_sql_validator
from topic_datasource import SchemaIndex, TableSchema, TopicDataContext, wrap_query_with_limit
from topic_result_infer import resolve_row_limit

logger = logging.getLogger("topic.sql_generator")


def _content_brief(content: str, limit: int = 240) -> str:
    """把模型原始返回压缩为单行摘要，用于错误提示与下一轮重试反馈。"""
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    if not text:
        return "（空）"
    return text[:limit] + ("…" if len(text) > limit else "")


def _default_row_limit(chart_hint: str | None) -> int:
    """按图表类型返回默认结果行数上限：地图点位上限高于普通图表。"""
    return resolve_row_limit(chart_hint)


def _ensure_row_limit(sql: str, dialect: str, limit: int) -> str:
    """确定性兜底：SQL 未写行数限制时按方言包装行数上限（MySQL/PostgreSQL/SQL Server/Oracle/达梦）。"""
    return wrap_query_with_limit(dialect, sql, limit)


def _load_llm_config() -> dict[str, str] | None:
    try:
        from main import load_llm_config
        cfg = load_llm_config() or {}
    except Exception:
        return None
    api_key = str(cfg.get("apiKey") or "").strip()
    api_url = str(cfg.get("apiUrl") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    if not api_key or not api_url or not model:
        return None
    return {"apiKey": api_key, "apiUrl": api_url, "model": model}


def _post_llm(cfg: dict[str, str], body: dict[str, Any], timeout: int = 30) -> dict[str, Any] | None:
    payload = dict(body)
    payload["model"] = cfg["model"]
    # 专题 SQL/总结只需要结构化输出，按配置注入 thinking 开关，避免推理 token 挤占输出上限
    thinking = topic_config.llm_thinking_payload()
    if thinking and "thinking" not in payload:
        payload["thinking"] = thinking
    req = urllib.request.Request(
        f"{cfg['apiUrl']}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {cfg['apiKey']}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("调用大模型生成 SQL 失败: %s", exc)
        return None


# ── 候选表上下文与词表辅助 ──

def _route_query_keywords() -> list[str]:
    """轨迹/路线类问题关键词（来自可配置词表，同时用于候选表加权与 SQL 轨迹提示词）。"""
    return topic_config.lexicon_list("", "routeQueryKeywords")


def _query_synonym_groups() -> list[list[str]]:
    """通用同义词组：问题命中任一词时把整组词加入匹配词集，词表可扩展。"""
    raw = topic_config.get_lexicon().get("synonymGroups")
    if not isinstance(raw, list):
        return []
    return [
        [str(word) for word in group if str(word).strip()]
        for group in raw
        if isinstance(group, list)
    ]


def _query_tokens(question: str, memory_text: str = "") -> list[str]:
    """提取问题匹配词：整词 + 中文 2~4 字切词 + 同义词扩展。"""
    q_low = str(question or "").lower()
    m_low = str(memory_text or "").lower()
    tokens: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        token = str(token or "").strip()
        if token and token not in seen and len(tokens) < 180:
            seen.add(token)
            tokens.append(token)

    for token in re.findall(r"[\u4e00-\u9fff]{2,6}|[a-zA-Z_]{3,}", f"{q_low} {m_low}")[:30]:
        add(token)
    # 中文整段长词往往无法命中字段文本，补充 2~4 字切词（如 红方、侦察、轨迹）
    for run in re.findall(r"[\u4e00-\u9fff]+", q_low):
        for size in (2, 3, 4):
            for idx in range(max(0, len(run) - size + 1)):
                add(run[idx:idx + size])
    combined = f"{q_low} {m_low}"
    for group in _query_synonym_groups():
        if any(word in combined for word in group):
            for word in group:
                add(word)
    return tokens


def _semantic_summary(table: TableSchema) -> str:
    """把数据集级语义注解压缩为表头提示，帮助大模型区分航迹点表与事件表。"""
    semantic = table.semantic if isinstance(table.semantic, dict) else {}
    parts: list[str] = []
    entity_kind = str(semantic.get("entityKind") or "").strip()
    if entity_kind:
        parts.append(f"实体类型={entity_kind}")
    track_key = semantic.get("trackGroupKey")
    if isinstance(track_key, (list, tuple)):
        keys = [str(k).strip() for k in track_key if str(k).strip()]
        if keys:
            parts.append("轨迹分组键=" + ",".join(keys))
    elif str(track_key or "").strip():
        parts.append(f"轨迹分组键={str(track_key).strip()}")
    event_time = semantic.get("eventTimeColumn")
    if isinstance(event_time, (list, tuple)):
        times = [str(k).strip() for k in event_time if str(k).strip()]
        if times:
            parts.append("事件时间列=" + ",".join(times))
    elif str(event_time or "").strip():
        parts.append(f"事件时间列={str(event_time).strip()}")
    geometry = semantic.get("geometry")
    if isinstance(geometry, dict):
        lng_col = str(geometry.get("lngColumn") or geometry.get("lng") or "").strip()
        lat_col = str(geometry.get("latColumn") or geometry.get("lat") or "").strip()
        if lng_col or lat_col:
            parts.append(f"经纬度列={lng_col or '?'},{lat_col or '?'}")
    return "；".join(parts)


# 字段展示优先级：预算不足时优先保留对地图/轨迹/时间/分类分析更关键的字段
_FIELD_ROLE_PRIORITY = (
    "lng", "lat", "seq", "path", "time", "id", "faction", "radius", "status", "measure", "dimension",
)
# 关键角色：含这些角色的表在得分不足时也应尽量保底纳入上下文（预算允许时）
_KEY_TABLE_ROLES = ("seq", "path")


def _ordered_fields(table: TableSchema, max_fields: int) -> tuple[list[Any], list[str]]:
    """按字段角色优先级与原始顺序选出待展示字段，返回 (保留字段, 省略字段名列表)。"""
    fields = list(table.fields)
    if max_fields <= 0 or len(fields) <= max_fields:
        return fields, []

    order_map = {id(field): idx for idx, field in enumerate(fields)}

    def _rank(field: Any) -> tuple[int, int]:
        role = str(getattr(field, "role", "") or "")
        priority = _FIELD_ROLE_PRIORITY.index(role) if role in _FIELD_ROLE_PRIORITY else len(_FIELD_ROLE_PRIORITY)
        return priority, order_map.get(id(field), 0)

    # 角色优先级排序会改变原始列顺序，因此先选集合再按原顺序输出，兼顾可读性
    selected_set = {
        id(field) for field in sorted(fields, key=_rank)[:max_fields]
    }
    kept: list[Any] = []
    omitted: list[str] = []
    for field in fields:
        if id(field) in selected_set:
            kept.append(field)
        else:
            omitted.append(str(getattr(field, "name", "") or ""))
    return kept, omitted


def _render_table_block(
    table: TableSchema,
    enum_values: dict[str, list[str]] | None = None,
) -> str:
    """渲染单张表的结构文本块：字段优先级保留、省略提示、描述截断与真实取值集合。"""
    max_desc = max(10, int(topic_config.TOPIC_FIELD_DESC_MAX_CHARS))
    enum_values = enum_values or {}
    header = f"\n### 表: {table.table_name}"
    if table.dataset_name and table.dataset_name != table.table_name:
        header += f" ({table.dataset_name})"
    if table.description:
        # 普通描述按预算截断；口径声明单独成行完整展示，避免关键过滤条件被截掉
        plain_desc, _caliber_text = split_description(table.description)
        if plain_desc:
            header += "\n描述: " + (
                plain_desc if len(plain_desc) <= max_desc else plain_desc[:max_desc].rstrip() + "…"
            )
        header += render_caliber_block(table.description)
    semantic_hint = _semantic_summary(table)
    if semantic_hint:
        header += f"\n语义: {semantic_hint}"
    lines = [header, "列:"]
    kept_fields, omitted_fields = _ordered_fields(
        table, max(1, int(topic_config.TOPIC_TABLE_MAX_FIELDS)),
    )
    for f in kept_fields:
        col_parts = [f"  - {f.name} ({f.data_type or 'unknown'})"]
        # 注释、注解与业务含义可能重复，去重后再拼接，避免占满描述预算
        desc_parts: list[str] = []
        for part in (
            str(f.comment).strip() if f.comment else "",
            str(f.annotation).strip() if f.annotation else "",
            f"含义: {str(f.business_meaning).strip()}" if f.business_meaning else "",
        ):
            if part and part not in desc_parts:
                desc_parts.append(part)
        desc = "；".join(desc_parts)
        if desc:
            if len(desc) > max_desc:
                desc = desc[:max_desc].rstrip() + "…"
            col_parts.append(f"-- {desc}")
        if f.role:
            col_parts.append(f"[角色: {f.role}]")
        # 低基数枚举列展示数据库真实取值集合，避免模型把业务描述直接写进 WHERE
        values = enum_values.get(str(f.name or "")) or []
        if values:
            col_parts.append(f"[真实取值: {'、'.join(values)}]")
        lines.append(" ".join(col_parts))
    if omitted_fields:
        lines.append(f"  …另有 {len(omitted_fields)} 个字段因预算未展示")
        logger.info(
            "候选表字段因预算省略: table=%s, omitted=%s, names=%s",
            table.table_name, len(omitted_fields), omitted_fields,
        )
    return "\n".join(lines)


def _score_table(table: TableSchema, tokens: list[str], route_intent: bool = False) -> float:
    """按命中词数加权打分，长词命中权重更高；轨迹类问题额外优先连续点位表。"""
    text_low = table.text.lower()
    score = 0.0
    for token in tokens:
        if token and token in text_low:
            score += float(len(token) * len(token))
    # 轨迹问题仅对同时具备 seq 序号、轨迹分组键与经纬度角色的连续点位表加权，
    # 避免单次事件表（无 seq/无多点说明）被误当作轨迹主表。
    semantic = table.semantic if isinstance(table.semantic, dict) else {}
    roles = table.roles()
    has_seq = "seq" in roles
    has_track_key = bool(semantic.get("trackGroupKey"))
    has_geo_roles = "lng" in roles and "lat" in roles
    if route_intent and has_seq and has_track_key and has_geo_roles:
        # 权重需高于事件表描述中“连续轨迹请使用航迹点”等反向提示词的匹配分
        score += float(int(topic_config.TOPIC_ROUTE_TABLE_BOOST))
    return score


def _key_role_count(table: TableSchema) -> int:
    """统计表具备的关键角色数量，用于同分排序优先包含更多关键角色的表。"""
    roles = table.roles()
    count = 0
    if "lng" in roles and "lat" in roles:
        count += 2
    elif "lng" in roles or "lat" in roles:
        count += 1
    for role in _KEY_TABLE_ROLES:
        if role in roles:
            count += 1
    return count


def _has_key_roles(table: TableSchema) -> bool:
    """判断表是否含有经纬度配对、序号或路径等关键角色，用于预算保底纳入。"""
    roles = table.roles()
    if "lng" in roles and "lat" in roles:
        return True
    return any(role in roles for role in _KEY_TABLE_ROLES)


def _table_context(
    index: SchemaIndex,
    question: str,
    memory_text: str = "",
    ctx: TopicDataContext | None = None,
) -> tuple[str, int]:
    """把语义索引转换为 text_to_sql 需要的表结构文本。

    在数量上限与字符预算内尽量纳入更多表；按得分与关键角色数量排序输出，
    预算不足时记录被跳过的表名与得分；含经纬度/序号/路径角色的表在预算允许时保底纳入。
    传入 ctx 且 Harness 开启时，对候选表低基数列采样真实取值集合注入表结构。
    """
    max_tables = max(1, int(topic_config.TOPIC_TABLE_CONTEXT_MAX_TABLES))
    max_chars = max(1000, int(topic_config.TOPIC_TABLE_CONTEXT_MAX_CHARS))
    tokens = _query_tokens(question, memory_text)
    route_intent = any(
        word and word in str(question or "") for word in _route_query_keywords()
    )
    scored: list[tuple[float, TableSchema]] = []
    for table in index.tables:
        scored.append((_score_table(table, tokens, route_intent=route_intent), table))
    scored.sort(key=lambda item: (-item[0], -_key_role_count(item[1]), item[1].table_name))
    # 先确定候选表并采样真实取值，再渲染结构块；采样列数有全局上限（默认 40 列）
    enum_targets: list[TableSchema] = [t for _, t in scored[:max_tables]]
    seen_targets = {t.table_name for t in enum_targets}
    for _, t in scored:
        if _has_key_roles(t) and t.table_name not in seen_targets:
            enum_targets.append(t)
            seen_targets.add(t.table_name)
        if len(enum_targets) >= max_tables:
            break
    enum_map: dict[str, dict[str, list[str]]] = {}
    if ctx is not None:
        try:
            enum_map = topic_sql_harness.collect_table_enum_values(ctx, index, enum_targets)
        except Exception as exc:  # noqa: BLE001
            logger.info("候选表真实取值采样失败，已跳过枚举注入: %s", exc)
            enum_map = {}
    header = topic_sql_harness.build_fact_header() if (ctx is not None and topic_sql_harness.harness_enabled()) else ""
    parts: list[str] = [header] if header else []
    included_names: set[str] = set()
    total_chars = len(header)
    skipped: list[tuple[str, float]] = []
    rendered_blocks = 0
    for score, table in scored:
        if rendered_blocks >= max_tables:
            break
        block = _render_table_block(table, enum_map.get(table.table_name))
        if total_chars + len(block) > max_chars:
            # 首张高分表即使超预算也保留；其余表预算不足则记录并尝试后续更小的表
            if rendered_blocks:
                skipped.append((table.table_name, score))
                continue
        parts.append(block)
        rendered_blocks += 1
        included_names.add(table.table_name)
        total_chars += len(block)
    # 保底纳入：含关键角色但得分不够进入预算的表（预算与数量允许时）
    for score, table in scored:
        if table.table_name in included_names:
            continue
        if rendered_blocks >= max_tables:
            break
        if not _has_key_roles(table):
            continue
        block = _render_table_block(table, enum_map.get(table.table_name))
        if total_chars + len(block) > max_chars:
            skipped.append((table.table_name, score))
            continue
        parts.append(block)
        rendered_blocks += 1
        included_names.add(table.table_name)
        total_chars += len(block)
        logger.info("关键角色表保底纳入候选上下文: table=%s, score=%.1f", table.table_name, score)
    if skipped:
        logger.info(
            "候选表因预算或数量上限未展示: count=%s, tables=%s",
            len(skipped), [(name, round(score, 1)) for name, score in skipped[:20]],
        )
    return ("\n".join(parts) if parts else "无可用表"), rendered_blocks


def _dialect_profile(ctx: TopicDataContext) -> dict[str, str]:
    return {
        "databaseType": ctx.database_type,
        "databaseProductName": "",
        "databaseProductVersion": "",
        "identifierQuoteString": "",
        "dialect": ctx.dialect,
    }


def _finish_reason(payload: dict[str, Any] | None) -> str:
    """提取大模型响应中的 finish_reason，失败返回空串。"""
    if not isinstance(payload, dict):
        return ""
    try:
        return str(payload["choices"][0].get("finish_reason") or "")
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""


def _token_usage(payload: dict[str, Any] | None) -> str:
    """提取大模型 token 用量摘要用于诊断日志。"""
    if not isinstance(payload, dict):
        return ""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return ""
    return (
        f"prompt={usage.get('prompt_tokens', '?')},"
        f"completion={usage.get('completion_tokens', '?')},"
        f"total={usage.get('total_tokens', '?')}"
    )


def generate_sql(
    question: str,
    ctx: TopicDataContext,
    *,
    memory_text: str = "",
    chart_hint: str | None = None,
    previous_error: str = "",
    previous_note: str = "",
    extra_context: str = "",
    param_context: str = "",
    max_rows: int | None = None,
    previous_sql: str = "",
    expandable: bool = False,
    _schema_repair_left: int | None = None,
) -> dict[str, Any]:
    """调用大模型生成只读 SELECT SQL。

    Args:
        param_context: 由路由意图与数据源语义生成的角色/分组/排序提示，注入"过滤条件"段。
        max_rows: 结果行数上限，未指定时按图表类型取默认值（地图 2000，其余 500）。
        previous_sql: 上一轮生成的 SQL，与错误信息分开回传并按独立预算截断。
        _schema_repair_left: 内部参数，剩余可用的结构校验修复轮数（不对外暴露）。

    Returns:
        {"ok": bool, "sql": str, "error": str}
        - 校验修复次数用尽仍不通过时返回 fatal=True，调用方应直接报错不再重试。
    """
    cfg = _load_llm_config()
    if not cfg:
        return {"ok": False, "sql": "", "error": "未配置可用的大模型，无法生成 SQL"}

    try:
        index = ctx.index()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "sql": "", "error": f"读取数据集结构失败：{str(exc)[:200]}"}
    if not getattr(index, "tables", None):
        return {"ok": False, "sql": "", "error": "当前数据源未登记任何数据集，无法生成 SQL"}

    table_context, table_count = _table_context(index, question, memory_text, ctx=ctx)
    if table_count == 0:
        return {"ok": False, "sql": "", "error": "当前数据源没有可用表结构"}

    row_limit = int(max_rows) if max_rows and max_rows > 0 else _default_row_limit(chart_hint)
    limit_hint = (
        f"结果行数必须控制在 {row_limit} 行以内，按当前数据库方言使用 LIMIT / ROWNUM / FETCH 等分页写法，"
        "不要把全表数据都返回。"
    )
    dialect_context = sql_dialect_prompt(_dialect_profile(ctx))
    if chart_hint == "map":
        chart_context = (
            "用户希望在地图上展示点位，SQL 只返回逐条点位明细（每行一个点位），不要按坐标分组聚合。"
            "必须查询出经度列和纬度列并保留可识别的列名或别名（列名或别名包含 lng/lon/longitude 与 lat/latitude，"
            "例如 dest_lng、dest_lat），优先使用表结构中标注 [角色: lng] 与 [角色: lat] 的字段；"
            "严禁对经纬度列使用 AVG、MAX、MIN、SUM、ROUND 等聚合函数，也不要按经纬度或城市分组后取平均；"
            "同一地点有多条记录时保留每行一条，不要合并去重。"
        )
        # 涉及轨迹/路线的问题需要额外输出分组键与顺序键，供后端组装轨迹线
        if any(word in str(question or "") for word in _route_query_keywords()):
            chart_context += (
                "本次问题涉及轨迹/路线，还必须遵守："
                "1) 优先选择带有轨迹分组键、航迹点序号列（字段标注 [角色: seq] 或列名/含义含 seq 序号）"
                "且记录连续多个点位的航迹点明细表，必须使用该表逐点明细；"
                "禁止使用单次事件/告警表（如每架目标通常只有一条记录的发现记录）作为连线轨迹来源；"
                "2) SQL 返回构成轨迹的逐点明细，每行一个轨迹点，一条轨迹用至少 2 行表示；"
                "3) 必须显式选出轨迹分组列（如 track_id、order_id、route_id、aircraft_id 等能标识同一条轨迹的列）"
                "与顺序列（seq 序号列或时间列，都没有时输出 point_type 类型列），且外层 SELECT 必须保留这些列，用于按顺序连线；"
                "4) 若表中一条轨迹以起点/终点两组坐标列存储，请用 UNION ALL 将起点、终点拆成两行，"
                "输出 point_type（起点/终点）和 seq（起点为1、终点为2），外层 SELECT 保留 seq 与分组列；"
                "5) 若要求“前N条轨迹”，先在子查询中按指标排序取前 N 条轨迹，再展开输出这些轨迹的全部轨迹点，不要只返回汇总单行；"
            )
        chart_context += limit_hint
    elif chart_hint == "summary":
        chart_context = (
            "用户希望用文字总结的方式展示指标结果：SQL 应返回能够支撑文字说明的指标数据"
            "（按用户提问返回分组、明细或多指标结果，可多行），不要返回与问题无关的冗余字段。"
            + limit_hint
        )
    elif chart_hint in ("bar_multi", "bar_stack"):
        style_label = "多柱柱状图（分组柱状图）" if chart_hint == "bar_multi" else "堆叠柱状图"
        chart_context = (
            f"用户希望以{style_label}形式展示：SQL 第一列为分类维度，后续必须返回至少两个数值指标列"
            "（每个指标一列，列名即图例名称），按分类分组聚合返回多行结果；"
            "不要把多个指标合并成一列或把所有指标聚合成单行，必要时用条件聚合把不同系列拆成多列。"
            + limit_hint
        )
    elif chart_hint == "combo":
        chart_context = (
            "用户希望以柱线组合图形式展示：SQL 第一列为分类或时间维度，第二列为柱状指标（数量、规模等），"
            "第三列及以后为折线指标（比率、趋势等），至少返回两列数值指标；按用户要求的顺序返回多行分组结果，"
            "不要把所有指标聚合成单行。" + limit_hint
        )
    elif chart_hint == "scatter":
        chart_context = (
            "用户希望以散点图形式展示：SQL 必须返回两个数值列分别作为 X 轴与 Y 轴（例如两个指标或变量），"
            "每行一个数据点，保留原始明细或按对象粒度返回，不要聚合成单行，也不要只返回一个数值列；"
            "可以附带一个分类或分组文本列用于图例着色（分组数量不宜过多）。" + limit_hint
        )
    elif chart_hint == "bar_h":
        chart_context = (
            "用户希望以横向柱状图（条形图）形式展示：SQL 应返回多行分组结果"
            "（第一列为分类或排名维度，后续列为数值列），按用户问题要求的排序返回，"
            "不要把所有指标聚合成单行。" + limit_hint
        )
    elif chart_hint and chart_hint not in ("metric",):
        chart_context = (
            f"用户希望以 {chart_hint} 形式展示，SQL 应返回多行分组结果（第一列为分类/时间维度，后续列为数值），"
            "不要把所有指标聚合成单行。" + limit_hint
        )
    else:
        chart_context = "按问题需要返回结果，若问题只问一个总值可返回单行单值。" + limit_hint
    if expandable:
        # 层级展开：在图表上下文末尾追加父子两层结果契约，代码不限定任何具体业务表/字段
        chart_context += EXPAND_SQL_CONTRACT
    analysis_plan_parts = []
    if memory_text:
        analysis_plan_parts.append(
            "会话上下文（用于补全省略与指代）：\n"
            + topic_config.clip_text(memory_text, topic_config.TOPIC_SQL_MEMORY_MAX_CHARS, label="SQL记忆上下文")
        )
    if extra_context:
        analysis_plan_parts.append(
            "上一板块参考：\n"
            + topic_config.clip_text(extra_context, topic_config.TOPIC_SQL_EXTRA_MAX_CHARS, label="上一板块参考")
        )
    analysis_plan = "\n\n".join(analysis_plan_parts) or "无额外上下文，直接回答用户问题。"
    error_context = ""
    feedback_parts: list[str] = []
    if previous_error:
        feedback_parts.append(
            "上一次 SQL 在校验或数据库执行阶段返回以下错误，请修正：\n"
            f"```\n{topic_config.clip_text(previous_error, topic_config.TOPIC_SQL_ERROR_MAX_CHARS, label='SQL错误反馈')}\n```\n"
            "请结合当前数据库方言分析错误原因并重新生成正确的 SQL。"
        )
    if previous_sql:
        feedback_parts.append(
            "上一次生成的 SQL（供定位问题，请基于它修正）：\n"
            f"```sql\n{topic_config.clip_text(previous_sql, topic_config.TOPIC_SQL_PREVIOUS_SQL_MAX_CHARS, label='上一轮SQL')}\n```"
        )
    if previous_note:
        feedback_parts.append(
            "上一次 SQL 执行成功但结果不符合展示要求，请按以下反馈修正：\n"
            f"{topic_config.clip_text(previous_note, topic_config.TOPIC_SQL_PREVIOUS_NOTE_MAX_CHARS, label='SQL修复反馈')}\n"
            "请重新生成正确的 SQL。"
        )
    error_context = "\n\n".join(feedback_parts)

    try:
        system_prompt = TEXT_TO_SQL_SYSTEM_PROMPT.format(
            database_type=ctx.database_type or ctx.dialect or "ANSI",
            database_dialect_context=dialect_context,
            table_context=table_context,
            indicator_context="请直接基于当前数据源表结构生成只读业务查询 SQL。",
            question=question,
            analysis_plan=analysis_plan,
            filters=param_context or "无",
            chart_context=chart_context,
            previous_error=error_context,
        )
        # 通用 text_to_sql 提示词第 6 条要求"不要添加 LIMIT"、第 8 条要求先输出指标字段映射，专题定制需要覆盖这两条
        system_prompt += (
            "\n\n## 专题定制补充规则（优先于上方规则 6、规则 8）\n"
            f"- 必须按图表/过滤要求限制返回行数，不超过 {row_limit} 行，使用当前数据库方言支持的分页/行数限制语法。\n"
            "- 只输出一个 ```sql 代码块，代码块内只放一条可执行 SELECT/WITH；"
            "禁止输出指标字段映射、解释说明或额外代码块，代码块外不要有任何文字。\n"
            "- WHERE 条件的取值常量（阵营、状态、类型、编号等）必须来自表结构语义、过滤提示或数据集实际取值，"
            "禁止臆测编号/ID 类常量（如 case_id='xxx'）；描述性中文取值（如红方/蓝方）必须与列实际存储值一致，"
            "过滤提示中给出了实际取值时必须使用实际取值。\n"
            "- 表结构中出现 `口径:` 行时，必须按口径行执行过滤与聚合，并只输出口径规定的唯一口径列，"
            "未要求对比时禁止并列其他口径。\n"
            "- 用户问题为中文时，SELECT 输出列别名使用简洁中文业务名称（如：体系、完成度百分比、有效毁伤数量、"
            "有效毁伤记录数），保证图表坐标轴、图例与提示直接可读；不要用英文编码列作图表分类轴，优先输出名称列。\n"
            "- 只输出回答问题的维度列与目标指标列；除问题明确要求外，不要附带分子、分母、任务数等辅助计算列，"
            "避免图表把辅助列误当成展示指标。\n"
            "- 计算完成度/占比/达成率等比率指标时，必须明确分子与分母口径；分子是数量或金额合计时，"
            "分母必须是对应的计划量、目标量或总量字段，禁止直接用 COUNT(*) 记录条数或行数作为分母。\n"
            "- 比率/百分比表达式必须先把分子乘以 100.0（必须带小数点）再除以分母，或对分子、分母显式 "
            "CAST 为 DECIMAL/DOUBLE 后再相除；禁止「整数 ÷ 整数」直接整除，否则达梦/MySQL 等数据库会"
            "截断小数导致结果恒为 0。正确示例：SUM(QTY) * 100.0 / NULLIF(PLAN_QTY, 0)。\n"
            "- 多表关联计算比率时，先按主键聚合基数表（如任务/计划表）再与明细表关联，"
            "避免连接扇出放大分母或分子。\n"
            "- 若问题询问完成度/进度，但表结构中没有计划量/目标量/总量字段，不要自行编造分母；"
            "优先返回已有的数量合计与计划量原始指标，或选择字段语义最接近的计划字段并在别名中体现口径。\n"
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "sql": "", "error": f"构建 SQL 提示词失败：{str(exc)[:200]}"}

    max_tokens = max(256, int(topic_config.TOPIC_SQL_LLM_MAX_TOKENS))
    timeout = max(5, int(topic_config.TOPIC_SQL_LLM_TIMEOUT))
    body = {
        "temperature": 0.1,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"请生成能够回答用户问题的只读 SQL。用户问题：{question}"},
        ],
    }
    payload = _post_llm(cfg, body, timeout=timeout)
    finish_reason = _finish_reason(payload)
    if finish_reason == "length":
        # 输出被 token 上限截断时提高一档重试一次，避免直接拿残缺内容做 SQL 提取
        ceiling = max(max_tokens, int(topic_config.TOPIC_SQL_LLM_MAX_TOKENS_CEILING))
        bumped_tokens = min(ceiling, max(max_tokens * 2, max_tokens + 1000))
        logger.warning(
            "专题 SQL 生成输出达到 token 上限被截断，提高上限重试一次: max_tokens=%s -> %s, usage=%s",
            max_tokens, bumped_tokens, _token_usage(payload),
        )
        retry_body = {**body, "max_tokens": bumped_tokens}
        retry_payload = _post_llm(cfg, retry_body, timeout=timeout)
        if retry_payload:
            payload = retry_payload
            max_tokens = bumped_tokens
            finish_reason = _finish_reason(retry_payload)
    if not payload:
        return {"ok": False, "sql": "", "error": "调用大模型生成 SQL 失败或超时"}
    logger.info(
        "专题 SQL 生成响应: finish_reason=%s, max_tokens=%s, usage=%s",
        finish_reason or "unknown", max_tokens, _token_usage(payload) or "unknown",
    )
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return {"ok": False, "sql": "", "error": "大模型返回格式异常"}
    raw_content = str(content or "")

    sql = _extract_sql(raw_content)
    if not sql:
        logger.info("专题生成 SQL 未提取到有效 SQL: raw=%s", raw_content[:1000])
        return {
            "ok": False,
            "sql": "",
            "error": f"大模型未返回有效 SELECT SQL，模型原始返回摘要：{_content_brief(raw_content)}",
        }
    sql = _clean_sql(sql)
    if not sql:
        # 模型可能只返回了注释或说明文字，清理注释后为空；带原始摘要回传便于下一轮修正
        logger.info("专题生成 SQL 清理注释后为空: raw=%s", raw_content[:1000])
        return {
            "ok": False,
            "sql": "",
            "error": (
                "SQL 校验失败：模型返回内容清理注释后没有有效 SQL（可能只输出了注释或说明），"
                f"模型原始返回摘要：{_content_brief(raw_content)}"
            ),
        }
    sql = _ensure_row_limit(sql, ctx.dialect, row_limit)
    is_valid, error_msg = _validate_sql(sql, ctx.dialect)
    if not is_valid:
        # 通用校验器对 CTE / 窗口函数中的聚合存在误报（把 OVER() 或子查询聚合
        # 当成缺少 GROUP BY），这里只放行这一种已确认的误报场景。
        if error_msg.startswith("缺少 GROUP BY") and (
            re.search(r"\bOVER\s*\(", sql, flags=re.IGNORECASE)
            or sql.lstrip().upper().startswith("WITH")
        ):
            is_valid = True
        else:
            logger.info(
                "专题生成 SQL 校验失败: error=%s, sql=%s, raw=%s",
                error_msg[:200], sql[:1000], raw_content[:1000],
            )
            return {"ok": False, "sql": sql, "error": f"SQL 校验失败：{error_msg}"}
    # 口径校验：按候选表数据集描述中的口径声明检查过滤条件，不通过时回传错误供外层重试
    caliber_ok, caliber_msg = validate_sql_caliber(
        sql,
        [(t.table_name, t.description) for t in getattr(index, "tables", [])],
    )
    if not caliber_ok:
        logger.info(
            "专题生成 SQL 口径校验失败: error=%s, sql=%s", caliber_msg[:200], sql[:1000],
        )
        return {"ok": False, "sql": sql, "error": caliber_msg}
    # Harness 静态校验：对照数据库语义索引检查表/列/低基数列取值是否真实存在
    if topic_sql_harness.harness_enabled():
        try:
            validation = topic_sql_validator.validate_sql_against_schema(
                ctx, sql, question=question,
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("SQL 结构校验异常，已跳过（fail-open）: %s", exc)
            validation = {"checked": False, "issues": [], "reason": str(exc)}
        if validation.get("checked") and validation.get("issues"):
            issues_text = topic_sql_harness.format_schema_issues(validation["issues"])
            logger.info(
                "专题 SQL 结构校验不通过: issues=%s, sql=%s",
                [i.get("code") for i in validation["issues"]][:8], sql[:1000],
            )
            left = (
                max(0, int(topic_config.TOPIC_SQL_SCHEMA_REPAIR_MAX_ATTEMPTS))
                if _schema_repair_left is None
                else int(_schema_repair_left)
            )
            if left > 0:
                repair_note = (
                    "上一次 SQL 与本数据源的真实表结构/取值不一致，校验未通过，请严格按事实修正：\n"
                    f"{issues_text}\n"
                    "字段名必须使用对应表实际存在的字段，WHERE 取值必须使用标注的真实取值，不要臆造字段或取值。"
                )
                return generate_sql(
                    question,
                    ctx,
                    memory_text=memory_text,
                    chart_hint=chart_hint,
                    previous_error="",
                    previous_note=repair_note,
                    extra_context=extra_context,
                    param_context=param_context,
                    max_rows=max_rows,
                    previous_sql=sql,
                    expandable=expandable,
                    _schema_repair_left=left - 1,
                )
            error_text = (
                f"SQL 与数据库实际结构不一致（已自动修复 {int(topic_config.TOPIC_SQL_SCHEMA_REPAIR_MAX_ATTEMPTS)} 轮仍未通过）："
                f"\n{issues_text}"
            )
            return {"ok": False, "sql": sql, "error": error_text, "fatal": True}
    return {"ok": True, "sql": sql, "error": ""}
