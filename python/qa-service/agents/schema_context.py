"""注解驱动的渐进式数据源上下文。

文件定位：qa-service 的 agents 层新增模块，供评估分析路由阶段构建“语义地图”。

作用：
    1. 从 admin-service 的 /export/for-llm 读取数据集、字段注解、指标定义；
    2. 按问题相关性选出少量相关表，再只为这些表加载关键字段；
    3. 生成 L0 数据源概览、L1 表级摘要、L2 字段摘要，并受硬预算约束；
    4. 提供按需明细的扩展点，但不在路由阶段加载完整 DDL。

说明：
    本模块只负责“给路由看的语义摘要”，不负责 SQL 生成；
    详细字段、值枚举、关联关系仍由数据查询能力在 SQL 生成阶段自主探索。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from agents.field_text import merge_field_texts

logger = logging.getLogger("evaluation.schema_context")

# ── 预算配置 ──────────────────────────────────────────────────────
_ENV_MAX_TABLES = "EVALUATION_SCHEMA_BRIEF_MAX_TABLES"
_ENV_MAX_FIELDS = "EVALUATION_SCHEMA_BRIEF_MAX_FIELDS_PER_TABLE"
_ENV_MAX_CHARS = "EVALUATION_SCHEMA_BRIEF_MAX_CHARS"
_ENV_TTL = "EVALUATION_SCHEMA_BRIEF_TTL"

_ROLE_PRIORITY = {
    "time": 100,
    "faction": 90,
    "measure": 80,
    "dimension": 70,
    "status": 60,
    "geometry": 50,
    "id": 40,
    "name": 35,
    "lng": 50,
    "lat": 50,
    "radius": 45,
    "seq": 30,
    "path": 45,
    "altitude": 40,
    "speed": 40,
    "heading": 40,
}

_ENTITY_KIND_LABELS = {
    "air": "空中",
    "ground_facility": "地面设施",
    "base": "基地",
    "unit": "部队",
    "person": "人员",
    "organization": "组织机构",
    "task": "任务/行动",
    "area": "区域",
    "resource": "物资/装备",
    "event": "事件",
    "installation": "设施",
    "sensor": "传感器",
    "other": "其他",
}

_CACHE: dict[str, tuple[float, "SchemaIndex"]] = {}
_LOCKS: dict[str, asyncio.Lock] = {}


@dataclass
class FieldInfo:
    """一个字段的路由用语义信息。"""

    name: str
    data_type: str = ""
    meaning: str = ""
    role: str = ""
    category: str = ""
    is_primary: bool = False
    annotated: bool = False
    score: float = 0.0


@dataclass
class TableInfo:
    """一张表的路由用语义信息。"""

    dataset_id: str
    name: str
    table_name: str
    description: str = ""
    entity_kind: str = ""
    event_time_column: str = ""
    track_group_key: list[str] = field(default_factory=list)
    has_geometry: bool = False
    annotated: bool = False
    fields: list[FieldInfo] = field(default_factory=list)
    score: float = 0.0

    def field_by_name(self, name: str) -> FieldInfo | None:
        """按列名读取字段。"""
        target = str(name or "").strip().lower()
        for item in self.fields:
            if item.name.lower() == target:
                return item
        return None


@dataclass
class SchemaIndex:
    """一个数据源的完整注解索引（只缓存，不直接进入提示词）。"""

    database_id: str
    tables: list[TableInfo]
    indicators: list[dict[str, Any]]
    version: str
    loaded_at: float


@dataclass
class SchemaBrief:
    """一次路由实际使用的渐进式摘要。"""

    text: str
    tables: list[dict[str, Any]]
    indicators: list[dict[str, Any]]
    overview: dict[str, Any]
    truncated_tables: int = 0
    truncated_fields: int = 0
    chars: int = 0
    version: str = ""
    analysis_hint: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        """转为写入 routePlan 的审计结构。"""
        return {
            "overview": self.overview,
            "tables": self.tables,
            "indicatorNames": [item.get("name", "") for item in self.indicators[:10]],
            "truncatedTables": self.truncated_tables,
            "truncatedFields": self.truncated_fields,
            "chars": self.chars,
            "version": self.version,
            "levels": ["L0", "L1", "L2"],
            "analysisHint": self.analysis_hint,
        }


async def get_schema_brief(question: str, database_id: str) -> SchemaBrief:
    """读取缓存索引并生成当前问题的渐进式摘要。

    Args:
        question: 用户问题。
        database_id: 数据源 ID，空时返回空摘要。

    Returns:
        SchemaBrief；数据源不可用时返回空摘要，不影响路由继续执行。
    """
    if not database_id:
        return SchemaBrief(text="", tables=[], indicators=[], overview={})

    lock = _LOCKS.setdefault(database_id, asyncio.Lock())
    async with lock:
        index = await _get_index(database_id)
    if not index or not index.tables:
        return SchemaBrief(text="", tables=[], indicators=[], overview={})
    return build_schema_brief_from_index(question, index)


def build_schema_brief_from_index(question: str, index: SchemaIndex) -> SchemaBrief:
    """纯函数：从完整索引生成受预算约束的渐进式摘要。"""
    tokens = _tokens(question)
    question_lower = str(question or "").lower()
    max_tables = _max_tables()
    max_fields = _max_fields_per_table()
    max_chars = _max_chars()

    for table in index.tables:
        table.score = _score_table(table, tokens, question_lower)
        for field_info in table.fields:
            field_info.score = _score_field(field_info, table, tokens, question_lower)

    ranked_tables = sorted(
        index.tables,
        key=lambda item: (-item.score, item.table_name),
    )
    selected_tables = _select_tables(ranked_tables, max_tables, tokens, question_lower)

    overview = _build_overview(index, selected_tables)
    parts: list[str] = [overview]
    used = len(overview)
    written_tables: list[dict[str, Any]] = []
    truncated_tables = max(0, len(index.tables) - len(selected_tables))

    # L1 表级摘要
    l1_lines = ["【相关表摘要（按相关度排序，越靠前越相关）】"]
    selected_for_fields: list[TableInfo] = []
    for table in selected_tables:
        line = _table_line(table)
        if used + len(line) + 200 > max_chars and selected_for_fields:
            truncated_tables += 1
            continue
        l1_lines.append(line)
        used += len(line) + 1
        selected_for_fields.append(table)
        written_tables.append(
            {
                "name": table.name,
                "tableName": table.table_name,
                "score": round(table.score, 1),
                "annotated": table.annotated,
            }
        )
    parts.append("\n".join(l1_lines))

    # 其他表名：只给名字，避免模型误以为库里只有这几张表
    selected_names = {table.table_name for table in selected_for_fields}
    other_names = [
        table.table_name for table in ranked_tables
        if table.table_name not in selected_names
    ][:20]
    if other_names:
        other_line = "【其他表名】" + "、".join(other_names)
        if used + len(other_line) + 200 <= max_chars:
            parts.append(other_line)
            used += len(other_line) + 1

    # L2 字段摘要
    field_lines = ["【字段摘要】"]
    truncated_fields = 0
    for table in selected_for_fields:
        picked = _select_fields(table, max_fields)
        truncated_fields += max(0, len(table.fields) - len(picked))
        field_text = "、".join(_field_text(item) for item in picked)
        line = f"{table.table_name}：{field_text}"
        if used + len(line) + 200 > max_chars:
            truncated_tables += 1
            continue
        field_lines.append(line)
        used += len(line) + 1
    if len(field_lines) > 1:
        parts.append("\n".join(field_lines))

    text = "\n\n".join(part for part in parts if part).strip()
    if len(text) > max_chars:
        text = text[: max_chars - 20].rstrip() + "\n…（已截断）"

    return SchemaBrief(
        text=text,
        tables=written_tables,
        indicators=index.indicators,
        overview={
            "tableCount": len(index.tables),
            "annotatedTableCount": sum(1 for item in index.tables if item.annotated),
            "indicatorCount": len(index.indicators),
        },
        truncated_tables=truncated_tables,
        truncated_fields=truncated_fields,
        chars=len(text),
        version=index.version,
        analysis_hint=_build_analysis_hint(selected_for_fields),
    )


async def _get_index(database_id: str) -> SchemaIndex | None:
    """读取或构建数据源注解索引。"""
    cached = _CACHE.get(database_id)
    now = time.monotonic()
    if cached and now - cached[0] <= _ttl():
        return cached[1]

    try:
        index = await asyncio.wait_for(
            asyncio.to_thread(_load_index, database_id), timeout=12
        )
    except asyncio.TimeoutError:
        logger.warning("数据源注解索引加载超时（12 秒）")
        return cached[1] if cached else None
    except Exception as exc:
        logger.warning("数据源注解索引加载失败：%s", exc)
        return cached[1] if cached else None

    if index and index.tables:
        _CACHE[database_id] = (now, index)
        return index
    return cached[1] if cached else None


def _load_index(database_id: str) -> SchemaIndex | None:
    """同步加载：优先 /export/for-llm，失败时回退物理表目录。"""
    from agents.tools import _api_get

    path = "export/for-llm?databaseId=" + urllib.parse.quote(str(database_id), safe="")
    payload = _api_get(path, timeout=10)
    if isinstance(payload, dict) and payload.get("success"):
        # admin-service 当前返回 {"success": true, "data": {"schemas": [...], "indicators": [...]}}
        root = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if root.get("schemas"):
            return _index_from_export(database_id, root)
    return _index_from_datasets(database_id)


def _index_from_export(database_id: str, payload: dict[str, Any]) -> SchemaIndex:
    """从 /export/for-llm 的结果构建索引。"""
    schemas = [item for item in payload.get("schemas") or [] if isinstance(item, dict)]
    indicators = [item for item in payload.get("indicators") or [] if isinstance(item, dict)]
    tables: list[TableInfo] = []
    for schema in schemas:
        table = _table_from_schema(schema)
        if table:
            tables.append(table)
    version = _version_from_schemas(schemas, indicators)
    return SchemaIndex(
        database_id=database_id,
        tables=tables,
        indicators=indicators,
        version=version,
        loaded_at=time.monotonic(),
    )


def _index_from_datasets(database_id: str) -> SchemaIndex | None:
    """回退：从物理表目录构建，字段注解可能不完整。"""
    try:
        from agents.tools import fetch_indicators_for_datasets, fetch_skill_datasets_for_database

        datasets = fetch_skill_datasets_for_database(database_id, False, True) or []
        indicators = fetch_indicators_for_datasets(
            [item.get("id") for item in datasets if item.get("id")]
        ) or []
    except Exception as exc:
        logger.warning("回退数据源目录加载失败：%s", exc)
        return None

    tables: list[TableInfo] = []
    for dataset in datasets:
        if not isinstance(dataset, dict):
            continue
        semantic = _parse_json(dataset.get("semanticJson"))
        columns = dataset.get("columns") if isinstance(dataset.get("columns"), list) else []
        fields = [
            _field_from_column(column)
            for column in columns
            if isinstance(column, dict)
        ]
        table = TableInfo(
            dataset_id=str(dataset.get("id") or ""),
            name=str(dataset.get("name") or dataset.get("tableName") or ""),
            table_name=str(dataset.get("tableName") or ""),
            description=str(dataset.get("description") or ""),
            entity_kind=str(semantic.get("entityKind") or "")
            or _infer_entity_kind(
                str(dataset.get("tableName") or ""),
                str(dataset.get("name") or ""),
                str(dataset.get("description") or ""),
            ),
            event_time_column=str(semantic.get("eventTimeColumn") or "")
            or _infer_event_time_column(fields),
            track_group_key=_string_list(semantic.get("trackGroupKey")),
            has_geometry=bool(semantic.get("geometry") or semantic.get("pathSpec"))
            or _has_geo_fields(fields),
            annotated=bool(semantic) or any(item.annotated for item in fields),
            fields=fields,
        )
        if table.table_name:
            tables.append(table)

    version = hashlib.sha1(
        ("|".join(sorted(item.table_name for item in tables)) + f"|{len(indicators)}").encode("utf-8")
    ).hexdigest()[:12]
    return SchemaIndex(
        database_id=database_id,
        tables=tables,
        indicators=indicators,
        version=version,
        loaded_at=time.monotonic(),
    )


def _table_from_schema(schema: dict[str, Any]) -> TableInfo | None:
    """把 /export/for-llm 的单个 schema 转为 TableInfo。"""
    table_name = str(schema.get("tableName") or "").strip()
    if not table_name:
        return None
    semantic = _parse_json(schema.get("semanticJson"))
    fields = [
        _field_from_export(item)
        for item in schema.get("fields") or []
        if isinstance(item, dict)
    ]
    table_name = str(schema.get("tableName") or "").strip()
    name = str(schema.get("datasetName") or table_name)
    description = str(schema.get("description") or "")
    return TableInfo(
        dataset_id=str(schema.get("datasetId") or ""),
        name=name,
        table_name=table_name,
        description=description,
        entity_kind=str(semantic.get("entityKind") or "")
        or _infer_entity_kind(table_name, name, description),
        event_time_column=str(semantic.get("eventTimeColumn") or "")
        or _infer_event_time_column(fields),
        track_group_key=_string_list(semantic.get("trackGroupKey")),
        has_geometry=bool(semantic.get("geometry") or semantic.get("pathSpec"))
        or _has_geo_fields(fields),
        annotated=bool(semantic) or any(item.annotated for item in fields),
        fields=fields,
    )


def _field_from_export(item: dict[str, Any]) -> FieldInfo:
    """把 /export/for-llm 的字段转为 FieldInfo。"""
    semantic = _parse_json(item.get("semanticJson"))
    meaning = merge_field_texts(
        item.get("annotation"),
        item.get("businessMeaning"),
        item.get("comment"),
    )
    name = str(item.get("column") or item.get("columnName") or "").strip()
    category = str(item.get("category") or item.get("dataCategory") or "")
    return FieldInfo(
        name=name,
        data_type=str(item.get("type") or item.get("dataType") or ""),
        meaning=meaning,
        role=str(semantic.get("role") or "") or _infer_field_role(name, category),
        category=category,
        is_primary=bool(item.get("isPrimaryKey")),
        annotated=bool(meaning or semantic),
    )


def _field_from_column(column: dict[str, Any]) -> FieldInfo:
    """把物理表字段转为 FieldInfo。"""
    semantic = _parse_json(column.get("semanticJson"))
    meaning = merge_field_texts(
        column.get("annotation"),
        column.get("businessMeaning"),
        column.get("comment"),
    )
    name = str(column.get("columnName") or column.get("name") or "").strip()
    category = str(column.get("dataCategory") or "")
    return FieldInfo(
        name=name,
        data_type=str(column.get("dataType") or ""),
        meaning=meaning,
        role=str(semantic.get("role") or "") or _infer_field_role(name, category),
        category=category,
        is_primary=bool(column.get("isPrimaryKey")),
        annotated=bool(meaning or semantic),
    )


def _build_analysis_hint(tables: list[TableInfo]) -> str:
    """从已选表中推导一条给数据查询用的分析提示。"""
    if not tables:
        return ""
    def measure_count(table: TableInfo) -> int:
        return sum(1 for item in table.fields if item.role == "measure")

    best = max(tables, key=lambda item: (measure_count(item), item.score))
    measures = [item.name for item in best.fields if item.role == "measure"][:8]
    if not measures:
        return ""
    faction = next(
        (item.name for item in best.fields if item.role == "faction"),
        "",
    )
    dimensions = [item.name for item in best.fields if item.role == "dimension"][:4]
    time_field = best.event_time_column
    parts = [f"优先使用 {best.table_name}（{best.name}）"]
    if faction:
        parts.append(f"按 {faction} 分组")
    parts.append("汇总 " + "、".join(measures))
    if dimensions:
        parts.append("可结合 " + "、".join(dimensions))
    if time_field:
        parts.append(f"时间字段 {time_field}")
    parts.append("不要用事件明细表替代汇总表，除非用户明确要求明细")
    return "；".join(parts)


def _build_overview(index: SchemaIndex, selected: list[TableInfo]) -> str:
    """生成 L0 数据源概览。"""
    entity_kinds: list[str] = []
    for table in index.tables:
        if table.entity_kind and table.entity_kind not in entity_kinds:
            entity_kinds.append(table.entity_kind)
    entity_text = "、".join(
        _ENTITY_KIND_LABELS.get(item, item) for item in entity_kinds[:8]
    ) or "未标注"
    capabilities: list[str] = []
    if any(table.event_time_column for table in index.tables):
        capabilities.append("时间")
    if any(
        field_info.role == "faction"
        for table in index.tables
        for field_info in table.fields
    ):
        capabilities.append("阵营")
    if any(table.has_geometry for table in index.tables):
        capabilities.append("地理/轨迹")
    indicator_names = "、".join(
        str(item.get("name") or "") for item in index.indicators[:7]
    ) or "无"
    return (
        "【数据源概览】"
        f"共 {len(index.tables)} 张表，已注解 {sum(1 for item in index.tables if item.annotated)} 张；"
        f"实体类型：{entity_text}；"
        f"能力：{'、'.join(capabilities) or '基础查询'}；"
        f"指标 {len(index.indicators)} 个（{indicator_names}）。"
    )


def _table_line(table: TableInfo) -> str:
    """生成 L1 单表摘要行。"""
    entity = _ENTITY_KIND_LABELS.get(table.entity_kind, table.entity_kind or "未标注")
    grain = _infer_grain(table)
    time_field = table.event_time_column or "未标注"
    return (
        f"- {table.name}（{table.table_name}）：{table.description[:160] or '无描述'}"
        f" | 粒度={grain}；实体={entity}；时间字段={time_field}；"
        f"已注解={'是' if table.annotated else '否'}"
    )


def _select_tables(
    ranked: list[TableInfo],
    max_tables: int,
    tokens: set[str],
    question_lower: str,
) -> list[TableInfo]:
    """选择 L1 表：显式表名强命中 + Top K + 至少两张兜底。"""
    explicit = [
        table for table in ranked
        if table.table_name.lower() in question_lower
        or (table.name and table.name.lower() in question_lower)
    ]
    selected: list[TableInfo] = []
    seen: set[str] = set()
    for table in explicit:
        if table.table_name not in seen:
            selected.append(table)
            seen.add(table.table_name)
    top_score = ranked[0].score if ranked else 0
    threshold = top_score * 0.45 if top_score > 0 else 0
    for table in ranked:
        if len(selected) >= max_tables:
            break
        if table.table_name in seen:
            continue
        # 低分表只在不足两张时兜底，避免把无关表塞满字段摘要
        if table.score < threshold and len(selected) >= 2:
            continue
        selected.append(table)
        seen.add(table.table_name)
    if len(selected) < 2 and ranked:
        for table in ranked:
            if table.table_name not in seen:
                selected.append(table)
                seen.add(table.table_name)
            if len(selected) >= 2:
                break
    return selected


def _select_fields(table: TableInfo, max_fields: int) -> list[FieldInfo]:
    """选择 L2 字段：关键角色 + 问题命中 + 已注解字段。"""
    if not table.fields:
        return []
    key_names = {table.event_time_column.lower()} if table.event_time_column else set()
    key_names.update(item.name.lower() for item in table.fields if item.is_primary)
    key_roles = {"time", "faction", "measure", "dimension", "status", "geometry", "path"}
    prioritized: list[FieldInfo] = []
    seen: set[str] = set()
    for field_info in table.fields:
        if field_info.name.lower() in key_names or field_info.role in key_roles:
            prioritized.append(field_info)
            seen.add(field_info.name)
    rest = sorted(
        (item for item in table.fields if item.name not in seen),
        key=lambda item: (-item.score, item.name),
    )
    return (prioritized + rest)[:max_fields]


def _field_text(field_info: FieldInfo) -> str:
    """生成单个字段的紧凑文本。"""
    details: list[str] = []
    if field_info.meaning:
        details.append(field_info.meaning[:80])
    if field_info.role:
        details.append(f"角色={field_info.role}")
    if field_info.category:
        details.append(field_info.category)
    if field_info.is_primary:
        details.append("主键")
    if not details:
        return field_info.name
    return f"{field_info.name}（" + "，".join(details) + "）"


def _score_table(table: TableInfo, tokens: set[str], question_lower: str) -> float:
    """表相关性打分。"""
    score = 0.0
    if table.table_name.lower() in question_lower:
        score += 100
    if table.name and table.name.lower() in question_lower:
        score += 80
    text = f"{table.name} {table.table_name} {table.description} {table.entity_kind}"
    score += _token_hit_score(tokens, text, weight=8, cap=40)
    field_text = " ".join(
        f"{item.name} {item.meaning} {item.category}" for item in table.fields
    )
    score += _token_hit_score(tokens, field_text, weight=3, cap=30)
    if table.annotated:
        score += 5
    if table.entity_kind and table.entity_kind.lower() in question_lower:
        score += 10
    return score


def _score_field(
    field_info: FieldInfo,
    table: TableInfo,
    tokens: set[str],
    question_lower: str,
) -> float:
    """字段相关性打分。"""
    score = float(_ROLE_PRIORITY.get(field_info.role, 0))
    name_lower = field_info.name.lower()
    if name_lower and name_lower in question_lower:
        score += 80
    text = f"{field_info.name} {field_info.meaning} {field_info.category}"
    score += _token_hit_score(tokens, text, weight=10, cap=50)
    if field_info.is_primary:
        score += 30
    if field_info.annotated:
        score += 10
    if table.event_time_column and name_lower == table.event_time_column.lower():
        score += 100
    return score


def _token_hit_score(tokens: set[str], text: str, *, weight: int, cap: int) -> int:
    """计算问题词在文本中的命中分。"""
    normalized = str(text or "").lower()
    hits = sum(1 for token in tokens if token and token in normalized)
    return min(hits * weight, cap)


def _tokens(text: str) -> set[str]:
    """中英文混合分词：英文单词 + 中文 2-gram。"""
    lowered = str(text or "").lower()
    english = set(re.findall(r"[a-z0-9_]{2,}", lowered))
    chinese = re.findall(r"[\u4e00-\u9fff]", lowered)
    bigrams = {"".join(pair) for pair in zip(chinese, chinese[1:])}
    return english | bigrams


def _infer_grain(table: TableInfo) -> str:
    """从名称/描述推断表的粒度。"""
    name_text = f"{table.name} {table.table_name}".lower()
    if any(word in name_text for word in ("daily", "日度", "每日", "按日")):
        return "日度"
    if any(word in name_text for word in ("base", "基地", "维度", "dimension")):
        return "维度"
    if any(word in name_text for word in ("case", "案例")):
        return "案例"
    if any(word in name_text for word in ("event", "事件", "记录", "明细")):
        return "事件/明细"
    text = str(table.description or "").lower()
    if any(word in text for word in ("daily", "日度", "每日", "按日")):
        return "日度"
    if any(word in text for word in ("base", "基地", "维度")):
        return "维度"
    if any(word in text for word in ("case", "案例")):
        return "案例"
    if any(word in text for word in ("event", "事件", "记录", "明细")):
        return "事件/明细"
    return "未标注"


def _infer_field_role(name: str, category: str) -> str:
    """在字段缺少 semanticJson 时，从列名和数据分类推断角色。"""
    name_lower = str(name or "").lower()
    category_text = str(category or "")
    text = f"{name_lower} {category_text}".lower()
    # hours/days/duration 是度量，不是时间字段
    if "时间" in category_text or (
        re.search(r"(^|_)(date|time|timestamp)($|_)", name_lower)
        and not re.search(r"hours|days|duration|uptime", name_lower)
    ):
        return "time"
    if "阵营" in text or "faction" in text or name_lower == "side":
        return "faction"
    if "标识" in category_text or name_lower.endswith("_id") or name_lower == "id":
        return "id"
    if "经度" in text or "lng" in name_lower or "lon" in name_lower:
        return "lng"
    if "纬度" in text or "lat" in name_lower:
        return "lat"
    if "半径" in text or "radius" in name_lower:
        return "radius"
    if "序号" in text or name_lower in ("seq", "sequence"):
        return "seq"
    if "度量" in category_text or "measure" in text:
        return "measure"
    if category_text in ("属性", "维度"):
        return "dimension"
    return ""


def _infer_event_time_column(fields: list[FieldInfo]) -> str:
    """从字段角色推断事件时间列，跳过 created_at 等审计字段。"""
    for item in fields:
        name_lower = item.name.lower()
        if any(word in name_lower for word in ("created_at", "create_time", "update_time", "updated_at")):
            continue
        if item.role == "time" and ("date" in name_lower or "time" in name_lower):
            return item.name
    for item in fields:
        name_lower = item.name.lower()
        if any(word in name_lower for word in ("created_at", "create_time", "update_time", "updated_at")):
            continue
        if item.role == "time":
            return item.name
    return ""


def _has_geo_fields(fields: list[FieldInfo]) -> bool:
    """判断字段中是否包含经纬度。"""
    return any(
        item.role in ("lng", "lat")
        or "lng" in item.name.lower()
        or "lat" in item.name.lower()
        for item in fields
    )


def _infer_entity_kind(table_name: str, name: str, description: str) -> str:
    """在缺少 dataset semanticJson 时，从名称推断实体大类。"""
    text = f"{table_name} {name} {description}".lower()
    if "radar" in text or "雷达" in text:
        return "sensor"
    if "daily" in text or "日度" in text or "situation" in text:
        return "event"
    if "base" in text or "基地" in text:
        return "base"
    if "aircraft" in text or "飞机" in text or "机型" in text:
        return "air"
    if "mission" in text or "任务" in text:
        return "task"
    if "case" in text or "案例" in text:
        return "task"
    if "event" in text or "事件" in text:
        return "event"
    if "target" in text or "目标" in text:
        return "other"
    if "track" in text or "航迹" in text:
        return "event"
    return ""


def _version_from_schemas(
    schemas: list[dict[str, Any]],
    indicators: list[dict[str, Any]],
) -> str:
    """从注解状态生成缓存版本。"""
    raw = "|".join(
        f"{item.get('datasetId')}:{item.get('annotationValidatedAt')}:"
        f"{item.get('annotationStructureFingerprint')}:{len(item.get('fields') or [])}"
        for item in schemas
    )
    raw += f"|indicators:{len(indicators)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _parse_json(value: Any) -> dict[str, Any]:
    """解析 JSON 字符串或原样返回字典。"""
    if isinstance(value, dict):
        return value
    text = str(value or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _string_list(value: Any) -> list[str]:
    """把任意值收敛为字符串列表。"""
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    text = str(value or "").strip()
    return [text] if text else []


def _int_env(name: str, *, default: int, low: int, high: int) -> int:
    """读取整数环境变量并收敛到安全区间。"""
    try:
        parsed = int(str(os.getenv(name, "")).strip())
    except (TypeError, ValueError):
        parsed = default
    return max(low, min(high, parsed))


def _max_tables() -> int:
    return _int_env(_ENV_MAX_TABLES, default=8, low=1, high=30)


def _max_fields_per_table() -> int:
    return _int_env(_ENV_MAX_FIELDS, default=25, low=1, high=100)


def _max_chars() -> int:
    return _int_env(_ENV_MAX_CHARS, default=6000, low=1000, high=30000)


def _ttl() -> int:
    return _int_env(_ENV_TTL, default=300, low=30, high=3600)
