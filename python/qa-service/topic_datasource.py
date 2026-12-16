"""专题定制数据访问层（数据库唯一数据源）。

文件定位：qa-service 专题定制模块的数据源上下文与语义索引层。
作用：
    1. 解析并校验用户选择的数据源，识别数据库方言；
    2. 从 admin-service 的 /api/admin/export/for-llm 加载数据集与字段语义注解，
       构建按字段角色可检索的语义索引并缓存；
    3. 提供语义表/字段解析能力，供预置 SQL 构建器、SQL 生成器与刷新链路共用；
    4. 统一封装 SQL 执行入口（execute_sql_on_database）。

说明：
    本模块不包含任何 CSV 读取或本地演示数据回退逻辑。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from agents.sql_dialect import normalize_database_dialect
from agents.tools import _api_get, execute_sql_on_database, fetch_all_databases

logger = logging.getLogger("topic.datasource")

_INDEX_TTL = 300.0
_INDEX_CACHE: dict[str, tuple[float, "SchemaIndex"]] = {}
_INDEX_LOCK = threading.Lock()


class TopicDataError(RuntimeError):
    """专题数据源或语义解析错误（中文提示直接面向用户）。"""


@dataclass
class FieldSchema:
    """一个物理字段及其语义信息。"""

    name: str
    data_type: str = ""
    comment: str = ""
    annotation: str = ""
    business_meaning: str = ""
    category: str = ""
    semantic: dict[str, Any] = field(default_factory=dict)
    role: str = ""

    @property
    def text(self) -> str:
        return " ".join(
            str(v) for v in (self.name, self.comment, self.annotation, self.business_meaning)
            if v
        )


@dataclass
class TableSchema:
    """一个已登记数据集对应的表结构与语义。"""

    dataset_id: str
    dataset_name: str
    table_name: str
    description: str = ""
    semantic: dict[str, Any] = field(default_factory=dict)
    fields: list[FieldSchema] = field(default_factory=list)

    @property
    def text(self) -> str:
        parts = [self.dataset_name, self.table_name, self.description]
        parts.extend(f.text for f in self.fields)
        return " ".join(str(p) for p in parts if p)

    def field(self, name: str) -> FieldSchema | None:
        target = name.lower()
        for item in self.fields:
            if item.name.lower() == target:
                return item
        return None

    def roles(self) -> set[str]:
        return {f.role for f in self.fields if f.role}


@dataclass
class SchemaIndex:
    """一个数据源的完整语义索引。"""

    database_id: str
    tables: list[TableSchema]

    def version(self) -> str:
        import hashlib
        raw = "|".join(sorted(f"{t.table_name}:{len(t.fields)}" for t in self.tables))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


@dataclass
class TopicDataContext:
    """一次数据请求绑定的数据源上下文。"""

    database_id: str
    database_name: str
    database_type: str
    dialect: str

    def execute(self, sql: str, timeout: int = 30) -> list[dict[str, Any]]:
        """执行只读 SQL，失败抛出 TopicDataError。"""
        return self.execute_detail(sql, timeout=timeout)["rows"]

    def execute_detail(self, sql: str, timeout: int = 30) -> dict[str, Any]:
        """执行只读 SQL 并返回行数据、列名与数据源侧截断标记。"""
        if not sql or not sql.strip():
            raise TopicDataError("SQL 为空")
        try:
            result = execute_sql_on_database(self.database_id, sql, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            raise TopicDataError(f"执行查询失败：{str(exc)[:200]}") from exc
        if not result.get("success"):
            message = result.get("message") or result.get("error") or "未知错误"
            raise TopicDataError(f"执行查询失败：{str(message)[:300]}")
        return {
            "rows": result.get("rows") or [],
            "columns": result.get("columns") or [],
            "truncated": bool(result.get("truncated")),
        }

    def execute_meta(self, sql: str, timeout: int = 30) -> dict[str, Any]:
        """执行查询并返回行数据与元信息；测试桩仅重写 execute 时自动降级兼容。"""
        if type(self).execute is not TopicDataContext.execute:
            return {"rows": self.execute(sql, timeout=timeout), "columns": [], "truncated": False}
        return self.execute_detail(sql, timeout=timeout)

    def index(self) -> SchemaIndex:
        return load_index(self.database_id)


# ─────────────────────────── 字段角色识别 ───────────────────────────

def _parse_json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


_ROLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("lng", ("lng", "lon", "longitude", "经度")),
    ("lat", ("lat", "latitude", "纬度")),
    ("time", ("time", "date", "timestamp", "时间", "日期", "时点")),
    ("faction", ("faction", "side", "camp", "阵营", "属方")),
    ("radius", ("radius", "range_km", "range", "半径", "探测距", "威胁半")),
    ("seq", ("seq", "sequence", "序号", "序")),
    ("altitude", ("altitude", "高度")),
    ("speed", ("speed", "速度", "航速")),
    ("heading", ("heading", "航向")),
    ("status", ("status", "状态")),
]


def _infer_role(name: str, meaning: str, semantic: dict[str, Any], data_type: str = "") -> str:
    explicit = str(semantic.get("role") or "").strip()
    if explicit:
        return explicit
    raw = f"{name} {meaning}".lower()
    for role, keywords in _ROLE_KEYWORDS:
        if any(k.lower() in raw for k in keywords):
            return role
    if semantic.get("geometry"):
        return "geometry"
    if str(data_type).lower() in ("number", "decimal", "int", "integer", "bigint", "float", "double"):
        return "measure"
    return ""


def _parse_table(schema: dict[str, Any]) -> TableSchema:
    semantic = _parse_json(schema.get("semanticJson"))
    fields: list[FieldSchema] = []
    for item in schema.get("fields") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("column") or item.get("columnName") or item.get("name") or "").strip()
        if not name:
            continue
        f_semantic = _parse_json(item.get("semanticJson"))
        meaning = " ".join(
            str(v) for v in (item.get("businessMeaning"), item.get("annotation"), item.get("comment"))
            if v
        ).strip()
        category = str(item.get("category") or item.get("dataCategory") or "")
        data_type = str(item.get("type") or item.get("dataType") or "")
        role = _infer_role(name, meaning, f_semantic, data_type)
        fields.append(
            FieldSchema(
                name=name,
                data_type=data_type,
                comment=str(item.get("comment") or ""),
                annotation=str(item.get("annotation") or ""),
                business_meaning=str(item.get("businessMeaning") or ""),
                category=category,
                semantic=f_semantic,
                role=role,
            )
        )
    return TableSchema(
        dataset_id=str(schema.get("datasetId") or ""),
        dataset_name=str(schema.get("datasetName") or ""),
        table_name=str(schema.get("tableName") or "").strip(),
        description=str(schema.get("description") or ""),
        semantic=semantic,
        fields=fields,
    )


def load_index(database_id: str, force: bool = False) -> SchemaIndex:
    """加载并缓存指定数据源的语义索引。"""
    now = time.time()
    with _INDEX_LOCK:
        cached = _INDEX_CACHE.get(database_id)
        if cached and not force and now - cached[0] <= _INDEX_TTL:
            return cached[1]
    try:
        payload = _api_get("export/for-llm?databaseId=" + database_id, timeout=15)
    except Exception as exc:  # noqa: BLE001
        raise TopicDataError(f"读取数据集元数据失败：{str(exc)[:200]}") from exc
    if not isinstance(payload, dict) or not payload.get("success"):
        raise TopicDataError("读取数据集元数据失败，请检查管理后台数据集配置")
    root = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    schemas = root.get("schemas") or []
    tables = [_parse_table(item) for item in schemas if isinstance(item, dict)]
    tables = [t for t in tables if t.table_name]
    index = SchemaIndex(database_id=database_id, tables=tables)
    with _INDEX_LOCK:
        _INDEX_CACHE[database_id] = (now, index)
    return index


def invalidate_index(database_id: str = "") -> None:
    """清理语义索引缓存（测试或注解更新后使用）。"""
    with _INDEX_LOCK:
        if database_id:
            _INDEX_CACHE.pop(database_id, None)
        else:
            _INDEX_CACHE.clear()


def resolve_context(database_id: str, database_name: str = "") -> TopicDataContext:
    """校验数据源并构建数据源上下文；不自动猜测其他数据源。"""
    target = str(database_id or "").strip()
    if not target:
        raise TopicDataError("请先选择数据源")
    try:
        databases = fetch_all_databases() or []
    except Exception as exc:  # noqa: BLE001
        raise TopicDataError(f"读取数据源列表失败：{str(exc)[:200]}") from exc
    found = next((db for db in databases if str(db.get("id") or "") == target), None)
    if not found:
        raise TopicDataError("所选数据源不存在或已被删除")
    status_raw = str(found.get("status") or "").strip()
    if found.get("errorMsg") or status_raw in ("不可用", "error", "disconnected", "failed"):
        raise TopicDataError(f"数据源不可用：{found.get('errorMsg') or status_raw}")
    db_type = str(found.get("type") or "")
    dialect = normalize_database_dialect(db_type, "")
    return TopicDataContext(
        database_id=target,
        database_name=str(database_name or found.get("name") or target),
        database_type=db_type,
        dialect=dialect,
    )


# ─────────────────────────── 语义解析 ───────────────────────────

def resolve_table(
    index: SchemaIndex,
    *,
    roles: tuple[str, ...] = (),
    keywords: tuple[str, ...] = (),
    must_have_field: tuple[str, ...] = (),
    exclude_tables: tuple[str, ...] = (),
) -> TableSchema | None:
    """按必需角色、关键词与字段名匹配最佳数据集。"""
    best: TableSchema | None = None
    best_score = 0.0
    for table in index.tables:
        if table.table_name in exclude_tables:
            continue
        table_roles = table.roles()
        if roles and not all(role in table_roles for role in roles):
            continue
        score = 0.0
        name_low = f"{table.dataset_name} {table.table_name} {table.description}".lower()
        for kw in keywords:
            if not kw:
                continue
            kw_low = kw.lower()
            if kw_low in name_low:
                score += 8.0
            elif kw_low in table.text.lower():
                score += 3.0
        for field_name in must_have_field:
            f = table.field(field_name)
            if f:
                score += 12.0
        # 有角色但仍需关键词时，要求至少命中一个关键词或必需字段
        if keywords and not must_have_field and score <= 0:
            continue
        if must_have_field and not any(table.field(n) for n in must_have_field):
            continue
        if score > best_score:
            best_score = score
            best = table
    return best


def resolve_field(
    table: TableSchema,
    *,
    role: str = "",
    names: tuple[str, ...] = (),
    keywords: tuple[str, ...] = (),
) -> FieldSchema | None:
    """在表内按角色、精确列名、列名模糊与中文含义依次匹配字段。"""
    if role:
        for f in table.fields:
            if f.role == role:
                return f
    if names:
        for f in table.fields:
            if any(f.name.lower() == n.lower() for n in names):
                return f
    if names:
        for f in table.fields:
            low = f.name.lower()
            if any(n.lower() in low for n in names):
                return f
    if keywords:
        for f in table.fields:
            raw = f"{f.name} {f.comment} {f.annotation} {f.business_meaning}".lower()
            if any(k.lower() in raw for k in keywords):
                return f
    return None


def resolve_by_role_or_keyword(
    table: TableSchema,
    role: str,
    names: tuple[str, ...] = (),
    keywords: tuple[str, ...] = (),
) -> FieldSchema | None:
    return resolve_field(table, role=role, names=names, keywords=keywords)


def column_role_map(index: SchemaIndex, columns: list[str]) -> dict[str, str]:
    """按结果列名在语义索引中匹配字段角色（同名列取首个带角色的字段）。

    Args:
        index: 当前数据源的语义索引。
        columns: 查询结果列名列表。

    Returns:
        以结果列名为键、字段角色为值的映射，未匹配到角色的列不出现。
    """
    targets = {str(c).strip().lower(): str(c) for c in (columns or [])}
    roles: dict[str, str] = {}
    for table in getattr(index, "tables", None) or []:
        for f in getattr(table, "fields", None) or []:
            key = f.name.strip().lower()
            if key in targets and key not in roles and f.role:
                roles[targets[key]] = f.role
    return roles


def column_meaning_map(index: SchemaIndex, columns: list[str]) -> dict[str, str]:
    """按结果列名汇总字段注释、注解与业务含义，供地理字段消歧与名称列识别使用。"""
    targets = {str(c).strip().lower(): str(c) for c in (columns or [])}
    meanings: dict[str, str] = {}
    for table in getattr(index, "tables", None) or []:
        for f in getattr(table, "fields", None) or []:
            key = str(getattr(f, "name", "") or "").strip().lower()
            if key not in targets or targets[key] in meanings:
                continue
            text = " ".join(v for v in (f.comment, f.annotation, f.business_meaning) if v)
            if text:
                meanings[targets[key]] = text
    return meanings


def column_type_map(index: SchemaIndex, columns: list[str]) -> dict[str, str]:
    """按结果列名匹配字段数据类型，用于防止文本列被含义关键词误判为坐标。"""
    targets = {str(c).strip().lower(): str(c) for c in (columns or [])}
    types: dict[str, str] = {}
    for table in getattr(index, "tables", None) or []:
        for f in getattr(table, "fields", None) or []:
            key = str(getattr(f, "name", "") or "").strip().lower()
            if key in targets and targets[key] not in types and getattr(f, "data_type", ""):
                types[targets[key]] = str(f.data_type)
    return types


def column_semantics(
    index: SchemaIndex,
    columns: list[str],
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """一次性返回列名对应的角色、含义与数据类型映射。"""
    return (
        column_role_map(index, columns),
        column_meaning_map(index, columns),
        column_type_map(index, columns),
    )


def index_has_role(index: SchemaIndex, role: str) -> bool:
    """判断语义索引中是否存在指定角色的字段（如 faction/time）。"""
    target = str(role or "").strip().lower()
    if not target:
        return False
    for table in getattr(index, "tables", None) or []:
        for f in getattr(table, "fields", None) or []:
            if str(getattr(f, "role", "") or "").strip().lower() == target:
                return True
    return False


def role_fields_map(index: SchemaIndex, role: str) -> dict[str, str]:
    """返回指定角色字段的 {字段名: 表名} 映射，供参数上下文提示使用。"""
    target = str(role or "").strip().lower()
    result: dict[str, str] = {}
    if not target:
        return result
    for table in getattr(index, "tables", None) or []:
        for f in getattr(table, "fields", None) or []:
            if str(getattr(f, "role", "") or "").strip().lower() == target:
                name = str(getattr(f, "name", "") or "").strip()
                if name and name not in result:
                    result[name] = str(getattr(table, "table_name", "") or "")
    return result


# ─────────────────────────── SQL 方言工具 ───────────────────────────

_SAFE_IDENT = re.compile(r"^[A-Za-z_\u4e00-\u9fff][A-Za-z0-9_$\u4e00-\u9fff]*$")


def quote_ident(name: str, dialect: str) -> str:
    """按方言给标识符加引号（标识符做安全校验，防止注入）。"""
    raw = str(name or "").strip()
    if not raw:
        return raw
    if not _SAFE_IDENT.match(raw):
        raw = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff$]", "_", raw)
        if not raw:
            raw = "col"
    if dialect == "mysql":
        return f"`{raw.replace('`', '``')}`"
    if dialect == "sqlserver":
        return f"[{raw.replace(']', ']]')}]"
    return '"' + raw.replace('"', '""') + '"'


def limit_clause(dialect: str, rows: int) -> str:
    """生成按方言限制行数的片段（Oracle/达梦使用 ROWNUM 需配合子查询，触发时改用 fetch 截断）。"""
    if dialect in ("mysql", "postgresql", "sqlite"):
        return f" LIMIT {int(rows)}"
    return ""


def string_literal(value: Any) -> str:
    """SQL 字符串字面量转义。"""
    text = str(value if value is not None else "")
    return "'" + text.replace("'", "''") + "'"


def contains_any(text: str, words: tuple[str, ...]) -> bool:
    low = str(text or "").lower()
    return any(w.lower() in low for w in words if w)
