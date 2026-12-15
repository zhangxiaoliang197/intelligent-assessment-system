"""维度关系图 —— 通用的外键发现 / 维度列识别 / 真实值采样。

设计目标（适配任意领域数据，零业务词汇）：
- 仅依据「数据集元数据（/export/for-llm）+ 数据库真实值」自动推导：
  1. 表间外键关系：列名 ``<x>_id`` + 目标表主键同名 / 表名单复数匹配；
  2. 候选维度文本列：低基数文本列、枚举注解列（类别/状态/阵营/名称等元结构）；
  3. 维度列真实值采样：GROUP BY 取分布，供实体匹配（value linking）。
- 不含任何领域词（不出现飞机/侦察机等），换库无需改代码。
- 领域语义（实体大类、字段角色、值映射、符号）来自数据源的 semantic_json 注解，
  本模块只负责**解析与缓存**，不做任何领域判断；注解变更由 admin 回调失效缓存。

注意：采样 SQL 全部走 admin-service 的只读执行端点（表名/列名来自元数据且经过
安全标识符校验），不允许任何外部输入拼接进 SQL。
"""
import hashlib
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import cache_registry
import semantic_validator
from agent import identifiers, sql_dialect
from agent.field_text import merge_field_texts
from store import admin_client

logger = logging.getLogger("ipage-service")

# 外键候选列后缀（归一化后比较）：_id/_no/_code/_key/_uuid；中文键后缀
_FK_SUFFIXES = ("_id", "_no", "_code", "_key", "_uuid")
_CN_KEY_SUFFIXES = ("编号", "编码", "代码", "标识")
# 通用键名：自身就是主键/代理键，不作为"引用其它表"的候选
_GENERIC_KEY_TOKENS = {"id", "guid", "uid", "uuid", "pk", "key", "code", "no"}

# 数值型物理类型（不参与文本维度采样）
_NUMERIC_TYPE_RE = re.compile(r"(int|decimal|numeric|float|double|real|number|bit|bool)", re.IGNORECASE)
_TEXT_TYPE_RE = re.compile(r"(char|text|clob|string|varchar)", re.IGNORECASE)

# 维度列的元结构信号（这些是描述"列用途"的词，不是业务词）
_STRUCT_MEANING_TOKENS = ("类别", "类型", "分类", "种类", "状态", "等级", "级别",
                          "阵营", "性质", "阶段", "枚举")
# 名称类列名信号（英文通用命名）
_NAME_COL_RE = re.compile(r"(^|_)(name|title|label|callsign|codename|alias)$", re.IGNORECASE)
# 自由文本列名排除信号（摘要/备注/描述等高基数长文本）
_EXCLUDE_COL_RE = re.compile(
    r"(summary|result|note|remark|comment|desc|description|content|text|message|"
    r"detail|reason|advice|log|sql|json|path|url|摘要|备注|描述|结论|说明|意见|原因)",
    re.IGNORECASE,
)
# businessMeaning 中的自由文本排除信号
_EXCLUDE_MEANING_TOKENS = ("摘要", "备注", "描述", "结论", "结果说明", "意见", "原因", "日志")

# 维度值采样上限：基数超过该值视为高基数列，不参与实体匹配
_MAX_DIMENSION_CARDINALITY = 50
# 外键链最大跳数（防止误连）
_MAX_FK_HOPS = 3

# 图缓存：key = (databaseId, 表名指纹, 语义注解指纹)；元数据或注解不变时复用，避免重复采样
_graph_cache: Dict[Tuple[str, Tuple[str, ...], str], "DimensionGraph"] = {}
_graph_lock = threading.Lock()


def parse_semantic(raw: Any) -> Dict[str, Any]:
    """解析 semantic_json 注解文本。

    未配置（None/空串/空白）返回 {}；格式非法返回 {} 并告警——
    此时消费侧按"未配置语义"处理，回退到 businessMeaning 的正则解析，行为与历史一致。
    """
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        logger.warning("语义注解不是合法 JSON，按未配置处理: %s", exc)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("语义注解必须是 JSON 对象，实际为 %s，按未配置处理", type(parsed).__name__)
        return {}
    return parsed


_COORD_LNG_TOKENS = ("longitude", "lng", "lon", "经度", "东经")
_COORD_LAT_TOKENS = ("latitude", "lat", "纬度", "北纬")
_COORD_START_HINTS = ("origin", "start", "from", "src", "source", "begin", "起点", "始发", "出发", "源")
_COORD_END_HINTS = ("dest", "destination", "end", "to", "target", "终点", "到达", "目的")


def coord_role_key(column: str, axis: str) -> Optional[str]:
    """把经纬度列名归一成坐标组前缀键；无法从列名识别返回 None。

    规则：去掉经度/纬度词（``lng/lon/longitude/经度/东经`` 与 ``lat/latitude/纬度/北纬``，
    以及 ``_x``/``_y`` 后缀）后再去掉分隔符，得到小组键。
    如 ``origin_lng`` 与 ``origin_lat`` 都得到 ``origin``；``起点经度``/``起点纬度`` 得到 ``起点``。
    """
    low = str(column or "").strip().lower()
    if not low:
        return None
    tokens = _COORD_LNG_TOKENS if axis == "lng" else _COORD_LAT_TOKENS
    key: Optional[str] = None
    for token in tokens:
        if token in low:
            key = low.replace(token, "", 1)
            break
    if key is None:
        suffix = "_x" if axis == "lng" else "_y"
        if low.endswith(suffix):
            key = low[: -len(suffix)]
    if key is None:
        return None
    return re.sub(r"[\s_\-]+", "", key)


def pair_coordinate_roles(lng_columns: List[str], lat_columns: List[str]) -> Tuple[
        List[Tuple[str, str, str]], List[str], List[str]]:
    """按列名前缀把 role=lng / role=lat 配成坐标组。

    配对顺序（Java 保存期校验与 Python 运行期共用同一口径）：
      1. 前缀键下恰好一个 lng + 一个 lat → 唯一匹配成组；
      2. 唯一匹配后若仅剩一个 lng 和一个 lat → 直接成组（不依赖列顺序）；
      3. 其余剩余项返回给调用方：保存期拒绝、运行期忽略并告警，宁可不认也不猜错。

    Args:
        lng_columns: role=lng 的列名列表
        lat_columns: role=lat 的列名列表

    Returns:
        (pairs, unmatched_lng, unmatched_lat)：
        pairs 为 [(组名, lng列, lat列)]，组名为归一化前缀（裸 lng/lat 时为空串）。
    """
    lng_list = [str(c) for c in (lng_columns or []) if str(c or "").strip()]
    lat_list = [str(c) for c in (lat_columns or []) if str(c or "").strip()]
    lat_by_key: Dict[str, List[str]] = {}
    for column in lat_list:
        key = coord_role_key(column, "lat")
        if key is not None:
            lat_by_key.setdefault(key, []).append(column)
    lng_key_counts: Dict[str, int] = {}
    for column in lng_list:
        key = coord_role_key(column, "lng")
        if key is not None:
            lng_key_counts[key] = lng_key_counts.get(key, 0) + 1

    pairs: List[Tuple[str, str, str]] = []
    used_lat: set = set()
    remaining_lng: List[Tuple[Optional[str], str]] = []
    for column in lng_list:
        key = coord_role_key(column, "lng")
        candidates = [c for c in lat_by_key.get(key, []) if c not in used_lat] if key is not None else []
        if key is not None and lng_key_counts.get(key) == 1 and len(candidates) == 1:
            used_lat.add(candidates[0])
            pairs.append((key, column, candidates[0]))
        else:
            remaining_lng.append((key, column))
    remaining_lat = [c for c in lat_list if c not in used_lat]
    if len(remaining_lng) == 1 and len(remaining_lat) == 1:
        key, lng_col = remaining_lng[0]
        pairs.append((key or "", lng_col, remaining_lat[0]))
        remaining_lng, remaining_lat = [], []
    return pairs, [c for _, c in remaining_lng], remaining_lat


def order_coord_pairs(pairs: List[Tuple[str, str, str]]) -> List[Tuple[str, str, str]]:
    """角色推导坐标组的确定性排序：起点语义在前、终点语义在后，其余按组名排序。"""
    def sort_key(item: Tuple[str, str, str]) -> Tuple[int, int, str]:
        name = str(item[0] or "")
        for idx, hint in enumerate(_COORD_START_HINTS):
            if hint in name:
                return 0, idx, name
        for idx, hint in enumerate(_COORD_END_HINTS):
            if hint in name:
                return 1, idx, name
        return 2, 0, name

    return sorted(pairs, key=sort_key)


def annotated_geo_pair(schema: Dict[str, Any]) -> Tuple[str, str]:
    """数据集注解声明的坐标列对：geometry.lngColumn/latColumn 或字段 role=lng/lat 配对。

    返回主坐标对 (lng列, lat列)；未声明返回 ("", "")。供 Planner（地理能力判定）与
    prompts（数据集目录标注）共用，避免同一口径两处实现漂移。
    """
    semantic = parse_semantic((schema or {}).get("semanticJson"))
    geometry = semantic.get("geometry") if isinstance(semantic, dict) else None
    if isinstance(geometry, dict):
        lng = str(geometry.get("lngColumn") or "").strip()
        lat = str(geometry.get("latColumn") or "").strip()
        if lng and lat:
            return lng, lat
    role_lng_cols: List[str] = []
    role_lat_cols: List[str] = []
    for f in (schema or {}).get("fields") or (schema or {}).get("columns") or []:
        if not isinstance(f, dict):
            continue
        role = str(parse_semantic(f.get("semanticJson")).get("role") or "").strip()
        column = str(f.get("name") or f.get("column") or f.get("fieldName") or "")
        if not column:
            continue
        if role == "lng":
            role_lng_cols.append(column)
        elif role == "lat":
            role_lat_cols.append(column)
    pairs, _, _ = pair_coordinate_roles(role_lng_cols, role_lat_cols)
    if pairs:
        primary = order_coord_pairs(pairs)[0]
        return primary[1], primary[2]
    return "", ""


def column_name_geo_capable(schema: Dict[str, Any]) -> bool:
    """按列名启发式判断是否具备成对经纬度（历史口径，保留为兜底）。"""
    fields = (schema or {}).get("fields") or (schema or {}).get("columns") or []
    lngs, lats = [], []
    for f in fields:
        if not isinstance(f, dict):
            continue
        col = str(f.get("name") or f.get("column") or f.get("fieldName") or "").lower()
        if col.endswith("_lng") or col in ("lng", "lon", "longitude"):
            lngs.append(col)
        if col.endswith("_lat") or col in ("lat", "latitude"):
            lats.append(col)
    return bool(lngs and lats)


def _log_semantic_errors(level: str, table: str, column: str,
                         errors: List[str]) -> None:
    """记录语义注解格式问题（不阻断：admin 侧已拦截，这里兜住历史数据与脚本写入）。"""
    if not errors:
        return
    target = f"{table}.{column}" if column else table
    logger.warning("%s语义注解不合规 %s: %s", level, target, "; ".join(errors))


def _semantic_digest(specs: List["TableSpec"]) -> str:
    """按语义注解内容计算指纹；注解变更即换缓存键，行为立即生效。"""
    digest = hashlib.sha1()
    for spec in sorted(specs, key=lambda s: s.table):
        digest.update(spec.table.encode("utf-8"))
        digest.update(json.dumps(spec.semantic, sort_keys=True,
                                 ensure_ascii=False, default=str).encode("utf-8"))
        for col in sorted(spec.columns):
            digest.update(col.encode("utf-8"))
            digest.update(json.dumps(spec.columns[col].get("semantic") or {},
                                     sort_keys=True, ensure_ascii=False,
                                     default=str).encode("utf-8"))
    return digest.hexdigest()


def clear_caches(database_id: Optional[str] = None,
                 tables: Optional[Any] = None) -> int:
    """清理维度图缓存及其内部的维度值采样缓存，返回清理条目数。

    Args:
        database_id: 数据源标识；空表示不限数据源
        tables: 变更表名列表；空表示该数据源全量清理
    """
    wanted = {str(t) for t in (tables or []) if t}
    removed = 0
    with _graph_lock:
        for key in list(_graph_cache):
            db_id, fingerprint = key[0], key[1]
            if database_id and db_id != database_id:
                continue
            if wanted and not (set(fingerprint) & wanted):
                continue
            graph = _graph_cache.pop(key)
            graph._value_cache.clear()
            removed += 1
    return removed


cache_registry.register_cache("dimension_graph.graph", clear_caches)


@dataclass
class TableSpec:
    """单个数据集（物理表）的结构摘要。"""
    table: str
    dataset_id: str
    # column → {type, meaning, pk, semantic}
    columns: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    pk_columns: List[str] = field(default_factory=list)
    # 数据集级领域语义（semantic_json 解析结果；空 dict 表示未配置）
    semantic: Dict[str, Any] = field(default_factory=dict)
    # 该表所属数据源的 SQL 方言（采样 SQL 的引用符与行数限制由它决定）
    dialect: str = ""
    # 表引用派生信息：bare=裸表名，qualifier=schema/库限定段（用于同名比较与 schema 亲和）
    bare_table: str = ""
    qualifier: Tuple[str, ...] = ()

    def is_textual(self, col: str) -> bool:
        """该列是否像文本列（用于采样前粗筛）。"""
        meta = self.columns.get(col)
        if not meta:
            return False
        ctype = str(meta.get("type") or "")
        if _NUMERIC_TYPE_RE.search(ctype):
            return False
        return bool(not ctype or _TEXT_TYPE_RE.search(ctype))


@dataclass
class DimensionColumn:
    """候选维度文本列。"""
    table: str
    column: str
    meaning: str
    by_name: bool          # 是否由列名结构信号选中（名称列）
    by_meaning: bool       # 是否由 businessMeaning 结构信号选中


# ── 外键候选与目标定位（纯结构规则，不含业务词）──────────────────

def _looks_like_key_column(column: str, semantic: Dict[str, Any]) -> bool:
    """列是否像引用键：注解 role=id 优先，其次命名后缀（_id/_no/_code/_key/_uuid/中文键）。"""
    if str((semantic or {}).get("role") or "").strip() == "id":
        return True
    norm = identifiers.normalize_ident(column)
    return any(norm.endswith(suffix) and len(norm) > len(suffix)
               for suffix in _FK_SUFFIXES + _CN_KEY_SUFFIXES)


def _fk_token(column: str, semantic: Dict[str, Any]) -> str:
    """取引用 token：customer_id→customer，orderNo→order；通用键名返回空串。"""
    norm = identifiers.normalize_ident(column)
    for suffix in _FK_SUFFIXES + _CN_KEY_SUFFIXES:
        if norm.endswith(suffix) and len(norm) > len(suffix):
            token = norm[:-len(suffix)]
            return "" if token in _GENERIC_KEY_TOKENS else token
    return "" if norm in _GENERIC_KEY_TOKENS else norm


def _preferred_key_column(spec: "TableSpec", source_col: str, token: str) -> str:
    """目标表里挑最可能对应的键列：同名 → token_id → id → 主键 → token。"""
    normalized = {identifiers.normalize_ident(c): c for c in spec.columns}
    for candidate in (identifiers.normalize_ident(source_col), token + "_id", "id"):
        found = normalized.get(candidate)
        if found:
            return found
    if spec.pk_columns:
        return spec.pk_columns[0]
    return normalized.get(token, "")


def _pick_affinity(hits: List[Tuple[str, str]],
                   spec: "TableSpec") -> Optional[Tuple[str, str]]:
    """候选选择：唯一直接返回；多个先按同 schema 过滤，仍不唯一视为歧义。"""
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        same_schema = [h for h in hits
                       if identifiers.parse_table_ref(h[0]).qualifier == spec.qualifier]
        if len(same_schema) == 1:
            return same_schema[0]
    return None


def _log_ambiguous(table: str, column: str, hits: List[Tuple[str, str]]) -> None:
    """歧义只写 debug 日志：不污染页面的取数提示，排障时打开日志可见。"""
    logger.debug("外键候选存在歧义，已放弃 table=%s column=%s 候选=%s",
                 table, column, [h[0] for h in hits][:5])


class DimensionGraph:
    """同库全部表的结构关系图。"""

    def __init__(self, database_id: str):
        self.database_id = database_id
        self.tables: Dict[str, TableSpec] = {}
        # table → {fk_column: (ref_table, ref_column)}
        self.edges: Dict[str, Dict[str, Tuple[str, str]]] = {}
        # 维度列缓存：(table, col) → 真实值列表（None=采样失败/非低基数）
        self._value_cache: Dict[Tuple[str, str], Optional[List[str]]] = {}
        self._dim_columns: Optional[List[DimensionColumn]] = None

    # ── 构建 ──────────────────────────────────────────────────────

    @classmethod
    def build(cls, meta: Dict[str, Any]) -> Optional["DimensionGraph"]:
        """从 /export/for-llm 元数据构建关系图（带缓存）。

        元数据异常或无表时返回 None，调用方按"无实体过滤能力"降级。
        """
        if not isinstance(meta, dict) or not meta.get("success"):
            return None
        data = meta.get("data") if isinstance(meta.get("data"), dict) else {}
        schemas = data.get("schemas") if isinstance(data, dict) else None
        if not isinstance(schemas, list) or not schemas:
            return None
        database_id = str(data.get("databaseId") or meta.get("databaseId") or "default")

        # 语义格式规范随元数据下发，注入本地校验器（与 admin 侧同一份 schema）
        semantic_validator.set_schema(data.get("semanticSchema") if isinstance(data, dict) else None)
        profiles = data.get("databaseProfiles") if isinstance(data, dict) else None
        profiles = profiles if isinstance(profiles, dict) else {}

        specs: List[TableSpec] = []
        for schema in schemas:
            if not isinstance(schema, dict):
                continue
            table = str(schema.get("tableName") or "").strip()
            ds_id = str(schema.get("datasetId") or schema.get("id") or "").strip()
            if not table or not ds_id or not identifiers.is_safe_table_ref(table):
                continue
            raw_fields = schema.get("fields") or schema.get("columns") or []
            db_id = str(schema.get("databaseId") or "")
            db_profile = profiles.get(db_id) if isinstance(profiles.get(db_id), dict) else {}
            table_ref = identifiers.parse_table_ref(table)
            spec = TableSpec(
                table=table,
                dataset_id=ds_id,
                dialect=sql_dialect.resolve_name(
                    str(schema.get("databaseType") or db_profile.get("type") or ""),
                    str(db_profile.get("urlTemplate") or ""),
                ),
                bare_table=table_ref.bare,
                qualifier=table_ref.qualifier,
            )
            spec.semantic = parse_semantic(schema.get("semanticJson"))
            if spec.semantic:
                _log_semantic_errors("数据集", table, "",
                                     semantic_validator.validate_dataset(spec.semantic))
            for f in raw_fields:
                if not isinstance(f, dict):
                    continue
                col = str(f.get("column") or f.get("name") or f.get("fieldName") or "").strip()
                if not col or not identifiers.is_safe_column(col):
                    continue
                # 业务含义、人工备注、数据库注释三者合并，保证备注不被含义遮蔽
                meaning = merge_field_texts(f.get("businessMeaning"), f.get("annotation"),
                                            f.get("comment"))
                is_pk = bool(f.get("isPrimaryKey"))
                col_semantic = parse_semantic(f.get("semanticJson"))
                if col_semantic:
                    _log_semantic_errors("字段", table, col,
                                         semantic_validator.validate_field(col_semantic))
                spec.columns[col] = {
                    "type": str(f.get("type") or f.get("dataType") or ""),
                    "meaning": meaning,
                    "pk": is_pk,
                    "semantic": col_semantic,
                }
                if is_pk:
                    spec.pk_columns.append(col)
            specs.append(spec)

        if not specs:
            return None

        fingerprint = tuple(sorted(s.table for s in specs))
        # 语义注解指纹参与缓存键：注解变更即视为另一份图，无需重启服务
        cache_key = (database_id, fingerprint, _semantic_digest(specs))
        with _graph_lock:
            cached = _graph_cache.get(cache_key)
            if cached is not None:
                return cached
            graph = cls(database_id)
            for spec in specs:
                graph.tables[spec.table] = spec
            graph._discover_edges()
            # 同一 (数据源, 表集合) 只保留最新一份，避免注解多轮修改后堆积旧图
            for stale in [k for k in _graph_cache
                          if k != cache_key and k[0] == database_id and k[1] == fingerprint]:
                _graph_cache.pop(stale, None)
            _graph_cache[cache_key] = graph
            return graph

    def _discover_edges(self) -> None:
        """纯结构规则发现外键边（候选流水线，见第 2 批方案 3.3）。

        候选列：注解 role=id，或列名归一化后以 _id/_no/_code/_key/_uuid/编号/编码/代码/标识 结尾。
        目标定位按置信度：同 schema 同名主键 → 全库唯一同名主键 → 表名单复数 →
        token+"_id" 主键 → 全库唯一同名列；多候选一律放弃（宁可少连，不可错连）。
        """
        table_items = list(self.tables.items())
        for table, spec in table_items:
            out: Dict[str, Tuple[str, str]] = {}
            for col, meta in spec.columns.items():
                if col in spec.pk_columns:
                    continue  # 本表主键（自引用 ID）不算外键
                semantic = meta.get("semantic") if isinstance(meta.get("semantic"), dict) else {}
                if not _looks_like_key_column(col, semantic):
                    continue
                token = _fk_token(col, semantic)
                if not token:
                    continue
                ref = self._resolve_fk(table, spec, col, token, table_items)
                if ref:
                    out[col] = ref
            if out:
                self.edges[table] = out

    def _resolve_fk(self, table: str, spec: TableSpec, col: str, token: str,
                    table_items: List[Tuple[str, TableSpec]]) -> Optional[Tuple[str, str]]:
        """按置信度解析单列的目标表/列；返回 None 表示无候选或歧义放弃。"""
        norm_col = identifiers.normalize_ident(col)

        def others():
            """排除自身与「同裸表名的另一 schema 副本」，避免自己连自己。"""
            for t, s in table_items:
                if t == table:
                    continue
                if s.bare_table and s.bare_table.lower() == spec.bare_table.lower():
                    continue
                yield t, s

        # S1：同 schema 内存在唯一一张表以同名列为主键
        hits = [(t, col) for t, s in others()
                if s.qualifier == spec.qualifier and col in s.pk_columns]
        picked = _pick_affinity(hits, spec)
        if picked:
            return picked
        if len(hits) > 1:
            _log_ambiguous(table, col, hits)
            return None

        # S2：全库同名主键（schema 亲和优先，仍多则放弃）
        hits = [(t, col) for t, s in others() if col in s.pk_columns]
        picked = _pick_affinity(hits, spec)
        if picked:
            return picked
        if len(hits) > 1:
            _log_ambiguous(table, col, hits)
            return None

        # S3：token 与目标裸表名（去前缀后）的单复数形式匹配
        forms = identifiers.singular_plural_forms(token)
        hits = []
        for t, s in others():
            stem = identifiers.normalize_ident(identifiers.strip_table_prefix(s.bare_table))
            if stem not in forms:
                continue
            ref_col = _preferred_key_column(s, col, token)
            if ref_col:
                hits.append((t, ref_col))
        picked = _pick_affinity(hits, spec)
        if picked:
            return picked
        if len(hits) > 1:
            _log_ambiguous(table, col, hits)
            return None

        # S4：目标表主键等于 token+"_id"（覆盖 xxx → xxx_id 的主键命名）
        target_pk = token + "_id"
        hits = [(t, pk) for t, s in others() for pk in s.pk_columns
                if identifiers.normalize_ident(pk) == target_pk]
        picked = _pick_affinity(hits, spec)
        if picked:
            return picked
        if len(hits) > 1:
            _log_ambiguous(table, col, hits)
            return None

        # S5：全库只有一张其它表存在同名（归一化）列 —— 唯一的弱信号兜底
        same_name = [(t, c) for t, s in others() for c in s.columns
                     if identifiers.normalize_ident(c) == norm_col]
        tables = {t for t, _ in same_name}
        if len(tables) == 1:
            return same_name[0]
        if len(tables) > 1:
            _log_ambiguous(table, col, same_name)
        return None

    # ── 维度列与采样 ──────────────────────────────────────────────

    def dimension_columns(self) -> List[DimensionColumn]:
        """发现全部候选维度文本列（结构粗筛，真实基数在采样时最终确认）。"""
        if self._dim_columns is not None:
            return self._dim_columns
        result: List[DimensionColumn] = []
        for table, spec in self.tables.items():
            fk_cols = set(self.edges.get(table, {}).keys())
            for col, meta in spec.columns.items():
                if col in spec.pk_columns or col in fk_cols:
                    continue
                meaning = str(meta.get("meaning") or "")
                low = col.lower()
                if _EXCLUDE_COL_RE.search(low):
                    continue
                if any(tok in meaning for tok in _EXCLUDE_MEANING_TOKENS):
                    continue
                by_name = bool(_NAME_COL_RE.search(low))
                enum_like = _enum_like_meaning(meaning)
                by_meaning = enum_like or any(tok in meaning for tok in _STRUCT_MEANING_TOKENS)
                # 显式声明值域（字段级 values/synonyms 注解）即为维度列，不依赖列名与业务含义文本：
                # 这是"字段命名完全不一致"时仍能做实体过滤的关键；无注解时该条件恒为假。
                col_semantic = meta.get("semantic") if isinstance(meta.get("semantic"), dict) else {}
                if not (by_name or by_meaning) and not (
                        col_semantic.get("values") or col_semantic.get("synonyms")
                        or str(col_semantic.get("role") or "") == "faction"):
                    continue
                if not spec.is_textual(col):
                    continue
                result.append(DimensionColumn(table, col, meaning, by_name, by_meaning))
        self._dim_columns = result
        return result

    def sample_values(self, table: str, col: str) -> Optional[List[str]]:
        """采样维度列真实值（GROUP BY 分布，按频次倒序）；失败或高基数返回 None。

        无枚举/结构信号的纯名称列放宽到真实基数校验；含枚举注解的列即便采样
        失败也可由 entity_filter 直接使用注解枚举，因此这里返回 None 不阻断。
        """
        cache_key = (table, col)
        if cache_key in self._value_cache:
            return self._value_cache[cache_key]
        spec = self.tables.get(table)
        values: Optional[List[str]] = None
        if spec is not None and identifiers.is_safe_table_ref(table) \
                and identifiers.is_safe_column(col):
            dialect = sql_dialect.get(spec.dialect)
            # 别名同样要引用：Oracle 会把未引用别名大写，导致结果集键名对不上
            value_alias, count_alias = dialect.quote("dim_value"), dialect.quote("cnt")
            sql = (f"SELECT {dialect.quote(col)} AS {value_alias}, COUNT(*) AS {count_alias} "
                   f"FROM {dialect.quote(table)} "
                   f"GROUP BY {dialect.quote(col)} ORDER BY {count_alias} DESC")
            # 只取上限+1 行即可判定高基数列，避免大表全量 GROUP BY 拖慢/打爆内存
            sql, _limited = dialect.wrap_limit(sql, _MAX_DIMENSION_CARDINALITY + 1)
            try:
                payload = admin_client.execute_dataset_sql(spec.dataset_id, sql)
                if isinstance(payload, dict) and payload.get("success"):
                    rows = payload.get("rows") or []
                    vals = [str(r.get("dim_value")) for r in rows
                            if isinstance(r, dict) and r.get("dim_value") not in (None, "")]
                    if len(vals) <= _MAX_DIMENSION_CARDINALITY:
                        values = vals
            except Exception as exc:  # 采样仅为增强能力，失败不阻断
                logger.warning("维度列采样失败 %s.%s: %s", table, col, exc)
        self._value_cache[cache_key] = values
        return values

    # ── 外键路径 ─────────────────────────────────────────────────

    def shortest_fk_path(self, from_table: str, to_table: str,
                         max_hops: int = _MAX_FK_HOPS) -> Optional[List[Tuple[str, str, str, str]]]:
        """BFS 找 from_table → to_table 的最短外键路径。

        Returns:
            边列表 [(from_t, fk_col, to_t, ref_col), ...]；from==to 时返回 []；
            不可达返回 None。
        """
        if from_table == to_table:
            return []
        if from_table not in self.tables or to_table not in self.tables:
            return None
        queue: List[Tuple[str, List[Tuple[str, str, str, str]]]] = [(from_table, [])]
        visited = {from_table}
        while queue:
            current, path = queue.pop(0)
            for fk_col, (ref_table, ref_col) in self.edges.get(current, {}).items():
                if ref_table in visited:
                    continue
                edge = (current, fk_col, ref_table, ref_col)
                new_path = path + [edge]
                if ref_table == to_table:
                    return new_path
                if len(new_path) < max_hops:
                    visited.add(ref_table)
                    queue.append((ref_table, new_path))
        return None

    def local_column(self, table: str, column: str) -> bool:
        """列是否属于该表。"""
        spec = self.tables.get(table)
        return bool(spec and column in spec.columns)


# ── businessMeaning 枚举/同义词解析（通用，不含业务词）──────────────

_ENUM_SPLIT_RE = re.compile(r"[\/、|，,；;]")
# 枚举声明的"标签:取值"分隔符（冒号前是字段标签，不是取值）
_ENUM_LABEL_RE = re.compile(r"[：:]")
# 标签与枚举列表的分组分隔符（如「配送状态；配送中/已签收」，标签在前）
_ENUM_GROUP_RE = re.compile(r"[；;|]")
# A=B / A:B / A即B / A 指 B 形式的同义词映射
_ALIAS_PAIR_RES = (
    re.compile(r"([一-龥A-Za-z0-9]{2,8})\s*[=＝:：]\s*([一-龥A-Za-z0-9]{1,8})"),
    re.compile(r"([一-龥A-Za-z0-9]{2,8})\s*即\s*([一-龥A-Za-z0-9]{1,8})"),
)


def _enum_like_meaning(meaning: str) -> bool:
    """businessMeaning 是否像枚举声明（分隔符切出 ≥2 个短词）。"""
    if not meaning:
        return False
    # 只在括号/冒号后的取值区切分，避免把整句注解切碎
    zone = meaning
    bracket = re.search(r"[（(]([^（）()]{2,60})[）)]", meaning)
    if bracket:
        zone = bracket.group(1)
    tokens = [t.strip() for t in _ENUM_SPLIT_RE.split(zone) if t.strip()]
    good = [t for t in tokens if 1 <= len(t) <= 10 and not t.isdigit()]
    return len(good) >= 2


def parse_enum_tokens(meaning: str) -> List[str]:
    """从注解的枚举声明区切分出候选取值（如「类别：侦察机/轰炸机」→ 两个值）。

    只认**显式枚举结构**：括号区，或存在分隔符/冒号的分段；
    纯字段标签（如「配送状态」）不是枚举，返回空 —— 否则会被实体过滤当成
    一个真实取值，导致 ``WHERE status='配送状态'`` 查空。
    """
    if not meaning:
        return []
    text = str(meaning).strip()
    bracket = re.search(r"[（(]([^（）()]{2,60})[）)]", text)
    if bracket:
        zone = bracket.group(1)
    else:
        colon = _ENUM_LABEL_RE.search(text)
        group = _ENUM_GROUP_RE.search(text)
        if colon:
            # 冒号前是字段标签（如「配送状态：」），只取冒号后的枚举区
            zone = text[colon.end():]
        elif group:
            # 标签与枚举用「；/|」分组（如「配送状态；配送中/已签收」），取分组后的枚举区
            zone = text[group.end():]
        elif _ENUM_SPLIT_RE.search(text):
            zone = text
        else:
            # 纯字段标签（如「配送状态」）不是枚举
            return []
    tokens = [t.strip() for t in _ENUM_SPLIT_RE.split(zone) if t.strip()]
    return [t for t in tokens if 1 <= len(t) <= 10 and not t.isdigit()]


def parse_alias_map(meaning: str) -> Dict[str, str]:
    """解析注解中的同义词映射（如「我方=蓝方」→ {"我方": "蓝方"}）。

    仅当等号右侧恰好是注解枚举中的真实值时才由调用方采纳，避免把
    「key=value 配置」之类的说明误当同义词。
    """
    aliases: Dict[str, str] = {}
    if not meaning:
        return aliases
    for pattern in _ALIAS_PAIR_RES:
        for left, right in pattern.findall(meaning):
            left, right = left.strip(), right.strip()
            if len(left) >= 2 and right and left not in aliases:
                aliases[left] = right
    return aliases
