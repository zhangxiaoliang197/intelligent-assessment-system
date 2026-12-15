"""Researcher —— 取数智能体（Text-to-SQL + 脱敏 + 采样 + 地理特征整形）。

每个 subQuestion 一个取数单元，可并行执行：
1. 物理表结构 → LLM 生成只读 SELECT（aggregate 聚合 / detail 明细保真）
2. admin-service 执行；失败回退整表查询
3. 敏感列脱敏、长文本截断、行数上限
4. 经纬度字段识别，预整形为 SitMap 直接可用的 geoFeatures（tracks/points/circles），
   地图点按上限均匀抽稀
5. 确定性统计摘要，供 PageWriter 理解数据形态
"""
import datetime as dt
import json
import logging
import math
import re
from typing import Any, Dict, List, Optional, Tuple

import config
import cache_registry
from llm_client import call_llm_json
from agent import prompts
from agent import field_resolver
from agent import path_sniff
from agent import profiler
from agent import sql_dialect
from agent.dimension_graph import DimensionGraph
from agent.field_resolver import FieldResolver, build_resolver
from store import admin_client

logger = logging.getLogger("ipage-service")

# 长文本列截断长度（防止超长 JSON/备注撑爆数据包）
_MAX_TEXT_LEN = 200
# 单条航迹抽稀后的点数上限
_MAX_POINTS_PER_TRACK = 240

# 列名启发式（③ 层）统一由 field_resolver 承载；此处保留旧名以兼容既有调用点与测试，
# 行为与改造前逐字一致（注解缺失时它就是唯一判据）。
_find_coord_pairs = field_resolver.find_coord_pairs
_find_field = field_resolver.find_field
_find_time_field = field_resolver.find_time_field
_radius_kind = field_resolver.radius_kind

# ──────────────────────────────────────────────────────────────────
# 筛选维度：随数据包下发的"可筛选列"（解 P18，前端不再猜列名）
# ──────────────────────────────────────────────────────────────────

def _filter_columns(resolver: Optional[FieldResolver]) -> Dict[str, List[str]]:
    """识别本次结果集中可作为筛选条的列：归属/类别/状态。

    取值顺序与其它语义判定一致：字段注解角色 → 能力画像 → 列名启发式；
    只保留本次结果集中真实存在的列，避免前端出现"筛选后一片空白"。
    """
    if resolver is None:
        return {}
    columns = list(resolver.columns or [])
    if not columns:
        return {}
    out: Dict[str, List[str]] = {}

    faction = resolver.faction_column()
    if faction and faction in columns:
        out["faction"] = [faction]

    category = resolver.column_by_role("dimension")
    if not category:
        profiled = resolver.profile_category_columns()
        category = profiled[0] if profiled else None
    if not category:
        category = field_resolver.find_field(
            columns, ("category", "type", "kind", "分类", "类别", "类型"))
    if category and category in columns and category not in out.get("faction", []):
        out["category"] = [category]

    status = resolver.status_column(
        fallback=field_resolver.find_field(columns, ("status", "状态", "health")))
    if status and status in columns and status != category \
            and status not in out.get("faction", []):
        out["status"] = [status]
    return out


def _filter_value_labels(resolver: Optional[FieldResolver],
                         filter_columns: Dict[str, List[str]],
                         rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
    """原始值 → 规范值映射（只保留确有变化的项，供前端展示规范值）。"""
    labels: Dict[str, Dict[str, str]] = {}
    if resolver is None or not filter_columns or not rows:
        return labels
    for cols in filter_columns.values():
        for column in cols:
            mapping: Dict[str, str] = {}
            seen: set = set()
            for row in rows:
                raw = row.get(column)
                if raw is None:
                    continue
                key = str(raw).strip()
                if not key or key in seen:
                    continue
                seen.add(key)
                canonical = resolver.canonical_value(column, raw)
                if canonical and canonical != key:
                    mapping[key] = canonical
                if len(seen) >= 20:
                    break
            if mapping:
                labels[column] = mapping
    return labels


# ──────────────────────────────────────────────────────────────────
# 基础工具
# ──────────────────────────────────────────────────────────────────

def _is_sensitive(column: str, dataset_sensitive: set) -> bool:
    """判断列是否敏感：数据集标注优先，再匹配全局敏感词。"""
    normalized = str(column or "").strip().lower().replace("-", "_")
    if normalized in dataset_sensitive:
        return True
    return any(token in normalized for token in config.IPAGE_SENSITIVE_COLUMNS)


def _safe_scalar(value: Any, keep_full: bool = False) -> Any:
    """清洗单元格值：标量保留，长文本截断，复合结构转 JSON 字符串后截断。

    keep_full=True 时不做截断（轨迹几何列必须保留完整 WKT/JSON，否则无法解析）。
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat(sep=" ")
    text = str(value)
    if keep_full:
        return text
    return text[:_MAX_TEXT_LEN] + ("…" if len(text) > _MAX_TEXT_LEN else "")


def _sanitize_rows(rows: List[Dict[str, Any]], columns: List[str],
                   dataset_sensitive: set,
                   keep_full_columns: set = None) -> List[Dict[str, Any]]:
    """剔除敏感列并清洗单元格；轨迹几何列不截断。"""
    keep = [c for c in columns if not _is_sensitive(c, dataset_sensitive)]
    full = {str(c) for c in (keep_full_columns or set())}
    cleaned = []
    for row in rows:
        cleaned.append({c: _safe_scalar(row.get(c), c in full) for c in keep})
    return cleaned


def _extract_rows_columns(payload: Dict[str, Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
    """从 admin 不同端点响应中抽取 columns/rows。"""
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return [], []
    dict_rows = [r for r in rows if isinstance(r, dict)]
    columns = payload.get("columns")
    if isinstance(columns, list) and columns:
        cols = [str(c) for c in columns]
    else:
        cols = list(dict.fromkeys(k for r in dict_rows for k in r.keys()))
    return cols, dict_rows


def _apply_entity_scope(rows: List[Dict[str, Any]], columns: List[str],
                        scope: Dict[str, set]) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """对原始数据行应用实体白名单确定性过滤（在脱敏/截断之前执行）。

    scope: {列名: 允许值集合}，多列之间为 AND 语义；scope 中不存在于本行结果集
    的列自动忽略（避免不同端点列名差异导致误清空）。

    Returns:
        (过滤后行, 实际生效的 {列: 允许值数量})。
    """
    if not scope:
        return rows, {}
    active = {col: ids for col, ids in scope.items()
              if col in columns and ids}
    if not active:
        return rows, {}
    kept = [
        r for r in rows
        if all(("" if r.get(col) is None else str(r.get(col))) in ids
               for col, ids in active.items())
    ]
    return kept, {col: len(ids) for col, ids in active.items()}


# ──────────────────────────────────────────────────────────────────
# 地理字段识别与特征整形
# ──────────────────────────────────────────────────────────────────

def _to_float(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _thin_indices(total: int, limit: int) -> List[int]:
    """均匀抽稀索引：保留首末点，中间等间隔取样。"""
    if total <= limit:
        return list(range(total))
    if limit <= 2:
        return [0, total - 1][:limit]
    step = (total - 1) / (limit - 1)
    indices = sorted({int(round(i * step)) for i in range(limit)})
    return indices


def _ordered_key(value: Any) -> Tuple[int, float, str]:
    """航迹点排序键：空值排最后；数值型（如 seq=0,1,2,...,10）按数值排，
    避免字符串排序把 10 排到 2 前面导致航迹点序错乱、连线成方框；
    非数值（如 ISO 时间字符串）回退字典序（ISO 格式字典序即时间序）。"""
    if value is None:
        return (1, 0.0, "")
    num = _to_float(value)
    if num is not None:
        return (0, num, "")
    return (0, 0.0, str(value))


def _pick_coord_pair(pairs: List[Tuple[str, str, str]], prefer_prefixes: Tuple[str, ...] = ()) -> Optional[Tuple[str, str]]:
    """按偏好前缀挑选坐标对（航迹优先 track 前缀）。"""
    if not pairs:
        return None
    for prefer in prefer_prefixes:
        for prefix, lng, lat in pairs:
            if prefix == prefer:
                return lng, lat
    for prefix, lng, lat in pairs:
        if "track" in prefix:
            return lng, lat
    return pairs[0][1], pairs[0][2]


def _meta_database_key(meta: Dict[str, Any]) -> str:
    """从元数据中取数据源标识（缓存键）。"""
    if not isinstance(meta, dict):
        return "default"
    data = meta.get("data") if isinstance(meta.get("data"), dict) else {}
    return str(data.get("databaseId") or meta.get("databaseId") or "default")


def _find_dataset_id(meta: Dict[str, Any], table_name: str) -> str:
    """按物理表名在元数据中查数据集 id。"""
    for schema in (meta.get("data", {}) or {}).get("schemas", []) if isinstance(meta, dict) else []:
        if isinstance(schema, dict) and str(schema.get("tableName") or "") == table_name:
            return str(schema.get("datasetId") or schema.get("id") or "")
    return ""


# 通用维度 enrich 缓存：key=(数据源标识, 事实表名)
_entity_enrich_cache: Dict[Tuple[str, str], Dict[str, Dict[str, Any]]] = {}


def clear_entity_enrich(database_id: Optional[str] = None,
                        tables: Optional[List[str]] = None) -> int:
    """清理通用维度 enrich 索引（键为 (数据源标识, 事实表名)，可按表精确清理）。"""
    wanted = {str(t) for t in (tables or []) if t}
    removed = 0
    for key in list(_entity_enrich_cache):
        db_key, fact_table = key
        if database_id and db_key != database_id:
            continue
        if wanted and fact_table not in wanted:
            continue
        _entity_enrich_cache.pop(key, None)
        removed += 1
    return removed


cache_registry.register_cache("researcher.entity_enrich", clear_entity_enrich)

# 语义字段识别用的元结构词（描述列用途，不是业务词）
_ENRICH_CATEGORY_TOKENS = ("类别", "类型", "分类", "种类")
_ENRICH_FACTION_TOKENS = ("阵营",)
# 实体型外键关键词：档案 enrich 只沿实体外键发现，排除 mission/type 等非实体维表
_ENTITY_FK_TOKENS = ("aircraft_id", "entity_id", "object_id", "unit_id", "equipment_id",
                     "platform_id", "sensor_id", "target_id", "threat_id", "damage_id",
                     "recon_id", "vehicle_id", "ship_id", "person_id", "device_id",
                     "asset_id", "编号")


def _is_number_text(text: str) -> bool:
    """文本是否为纯数字/小数（数值列不得误作类别）。"""
    try:
        float(str(text).strip())
        return True
    except (TypeError, ValueError):
        return False


def _semantic_index_entry(graph: DimensionGraph, own_table: str,
                          flat_row: Dict[str, Any]) -> Dict[str, Any]:
    """从合并后的关联行中按字段语义抽取标准索引项。

    输出统一的档案索引项：
    {faction, category, typeId, strikeRadiusKm, reconRadiusKm, callsign}。
    二跳表字段在 flat_row 中以 "表名.列名" 存储，一跳表字段为裸列名。
    半径按字段语义分流：打击半径（strike_radius）与侦察半径（recon_radius/detect_radius）；
    注解优先：字段角色 ``role=radius`` 或业务含义含"半径"的列同样参与分流，
    类型由列名与业务含义共同判定（"打击半径"/"侦察半径"等中文列名可命中）。
    无法判定语义的裸 radius 列不参与动态能力圈，避免给通用数据源凭空造出"打击范围"。
    """
    entry: Dict[str, Any] = {
        "faction": "", "category": "", "typeId": "",
        "strikeRadiusKm": None, "reconRadiusKm": None, "callsign": "",
    }
    for key, val in flat_row.items():
        if val is None:
            continue
        src_table, col = (key.split(".", 1) + [""])[:2] if "." in key else (own_table, key)
        spec = graph.tables.get(src_table)
        meaning = ""
        role = ""
        col_semantic: Dict[str, Any] = {}
        if spec and col in spec.columns:
            meaning = str(spec.columns[col].get("meaning") or "")
            col_semantic = spec.columns[col].get("semantic") or {}
            role = str(col_semantic.get("role") or "").strip()
        low = str(col).lower()
        text = str(val).strip()
        if not text:
            continue
        if not entry["category"] and len(text) <= 10 and not _is_number_text(text) and (
            any(tok in meaning for tok in _ENRICH_CATEGORY_TOKENS)
            or low in ("category", "type_name", "class", "kind")
        ):
            entry["category"] = text
        if not entry["faction"] and (
            role == "faction"
            or any(tok in meaning for tok in _ENRICH_FACTION_TOKENS)
            or low in ("faction", "camp", "side")
        ):
            entry["faction"] = text
        if not entry["typeId"] and low == "type_id":
            entry["typeId"] = text
        # 半径语义：注解 radiusKind 优先；其次列名/业务含义（中文"打击半径"可命中）
        radius_like = ("radius" in low or role == "radius" or "半径" in meaning)
        if radius_like:
            annotated_kind = str(col_semantic.get("radiusKind") or "").strip().lower()
            if annotated_kind in ("strike", "recon"):
                is_strike = annotated_kind == "strike"
                is_recon = annotated_kind == "recon"
            else:
                is_strike = ("strike" in low or "打击" in meaning or "攻击" in meaning)
                is_recon = ("recon" in low or "detect" in low or "scout" in low or "search" in low
                            or "侦察" in meaning or "探测" in meaning or "搜索" in meaning)
            if is_strike and entry["strikeRadiusKm"] is None:
                entry["strikeRadiusKm"] = _to_float(val)
            elif is_recon and entry["reconRadiusKm"] is None:
                entry["reconRadiusKm"] = _to_float(val)
            # 两类线索都没有（裸 radius_km）→ 不参与，保持历史行为
        if not entry["callsign"] and "callsign" in low:
            entry["callsign"] = text
    # callsign 回退：一跳表的通用名称列
    if not entry["callsign"]:
        for name_col in ("callsign", "name", "title", "label"):
            val = flat_row.get(name_col)
            if val:
                entry["callsign"] = str(val)
                break
    return entry


def load_entity_enrich_index(meta: Dict[str, Any], fact_table: str) -> Dict[str, Dict[str, Any]]:
    """通用维度档案 enrich（不硬编码任何业务表名）。

    沿事实表的外键边自动预加载 1-2 跳关联档案表（如 航迹→实体档案→类型档案），
    合并后按字段语义（businessMeaning/列名）抽取阵营/类别/定值半径/名称，
    产出航迹整形所需的档案索引（faction/category/radii/callsign）。

    只沿"实体型外键"发现档案（aircraft_id/device_id 等，或该列 role=id），
    排除 mission_id/type_id 等非实体维表，避免索引混入任务噪声。
    无外键关系、无元数据或加载失败时返回 {}（不再有硬编码表名兜底）。
    """
    cache_key = (_meta_database_key(meta), str(fact_table or ""))
    if cache_key in _entity_enrich_cache:
        return _entity_enrich_cache[cache_key]

    index: Dict[str, Dict[str, Any]] = {}
    try:
        graph = DimensionGraph.build(meta)
        if graph is not None and fact_table in graph.tables:
            edges = graph.edges.get(fact_table) or {}
            # 仅沿"实体型"外键发现档案（role=id 或实体列名），排除任务/类型等噪声维表
            fact_spec = graph.tables.get(fact_table)
            entity_edges = {}
            for fk_col, ref in edges.items():
                role = ""
                if fact_spec and fk_col in (fact_spec.columns or {}):
                    role = str(((fact_spec.columns[fk_col].get("semantic") or {})
                                .get("role") or "")).strip()
                low_fk = str(fk_col).lower()
                if role == "id" or any(tok in low_fk for tok in _ENTITY_FK_TOKENS):
                    entity_edges[fk_col] = ref
            # 若没有任何可识别实体外键，退回全部外键，保持通用发现能力
            for fk_col, (ref_t, ref_c) in (entity_edges or edges).items():
                spec1 = graph.tables.get(ref_t)
                if spec1 is None:
                    continue
                p1 = admin_client.query_dataset_full(spec1.dataset_id, 500)
                if not p1.get("success"):
                    continue
                _, rows1 = _extract_rows_columns(p1)
                # 二跳档案：把关联行字段以 "表名.列名" 平铺进一跳行
                for fk2, (ref2, ref_c2) in (graph.edges.get(ref_t) or {}).items():
                    spec2 = graph.tables.get(ref2)
                    if spec2 is None:
                        continue
                    p2 = admin_client.query_dataset_full(spec2.dataset_id, 500)
                    if not p2.get("success"):
                        continue
                    _, rows2 = _extract_rows_columns(p2)
                    idx2 = {str(r.get(ref_c2)): r for r in rows2
                            if isinstance(r, dict) and r.get(ref_c2) is not None}
                    for r in rows1:
                        parent = idx2.get(str(r.get(fk2)))
                        if parent:
                            for k2, v2 in parent.items():
                                r[f"{ref2}.{k2}"] = v2
                for r in rows1:
                    key_val = str(r.get(ref_c) or "")
                    if key_val:
                        index[key_val] = _semantic_index_entry(graph, ref_t, r)
    except Exception as exc:  # 通用 enrich 为增强能力，失败回退专用索引
        logger.warning("通用维度 enrich 失败 fact=%s: %s", fact_table, exc)
        index = {}

    _entity_enrich_cache[cache_key] = index
    return index


# ── 轨迹几何解析：一行 = 一条轨迹（JSON 数组 / WKT / GeoJSON / 起终点）──
# 键名一律小写比较：换库后 Longitude/LON/Gd_lng 等写法都要能识别
_PATH_LNG_KEYS = ("lng", "lon", "longitude", "long", "x", "经度", "东经")
_PATH_LAT_KEYS = ("lat", "latitude", "y", "纬度", "北纬")
_JSON_WRAPPER_KEYS = ("coordinates", "points", "waypoints", "route", "track", "path",
                      "data", "list", "items")


def _first_present(item: Dict[str, Any], keys) -> Any:
    """按键名大小写不敏感取值（显式 pointKeys 优先，其次常见别名）。"""
    low = {str(key).lower(): value for key, value in item.items()}
    for key in keys:
        if not key:
            continue
        value = low.get(str(key).lower())
        if value not in (None, ""):
            return value
    return None


def _json_path_points(raw: Any, point_keys: Dict[str, Any]) -> List[Dict[str, Any]]:
    """解析「一行含 JSON 点数组」的轨迹：支持点对象/坐标数组/包装对象。"""
    obj = raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
        except (TypeError, ValueError):
            return []
    if isinstance(obj, dict):
        low = {str(key).lower(): value for key, value in obj.items()}
        if isinstance(low.get("coordinates"), list):
            return _geojson_coords(low.get("coordinates"))
        # 包装键大小写不敏感（Waypoints/Route/Track 等写法都能识别）
        for key in _JSON_WRAPPER_KEYS:
            if isinstance(low.get(key), list):
                obj = low.get(key)
                break
    if not isinstance(obj, list):
        return []
    keys = point_keys if isinstance(point_keys, dict) else {}
    lng_keys = ([keys.get("lng")] if keys.get("lng") else []) + list(_PATH_LNG_KEYS)
    lat_keys = ([keys.get("lat")] if keys.get("lat") else []) + list(_PATH_LAT_KEYS)
    seq_keys = ([keys.get("seq")] if keys.get("seq") else []) + ["seq", "index", "no"]
    time_keys = ([keys.get("time")] if keys.get("time") else []) + ["time", "timestamp", "ts"]
    label_key = keys.get("label") or ""
    out: List[Dict[str, Any]] = []
    for item in obj:
        if isinstance(item, dict):
            lng = _first_present(item, lng_keys)
            lat = _first_present(item, lat_keys)
            seq = _first_present(item, seq_keys)
            tm = _first_present(item, time_keys)
            label = _first_present(item, (label_key,)) if label_key else None
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            lng, lat, seq, tm, label = item[0], item[1], None, None, None
        else:
            continue
        lngf, latf = _to_float(lng), _to_float(lat)
        if lngf is None or latf is None:
            continue
        out.append({"lng": lngf, "lat": latf, "seq": seq, "time": tm, "label": label})
    return out


def _geojson_coords(coords: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(coords, list):
        return out
    for c in coords:
        if isinstance(c, (list, tuple)) and len(c) >= 2:
            lngf, latf = _to_float(c[0]), _to_float(c[1])
            if lngf is not None and latf is not None:
                out.append({"lng": lngf, "lat": latf, "seq": None, "time": None, "label": None})
    return out


def _wkt_path_points(raw: Any) -> List[Dict[str, Any]]:
    """解析 WKT LINESTRING / LINESTRING Z 坐标串。"""
    if not isinstance(raw, str):
        return []
    m = re.search(r"LINESTRING\s*(?:ZM|Z|M)?\s*\(([^)]*)\)", raw, re.I)
    if not m:
        return []
    out: List[Dict[str, Any]] = []
    for pair in m.group(1).split(","):
        parts = pair.strip().split()
        if len(parts) < 2:
            continue
        lngf, latf = _to_float(parts[0]), _to_float(parts[1])
        if lngf is None or latf is None:
            continue
        out.append({"lng": lngf, "lat": latf, "seq": None, "time": None, "label": None})
    return out


def _geojson_path_points(raw: Any) -> List[Dict[str, Any]]:
    """解析 GeoJSON LineString / MultiLineString / Feature / FeatureCollection。"""
    obj = raw
    if isinstance(raw, str):
        try:
            obj = json.loads(raw)
        except (TypeError, ValueError):
            return []
    if not isinstance(obj, dict):
        return []
    if obj.get("type") == "Feature" and isinstance(obj.get("geometry"), dict):
        return _geojson_path_points(obj["geometry"])
    if obj.get("type") == "FeatureCollection":
        for f in obj.get("features") or []:
            pts = _geojson_path_points(f)
            if len(pts) >= 2:
                return pts
        return []
    if obj.get("type") == "GeometryCollection":
        for g in obj.get("geometries") or []:
            pts = _geojson_path_points(g)
            if len(pts) >= 2:
                return pts
        return []
    if obj.get("type") in ("LineString", "MultiLineString"):
        coords = obj.get("coordinates")
        if obj.get("type") == "MultiLineString" and isinstance(coords, list) and coords:
            coords = coords[0]
        return _geojson_coords(coords)
    return []


def _from_to_points(row: Dict[str, Any], pairs: List[Tuple[str, str, str]],
                    spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """用多组坐标生成两点线段（from→to）。"""
    try:
        fi = int(spec.get("fromPairIndex", 0))
        ti = int(spec.get("toPairIndex", 1))
    except (TypeError, ValueError):
        fi, ti = 0, 1
    if fi >= len(pairs) or ti >= len(pairs):
        return []
    out: List[Dict[str, Any]] = []
    for idx, pi in enumerate((fi, ti)):
        _, lng_col, lat_col = pairs[pi]
        lngf, latf = _to_float(row.get(lng_col)), _to_float(row.get(lat_col))
        if lngf is None or latf is None:
            return []
        out.append({"lng": lngf, "lat": latf, "seq": idx, "time": None, "label": None})
    return out


def build_geo_features(rows: List[Dict[str, Any]], columns: List[str],
                       geo_kind_hint: str, table_name: str = "",
                       aircraft_index: Optional[Dict[str, Dict[str, Any]]] = None,
                       resolver: Optional[FieldResolver] = None,
                       path_spec_hint: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把明细行预整形为 SitMap 直接消费的地理特征。

    resolver 为字段解析器（注解优先、业务含义文本次之、列名启发式兜底）。
    不传时按"无注解"构造 —— 输出与改造前逐字一致（零回归的构造性保证）。

    Returns:
        {"kind": "tracks|points|circles|none", "tracks": [], "points": [], "circles": []}
    """
    table = str(table_name or "").lower()
    resolver = resolver or FieldResolver(None, columns, table_name)
    # 显式轨迹几何声明（pathSpec）：即使没有 lng/lat 坐标对，也可能从 JSON/WKT/GeoJSON 展开轨迹
    annotated_spec = resolver.path_spec()
    path_spec = path_spec_hint or annotated_spec
    path_source = "annotation" if annotated_spec else ("sniff" if path_spec_hint else "")
    table_unit_kind = resolver.unit_kind()

    def done(payload: Dict[str, Any]) -> Dict[str, Any]:
        """附带轨迹来源信息（调用方用于 warnings/sql_log，随后从数据包条目中剥离）。"""
        payload["_pathSource"] = path_source
        payload["_pathColumn"] = str((path_spec or {}).get("column") or "")
        return payload
    aircraft_index = aircraft_index or {}
    # 呼号反向索引：明细 SQL 未投影实体编号时，分组键会退化成任务号/名称，
    # 此时按呼号仍能补全机型类别与侦察/打击半径，避免动态能力圈与扫掠带整体缺失。
    aircraft_by_name: Dict[str, Dict[str, Any]] = {}
    for item in aircraft_index.values():
        if not isinstance(item, dict):
            continue
        callsign = str(item.get("callsign") or "").strip()
        if callsign:
            aircraft_by_name.setdefault(callsign, item)

    def aircraft_meta_of(acid: str, name: str = "") -> Dict[str, Any]:
        """按实体编号查机型档案，未命中时按呼号/名称兜底。"""
        meta = aircraft_index.get(acid)
        if meta:
            return meta
        return aircraft_by_name.get(str(name or "").strip(), {})

    empty = {"kind": "none", "tracks": [], "points": [], "circles": [], "units": []}
    # 坐标：注解优先 → 能力画像 → 列名启发式；画像命中时整体替换候选，
    # 避免误配到同表的其它坐标前缀（如 JD/WD 这类拼音缩写列）
    annotated_pairs = resolver.coord_pairs()
    annotated_pair = None if annotated_pairs else resolver.annotated_coord_pair()
    profile_pair = None if (annotated_pairs or annotated_pair) else resolver.profile_geo_pair()
    if annotated_pairs:
        pairs = annotated_pairs
    elif annotated_pair:
        pairs = [("", annotated_pair[0], annotated_pair[1])]
    elif profile_pair:
        pairs = [("", profile_pair[0], profile_pair[1])]
    else:
        pairs = _find_coord_pairs(columns)
    # 没有注解 pathSpec、也没有坐标对时，才按真实取值嗅探轨迹几何列（宁可空白，不画错）
    if not pairs and not path_spec:
        sniffed = path_sniff.detect_path_spec(rows, columns)
        if sniffed:
            path_spec = sniffed
            path_source = "sniff"
    if not pairs and not path_spec:
        return done(empty)

    seq_field = resolver.seq_column()
    time_field = resolver.event_time_column()
    mission_field = _find_field(columns, ("mission_id", "mission"))
    alt_field = resolver.altitude_column()
    speed_field = resolver.speed_column()
    heading_field = resolver.heading_column()
    name_fields = [
        c for c in columns
        if any(tok in str(c).lower()
               for tok in ("name", "callsign", "aircraft", "目标", "名称", "呼号"))
    ]
    # 敌机编号优先于通用 aircraft_id，避免分组落到错误列；中文编号词最后兜底
    # 业务词表只在命中时才用；否则用精确键识别（避免 valid_from/paid_at 含 "id" 被误选）
    id_field = (_find_field(columns, ("enemy_aircraft_id", "aircraft_id", "target_id",
                                      "threat_id", "range_id"))
                or resolver.key_column()
                or resolver.profile_entity_key())
    name_field = (_find_field(columns, ("enemy_aircraft_name", "aircraft_name", "callsign",
                                        "threat_name", "target_name", "base_name", "name",
                                        "呼号", "名称", "姓名"))
                  or resolver.profile_name_column())
    type_field = resolver.type_column(
        _find_field(columns, ("threat_type", "category", "range_type",
                              "damage_type", "weapon_type", "type", "kind",
                              "类别", "类型", "分类", "种类")))
    status_field = resolver.status_column(
        _find_field(columns, ("hit_result", "status", "severity", "状态", "结果", "健康")))
    kind_field = _find_field(columns, ("type", "category", "kind", "threat_level"))
    faction_column = resolver.faction_column()
    # 象形符号：字段注解 symbol 优先，其次数据集 symbolDefault；无注解返回空（前端走原推断）
    symbol_hint = resolver.symbol(type_field or "")

    def resolve_faction(row: Dict[str, Any], acid: str = "") -> Tuple[str, str]:
        """阵营解析：注解值映射优先，兜底行值 → 飞机档案索引 → 表名（enemy 表为敌方=蓝方）。"""
        return resolver.faction_of(row, column=faction_column,
                                   fallback_unit="蓝方" if "enemy" in table else "",
                                   aircraft_index=aircraft_index, track_id=acid)

    def attach_faction(item: Dict[str, Any], row: Dict[str, Any], acid: str = "") -> Dict[str, Any]:
        """写入阵营；颜色仅在由注解值映射推导时出现（无注解时字段不出现，保证零回归）。"""
        faction, color = resolve_faction(row, acid)
        item["faction"] = faction
        if color:
            item["factionColor"] = color
        return item

    def attach_symbol(item: Dict[str, Any]) -> Dict[str, Any]:
        """写入象形符号键（仅注解命中时出现）。"""
        if symbol_hint:
            item["symbol"] = symbol_hint
        return item

    def attach_status_key(item: Dict[str, Any], row: Dict[str, Any]) -> Dict[str, Any]:
        """写入状态规范键与可选的注解样式（statusStyle），供前端优先使用。"""
        if status_field:
            key = resolver.status_key(status_field, row.get(status_field))
            if key:
                item["statusKey"] = key
                styles = resolver.value_styles().get("status")
                if isinstance(styles, dict):
                    style = styles.get(key)
                    if isinstance(style, dict):
                        item["statusStyle"] = style
        return item

    def build_path_tracks(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
        """按数据集 pathSpec 把"一行一条轨迹"展开为标准 tracks（JSON/WKT/GeoJSON/起终点）。"""
        mode = spec["mode"]
        col = str(spec.get("column") or "")
        keys = spec.get("pointKeys") if isinstance(spec.get("pointKeys"), dict) else {}
        # from_to 使用外层已解析的坐标组（注解 coordPairs/role 配对优先、列名启发式兜底），
        # 不能再用列名重算，否则注解声明的坐标组会被绕过
        path_id_field = (_find_field(columns, ("track_id", "route_id", "path_id",
                                               "segment_id", "trip_id", "id")) or id_field)
        path_name_field = (_find_field(columns, ("track_name", "route_name",
                                                 "path_name", "name", "名称")) or name_field)
        point_budget = config.IPAGE_MAP_POINT_LIMIT
        out: List[Dict[str, Any]] = []
        total = 0
        for idx, row in enumerate(rows):
            if mode == "from_to":
                pts = _from_to_points(row, pairs, spec)
            else:
                raw = row.get(col)
                if mode == "json_array":
                    pts = _json_path_points(raw, keys)
                elif mode == "wkt":
                    pts = _wkt_path_points(raw)
                elif mode == "geojson":
                    pts = _geojson_path_points(raw)
                else:
                    pts = []
            if len(pts) < 2:
                continue
            if any(p.get("seq") is not None for p in pts):
                pts.sort(key=lambda p: _ordered_key(p.get("seq")))
            if len(pts) > _MAX_POINTS_PER_TRACK:
                pts = [pts[i] for i in _thin_indices(len(pts), _MAX_POINTS_PER_TRACK)]
            acid = str(row.get(path_id_field) or "") if path_id_field else ""
            if not acid:
                acid = f"path-{idx + 1}"
            name = str(row.get(path_name_field) or "") if path_name_field else ""
            if not name:
                name = acid
            props = {k: v for k, v in row.items() if k not in (col, "")}
            track = {
                "id": acid, "name": name, "category": "", "missionId": "",
                "points": [{
                    "lng": p["lng"], "lat": p["lat"],
                    "seq": p.get("seq"),
                    "time": str(p["time"]) if p.get("time") is not None else None,
                    "alt": None, "speed": None, "heading": None,
                    "props": {**props, **({"label": p["label"]} if p.get("label") else {})},
                } for p in pts],
            }
            attach_symbol(track)
            attach_faction(track, row, acid)
            attach_status_key(track, row)
            out.append(track)
            total += len(pts)
            if total >= point_budget:
                break
        return out

    # 显式轨迹几何声明优先于逐点长表/散点
    if path_spec:
        path_tracks = build_path_tracks(path_spec)
        if path_tracks:
            return done({"kind": "tracks", "tracks": path_tracks, "points": [],
                         "units": [], "circles": []})

    # 多坐标组 + 规划为航迹：把首两组坐标连成起终点线段（无轨迹几何列时的通用兜底）
    if geo_kind_hint == "tracks" and len(pairs) >= 2:
        pair_a, pair_b = pairs[0], pairs[1]
        ft_tracks = []
        for idx, row in enumerate(rows):
            lng1, lat1 = _to_float(row.get(pair_a[1])), _to_float(row.get(pair_a[2]))
            lng2, lat2 = _to_float(row.get(pair_b[1])), _to_float(row.get(pair_b[2]))
            if None in (lng1, lat1, lng2, lat2):
                continue
            acid = str(row.get(id_field) or "") if id_field else ""
            if not acid:
                acid = f"path-{idx + 1}"
            name = str(row.get(name_field) or "") if name_field else ""
            if not name:
                name = acid
            track = {"id": acid, "name": name, "category": "", "missionId": "",
                     "points": [{"lng": lng1, "lat": lat1, "seq": 0, "time": None},
                                {"lng": lng2, "lat": lat2, "seq": 1, "time": None}]}
            attach_symbol(track)
            attach_faction(track, row, acid)
            attach_status_key(track, row)
            ft_tracks.append(track)
            if len(ft_tracks) >= config.IPAGE_MAP_POINT_LIMIT:
                break
        if ft_tracks:
            return done({"kind": "tracks", "tracks": ft_tracks, "points": [],
                         "units": [], "circles": []})

    hint = geo_kind_hint if geo_kind_hint in ("tracks", "points", "circles") else "points"

    # ── 范围圈：静态阵地/目标的固定范围圈 ──
    # 一表可含多根半径列（探测/侦察 + 打击），每根半径各自成圈、类型与半径严格配对；
    # 同时输出圆心处的单位符号，避免地图上只剩一个"孤零零的圈"。
    radius_cols = resolver.radius_columns()
    if hint == "circles" and radius_cols:
        circles = []
        circle_units = []
        for row in rows:
            pair = _pick_coord_pair(pairs)
            if not pair:
                continue
            lng, lat = _to_float(row.get(pair[0])), _to_float(row.get(pair[1]))
            if lng is None or lat is None:
                continue
            name = str(row.get(name_field) or
                       (row.get(name_fields[0]) if name_fields else "") or "")
            faction, faction_color = resolve_faction(row)
            row_range_type = str(row.get("range_type") or "")
            multi_radius = len(radius_cols) > 1
            for rc in radius_cols:
                radius = _to_float(row.get(rc))
                if radius is None or radius <= 0:
                    continue
                col_kind = resolver.radius_kind_of(rc)
                if col_kind:
                    # 列名/注解已说明半径含义 → 类型随列走，不再被别的半径列带偏
                    kind = col_kind
                    range_type = "打击范围" if kind == "strike" else "侦察范围"
                else:
                    # 无线索（如单一 radius_km）→ 沿用 range_type 列判定，兜底侦察圈
                    kind = "strike" if "打击" in row_range_type else "recon"
                    range_type = row_range_type or ("打击范围" if kind == "strike" else "侦察范围")
                circle = {
                    "lng": lng, "lat": lat, "radiusKm": radius,
                    # 多根半径时圈名加范围后缀，便于图例/弹窗区分（探测一个、打击一个）
                    "name": (name + "·" + range_type) if multi_radius else name,
                    "faction": faction,
                    "rangeType": range_type,
                    "kind": kind,
                }
                if faction_color:
                    circle["factionColor"] = faction_color
                circles.append(circle)
            if table_unit_kind:
                unit = {
                    "lng": lng, "lat": lat, "name": name, "unitKind": table_unit_kind,
                    "type": str(row.get(type_field) or "") if type_field else "",
                    "status": str(row.get(status_field) or "") if status_field else "",
                }
                attach_symbol(unit)
                attach_faction(unit, row)
                attach_status_key(unit, row)
                circle_units.append(unit)
        if circles:
            limit = config.IPAGE_MAP_POINT_LIMIT
            return done({"kind": "circles", "tracks": [], "points": [],
                         "units": circle_units[:limit], "circles": circles[:limit]})

    # ── 航迹：按(实体,任务)分组 + seq/time 排序 + 每航迹抽稀 ──
    # 同一飞机多个任务必须按 mission 拆成独立航迹，否则跨任务点会交叉连线
    if hint == "tracks":
        pair = _pick_coord_pair(pairs, ("track",))
        # 拆分键：注解 trackGroupKey 优先（须全部命中），否则历史口径（实体列 + 任务列）
        group_cols = resolver.track_group_columns(
            id_field, mission_field, name_fields[0] if name_fields else None)
        if pair and group_cols:
            lng_field, lat_field = pair
            groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
            for row in rows:
                lng, lat = _to_float(row.get(lng_field)), _to_float(row.get(lat_field))
                if lng is None or lat is None:
                    continue
                key = tuple(str(row.get(col) or "") for col in group_cols)
                groups.setdefault(key, []).append(row)
            tracks = []
            lone_points = []
            point_budget = config.IPAGE_MAP_POINT_LIMIT
            per_track = max(20, min(_MAX_POINTS_PER_TRACK,
                                    point_budget // max(1, len(groups))))
            total_points = 0
            for key, group_rows in groups.items():
                # 首列为实体标识（无值时与历史一致记作未知目标），其余列为任务维度
                acid = key[0] or "未知目标"
                mission = "|".join(part for part in key[1:] if part)
                sort_field = seq_field or time_field
                if sort_field:
                    # 数值字段必须按数值排序：字符串排序会使 seq 10 排到 2 前，
                    # 整条航迹点序错乱、被连成分叉方框
                    group_rows = sorted(group_rows,
                                        key=lambda r: _ordered_key(r.get(sort_field)))
                # 不足 2 点不构成航迹，作为飞机位置点标注
                if len(group_rows) < 2:
                    r0 = group_rows[0]
                    lone_name = str(r0.get(name_field) or acid) if name_field else acid
                    lone = {
                        "lng": _to_float(r0.get(lng_field)), "lat": _to_float(r0.get(lat_field)),
                        "name": lone_name,
                        "kind": "aircraft", "unitKind": "aircraft",
                        "type": aircraft_meta_of(acid, lone_name).get("category") or "",
                        "time": str(r0.get(time_field)) if time_field and r0.get(time_field) is not None else None,
                    }
                    attach_symbol(lone)
                    attach_faction(lone, r0, acid)
                    attach_status_key(lone, r0)
                    lone_points.append(lone)
                    continue
                indices = _thin_indices(len(group_rows), per_track)
                points = []
                for i in indices:
                    r = group_rows[i]
                    props = {k: v for k, v in r.items()
                             if k not in (lng_field, lat_field)}
                    points.append({
                        "lng": _to_float(r.get(lng_field)),
                        "lat": _to_float(r.get(lat_field)),
                        "seq": r.get(seq_field) if seq_field else None,
                        "time": str(r.get(time_field)) if time_field and r.get(time_field) is not None else None,
                        "alt": r.get(alt_field) if alt_field else None,
                        "speed": r.get(speed_field) if speed_field else None,
                        "heading": r.get(heading_field) if heading_field else None,
                        "props": props,
                    })
                name = acid
                if name_field:
                    for r in group_rows:
                        if r.get(name_field):
                            name = str(r.get(name_field))
                            break
                ac_meta = aircraft_meta_of(acid, name)
                track = {
                    "id": acid,
                    "name": name,
                    "category": ac_meta.get("category") or "",
                    "missionId": mission,
                    "strikeRadiusKm": ac_meta.get("strikeRadiusKm"),
                    "reconRadiusKm": ac_meta.get("reconRadiusKm"),
                    "points": points,
                }
                attach_symbol(track)
                attach_faction(track, group_rows[0], acid)
                attach_status_key(track, group_rows[0])
                tracks.append(track)
                total_points += len(points)
                if total_points >= point_budget:
                    break
            if tracks:
                return done({"kind": "tracks", "tracks": tracks, "points": lone_points,
                             "units": lone_points, "circles": []})

    # ── 多坐标组：每组各出一批点（组名 + 组色区分，单组时不进入）──
    if len(pairs) > 1:
        multi_units: List[Dict[str, Any]] = []
        group_colors = list(field_resolver.FACTION_PALETTE)
        seen_multi = set()
        for row in rows:
            for gi, (group_name, lng_field, lat_field) in enumerate(pairs):
                lng, lat = _to_float(row.get(lng_field)), _to_float(row.get(lat_field))
                if lng is None or lat is None:
                    continue
                if table_unit_kind == "base":
                    dk = (round(lng, 4), round(lat, 4))
                    if dk in seen_multi:
                        continue
                name = ""
                for nf in name_fields[:2]:
                    if row.get(nf):
                        name = str(row.get(nf))
                        break
                props = {k: v for k, v in row.items() if k not in (lng_field, lat_field)}
                type_val = str(row.get(type_field)) if type_field and row.get(type_field) is not None else ""
                kind = table_unit_kind or type_val or "other"
                acid = str(row.get(id_field) or "") if id_field else ""
                unit = {
                    "lng": lng, "lat": lat, "name": name[:40], "kind": kind,
                    "unitKind": table_unit_kind or "other", "id": acid, "type": type_val,
                    "status": str(row.get(status_field)) if status_field and row.get(status_field) is not None else "",
                    "time": None, "props": props,
                    "group": group_name or f"组{gi + 1}",
                    "groupColor": group_colors[gi % len(group_colors)],
                }
                if not unit["type"]:
                    unit["type"] = unit["group"]
                attach_symbol(unit)
                attach_faction(unit, row, acid)
                attach_status_key(unit, row)
                if table_unit_kind == "base":
                    seen_multi.add((round(lng, 4), round(lat, 4)))
                multi_units.append(unit)
                if len(multi_units) >= config.IPAGE_MAP_POINT_LIMIT:
                    break
            if len(multi_units) >= config.IPAGE_MAP_POINT_LIMIT:
                break
        if multi_units:
            return done({"kind": "points", "tracks": [], "points": multi_units,
                         "units": multi_units, "circles": []})

    # ── 单位点标注（tracks 条件不满足时也回落到此）──
    pair = _pick_coord_pair(pairs, ("event", "home", ""))
    if not pair:
        pair = _pick_coord_pair(pairs)
    if not pair:
        # 声明了 pathSpec/坐标注解但当前结果集没有任何可用坐标对：保留空态，不抛异常
        return done(empty)
    lng_field, lat_field = pair
    points = []
    seen = set()  # 基地等档案表多行同坐标去重
    for row in rows:
        lng, lat = _to_float(row.get(lng_field)), _to_float(row.get(lat_field))
        if lng is None or lat is None:
            continue
        # 基地语义：名称必须取驻场基地名列（callsign 是飞机呼号，会破坏基地聚合）
        name = ""
        if table_unit_kind == "base":
            base_col = next((c for c in columns
                             if "base" in str(c).lower() and "name" in str(c).lower()), None)
            if base_col and row.get(base_col):
                name = str(row.get(base_col))
        if not name:
            for nf in name_fields[:2]:
                if row.get(nf):
                    name = str(row.get(nf))
                    break
        # 基地语义：飞机档案表按驻场坐标聚合，同一基地只保留一个点
        if table_unit_kind == "base":
            dedup_key = (name[:40], round(lng, 4), round(lat, 4))
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
        props = {k: v for k, v in row.items() if k not in (lng_field, lat_field)}
        type_val = str(row.get(type_field)) if type_field and row.get(type_field) is not None else ""
        # 基地点的 type_field 可能误命中机型外键（aircraft_type_id），基地无类别枚举
        if table_unit_kind == "base":
            type_val = ""
        # kind 兼容旧消费方：表语义优先，其次取类型列原值
        kind = table_unit_kind or type_val or "other"
        acid = str(row.get(id_field) or "") if id_field else ""
        unit = {
            "lng": lng, "lat": lat,
            "name": name[:40],
            "kind": kind,
            "unitKind": table_unit_kind or "other",
            "id": acid,
            "type": type_val,
            "status": str(row.get(status_field)) if status_field and row.get(status_field) is not None else "",
            "time": str(row.get(time_field)) if time_field and row.get(time_field) is not None else None,
            "props": props,
        }
        attach_symbol(unit)
        attach_faction(unit, row, acid)
        attach_status_key(unit, row)
        points.append(unit)
    indices = _thin_indices(len(points), config.IPAGE_MAP_POINT_LIMIT)
    units = [points[i] for i in indices]
    return done({"kind": "points", "tracks": [], "points": units,
                 "units": units, "circles": []})


# ──────────────────────────────────────────────────────────────────
# 时间轴汇总（跨数据集，供 page-kit 日期轴/日内播放）
# ──────────────────────────────────────────────────────────────────

def _min_str(a: Optional[str], b: Optional[str]) -> Optional[str]:
    if not a:
        return b
    if not b:
        return a
    return a if a <= b else b


def _max_str(a: Optional[str], b: Optional[str]) -> Optional[str]:
    if not a:
        return b
    if not b:
        return a
    return a if a >= b else b


def build_map_timeline(entries: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """从各数据集 geoFeatures 汇总时间轴元数据。

    一条 track 对应一个架次任务（researcher 已按 mission 拆轨）；
    事件点时间也纳入整体日期范围。无任何带时间的地理特征时返回 None。
    """
    missions: Dict[str, Dict[str, Any]] = {}
    min_time: Optional[str] = None
    max_time: Optional[str] = None

    for entry in entries:
        geo = entry.get("geoFeatures") or {}
        for tr in geo.get("tracks") or []:
            times = [p.get("time") for p in (tr.get("points") or []) if p.get("time")]
            if not times:
                continue
            t0, t1 = min(times), max(times)
            min_time, max_time = _min_str(min_time, t0), _max_str(max_time, t1)
            mid = tr.get("missionId") or f"{tr.get('id') or tr.get('name')}@{t0[:10]}"
            if mid not in missions:
                missions[mid] = {
                    "missionId": mid,
                    "aircraftId": tr.get("id") or "",
                    "name": tr.get("name") or "",
                    "faction": tr.get("faction") or "",
                    "category": tr.get("category") or "",
                    "date": t0[:10],
                    "startTime": t0[11:16] if len(t0) >= 16 else "",
                    "endTime": t1[11:16] if len(t1) >= 16 else "",
                }
        for u in geo.get("units") or geo.get("points") or []:
            if u.get("time"):
                min_time = _min_str(min_time, str(u["time"]))
                max_time = _max_str(max_time, str(u["time"]))

    if not missions or not min_time:
        return None
    mission_list = sorted(missions.values(), key=lambda m: (m["date"], m["startTime"]))
    return {
        "startDate": min_time[:10],
        "endDate": (max_time or min_time)[:10],
        "startTime": min_time[11:16] if len(min_time) >= 16 else "",
        "endTime": (max_time or min_time)[11:16] if len(max_time or "") >= 16 else "",
        "missions": mission_list,
    }


# ──────────────────────────────────────────────────────────────────
# 确定性摘要
# ──────────────────────────────────────────────────────────────────

def build_summary(columns: List[str], rows: List[Dict[str, Any]]) -> str:
    """数值字段 min/max/sum + 分类字段 top-3，供 LLM 快速理解数据。"""
    if not rows:
        return "（无数据）"
    lines = [f"行数：{len(rows)}，字段数：{len(columns)}"]
    numeric_done = 0
    for col in columns[:20]:
        values = []
        for row in rows:
            v = _to_float(row.get(col))
            if v is not None:
                values.append(v)
        if values and numeric_done < 5:
            lines.append(f"{col}: min={min(values):.2f}, max={max(values):.2f}, "
                         f"avg={sum(values)/len(values):.2f}")
            numeric_done += 1
    category_done = 0
    for col in columns[:20]:
        counts: Dict[str, int] = {}
        for row in rows:
            v = row.get(col)
            if v is not None and not isinstance(v, (int, float)):
                counts[str(v)[:30]] = counts.get(str(v)[:30], 0) + 1
        if 1 < len(counts) <= 50 and category_done < 3:
            top3 = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
            lines.append(f"{col} 分布: " + "，".join(f"{k}:{v}" for k, v in top3))
            category_done += 1
    return "；".join(lines)


# ──────────────────────────────────────────────────────────────────
# 单个子问题取数
# ──────────────────────────────────────────────────────────────────

def _limit_sql(sql: str, limit: int, dialect: str = "") -> Tuple[str, bool]:
    """追加行数限制（+1 用于探测截断），返回 (sql, 是否生效)。

    方言能力由 sql_dialect 统一决定；未知方言不追加并返回 False，
    调用方写入 sql_log 告警，避免"静默按 MySQL 生成"。
    """
    return sql_dialect.get(dialect).wrap_limit(sql, int(limit) + 1)


def _dataset_name_map(meta: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    schemas = (meta.get("data", {}) or {}).get("schemas", []) if isinstance(meta, dict) else []
    result = {}
    for schema in schemas:
        if not isinstance(schema, dict):
            continue
        ds_id = str(schema.get("datasetId") or schema.get("id") or "")
        if ds_id:
            result[ds_id] = schema
    return result


def _entity_hit_terms(entity_hits: Optional[List[Dict[str, Any]]]) -> str:
    """从实体命中描述中提取标准维度值，拼接为空态提示用的中文短语。"""
    if not entity_hits:
        return ""
    terms: List[str] = []
    for hit in entity_hits:
        for val in (hit.get("values") or [])[:3]:
            text = str(val).strip()
            if text and text not in terms:
                terms.append(text)
    return "、".join(terms[:5])


# SQL 注入白名单允许的最大 IN 集合大小（超大集合仅靠行级兜底，不做文本注入）
_SCOPE_SQL_IN_LIMIT = 2000


def _mask_sql_literals(sql: str) -> str:
    """把 SQL 字符串字面量内容替换为空格，保留引号与结构，用于关键字定位。"""
    out: List[str] = []
    quote: Optional[str] = None
    i = 0
    while i < len(sql):
        ch = sql[i]
        if quote:
            out.append("\n" if ch == "\n" else " ")
            if ch == quote:
                # SQL 标准转义：'' 或 "" 表示字面引号
                if i + 1 < len(sql) and sql[i + 1] == quote:
                    out.append(" ")
                    i += 2
                    continue
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
                out.append(" ")
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def _inject_scope_where(sql: str, scope: Dict[str, set], dialect: str = "") -> str:
    """向单表 SELECT 确定性注入实体白名单 WHERE 条件。

    聚合 SQL 的结果列通常不含外键列，行级过滤无从生效，因此在 SQL 执行前
    直接注入 WHERE。列名来自维度图（标识符正则白名单），按数据源方言引用，
    值全部参数化为转义字面量；重复注入（LLM 已写同名列条件）仅冗余不改变语义。
    """
    if not sql or not scope:
        return sql
    spec = sql_dialect.get(dialect)
    conds: List[str] = []
    for col, ids in scope.items():
        values = sorted(ids)
        if not values or len(values) > _SCOPE_SQL_IN_LIMIT:
            continue
        literals = ", ".join("'" + str(v).replace("'", "''") + "'" for v in values)
        conds.append(f"{spec.quote(col)} IN ({literals})")
    if not conds:
        return sql
    extra = " AND ".join(conds)
    masked = _mask_sql_literals(sql)
    m = re.search(r"\bWHERE\b", masked, re.IGNORECASE)
    if m:
        return sql[:m.end()] + " " + extra + " AND " + sql[m.end():]
    # 无 WHERE：插在第一个分组/排序/限流子句之前；都没有则追加到末尾
    anchor = re.search(r"\b(GROUP\s+BY|HAVING|ORDER\s+BY|LIMIT|FETCH\s+(?:FIRST|NEXT))\b",
                       masked, re.IGNORECASE)
    if anchor:
        return sql[:anchor.start()] + f" WHERE {extra} " + sql[anchor.start():]
    return sql.rstrip().rstrip(";") + f" WHERE {extra}"


# ──────────────────────────────────────────────────────────────────
# 时序（时间桶）取数：确定性 SQL + 后端统一时间轴
# ──────────────────────────────────────────────────────────────────

# 桶宽档位（秒）→ 名称；前端/图表按 bucketSeconds 推断当前桶归属
_BUCKET_NAMES = {
    60: "minute", 120: "2minute", 180: "3minute", 300: "5minute",
    600: "10minute", 900: "15minute", 1800: "30minute",
    3600: "hour", 10800: "3hour", 21600: "6hour", 43200: "12hour", 86400: "day",
}

# auto 档位：从细到粗，按"桶数 ≤ 上限"选第一个能装下的档位
_AUTO_STEPS = [60, 300, 900, 1800, 3600, 10800, 21600, 43200, 86400]

# 单日态势页面的帧步长候选（秒）：按目标帧数选档，保证逐帧显示不堆叠
_PAGE_FRAME_STEPS = [60, 120, 180, 300, 600, 900, 1800, 3600]


def bucket_step_for(seconds_hint: Any, span_seconds: float) -> int:
    """把规划/配置给的桶宽提示收敛成合法档位。

    Args:
        seconds_hint: 桶宽（秒）或档位名 minute/5minute/15minute/hour/day；
            非法或 auto 时按跨度自动选
        span_seconds: 数据时间跨度（秒）
    """
    hint = None
    if isinstance(seconds_hint, str):
        # 支持配置/规划里写档位名（IPAGE_TIMELINE_BUCKET=minute 等）
        name = seconds_hint.strip().lower()
        if name in ("", "auto"):
            hint = None
        else:
            hint = {"minute": 60, "5minute": 300, "15minute": 900,
                    "30minute": 1800, "hour": 3600, "3hour": 10800,
                    "6hour": 21600, "12hour": 43200, "day": 86400}.get(name)
    else:
        try:
            hint = int(seconds_hint) if seconds_hint not in (None, "", "auto") else None
        except (TypeError, ValueError):
            hint = None
    if hint and hint > 0:
        # 收敛到最近的合法档位（向上取整，避免桶数爆炸）
        for s in _AUTO_STEPS:
            if hint <= s:
                return s
        return _AUTO_STEPS[-1]
    span = max(float(span_seconds or 0), 60.0)
    for s in _AUTO_STEPS:
        if span / s <= config.IPAGE_TIMELINE_MAX_BUCKETS:
            return s
    return _AUTO_STEPS[-1]


def page_frame_step(span_seconds: float, target_frames: int) -> int:
    """按目标帧数为单日态势页面选择时间轴步长（秒）。

    帧数按"起点帧 + 每步一帧"估算，选第一个不超过目标帧数的档位；
    全部档位都超出时返回最大档位（帧数仍由 MAX_BUCKETS 兜底）。

    Args:
        span_seconds: 数据时间跨度（秒）
        target_frames: 目标帧数上限

    Returns:
        候选帧步长（秒）
    """
    span = max(float(span_seconds or 0), 60.0)
    limit = max(2, int(target_frames or 0))
    for s in _PAGE_FRAME_STEPS:
        if span / s + 1 <= limit:
            return s
    return _PAGE_FRAME_STEPS[-1]


def bucket_expr(dialect: str, column: str, step_seconds: int) -> str:
    """生成时间桶表达式（字符串桶起点，统一 YYYY-MM-DD HH:MM:SS）。

    具体语法由 ``sql_dialect`` 的方言规格决定；未知方言返回空串，
    调用方据此把时序子问题降级为普通聚合。
    """
    spec = sql_dialect.get(dialect)
    return spec.bucket_expr(spec.quote(column), int(step_seconds)) or ""


def _sql_literal(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def build_timeseries_sql(dialect: str, table_name: str, columns: List[str],
                         time_column: str, step_seconds: int,
                         group_columns: List[str], metric: Dict[str, Any],
                         filters: Dict[str, Any]) -> str:
    """确定性生成"桶 × 分组"聚合 SQL（不依赖 LLM，避免方言/别名差异）。

    输出列固定为：bucketKey（桶起点字符串）、分组列、value（聚合值）。
    返回空串表示该方言无法生成时间桶表达式（未知方言），调用方应降级为 aggregate。
    """
    spec = sql_dialect.get(dialect)
    bucket = spec.bucket_expr(spec.quote(time_column), int(step_seconds))
    if not bucket:
        return ""
    group_columns = [c for c in group_columns if c in columns]
    agg = str((metric or {}).get("agg") or "count").lower()
    agg_col = str((metric or {}).get("column") or "")
    if agg in ("sum", "avg", "max", "min") and agg_col in columns:
        value_expr = f"{agg.upper()}({spec.quote(agg_col)})"
    else:
        value_expr = "COUNT(*)"

    # 别名同样引用：保证各库返回的键名严格是 bucketKey/value（Oracle 未引用会大写）
    select_parts = [f"{bucket} AS {spec.quote('bucketKey')}"]
    for c in group_columns:
        select_parts.append(spec.quote(c))
    select_parts.append(f"{value_expr} AS {spec.quote('value')}")

    where_parts: List[str] = []
    for col, val in (filters or {}).items():
        if col not in columns:
            continue
        col_sql = spec.quote(col)
        if isinstance(val, dict):
            if val.get("gte") is not None:
                where_parts.append(f"{col_sql} >= {_sql_literal(val.get('gte'))}")
            if val.get("lte") is not None:
                where_parts.append(f"{col_sql} <= {_sql_literal(val.get('lte'))}")
        elif isinstance(val, (list, tuple)):
            vals = ", ".join(_sql_literal(v) for v in val[:500])
            if vals:
                where_parts.append(f"{col_sql} IN ({vals})")
        elif val is not None:
            where_parts.append(f"{col_sql} = {_sql_literal(val)}")

    # GROUP BY 用显式表达式（不用序号）：SQL Server 不接受 "GROUP BY 1"，
    # 而显式表达式在 MySQL/PostgreSQL/Oracle/达梦/H2 上同样合法。
    group_exprs = [bucket] + [spec.quote(c) for c in group_columns]
    sql = f"SELECT {', '.join(select_parts)} FROM {spec.quote(table_name)}"
    if where_parts:
        sql += " WHERE " + " AND ".join(where_parts)
    sql += f" GROUP BY {', '.join(group_exprs)} ORDER BY 1"
    return sql


def _parse_any_time(value: Any) -> Optional[str]:
    """把时间值规范化成 YYYY-MM-DD HH:MM:SS 字符串（无法解析返回 None）。"""
    text = str(value or "").strip()
    if not text:
        return None
    text = text.replace("T", " ")
    if "." in text:
        text = text.split(".", 1)[0]
    if len(text) == 10:
        text += " 00:00:00"
    try:
        return dt.datetime.fromisoformat(text).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def build_page_timeline(entries: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """汇总所有时间源，生成页面级统一时间轴（bundle.timeline）。

    时间源：
    1. mode=timeseries 数据集的 bucketKey；
    2. 地理明细的航迹点 / 事件点时刻。
    桶宽取各源所需的最细档位，再收敛到 ≤ IPAGE_TIMELINE_MAX_BUCKETS。
    只有一个桶时返回 None（时间轴无意义）。
    """
    moments: List[dt.datetime] = []
    geo_moments: List[dt.datetime] = []
    step_hint = 0
    has_geo = False
    has_ts = False

    for entry in entries or []:
        mode = str(entry.get("mode") or "")
        if mode == "timeseries":
            has_ts = True
            step_hint = max(step_hint, int(entry.get("bucketSeconds") or 0), 1)
            for row in entry.get("rows") or []:
                t = _parse_any_time(row.get("bucketKey"))
                if t:
                    moments.append(dt.datetime.fromisoformat(t))
        geo = entry.get("geoFeatures") or {}
        for tr in geo.get("tracks") or []:
            for p in tr.get("points") or []:
                t = _parse_any_time(p.get("time"))
                if t:
                    geo_moments.append(dt.datetime.fromisoformat(t))
        for u in (geo.get("units") or geo.get("points") or []):
            t = _parse_any_time(u.get("time"))
            if t:
                geo_moments.append(dt.datetime.fromisoformat(t))
        if geo.get("tracks") or geo.get("units") or geo.get("points"):
            has_geo = True

    moments.extend(geo_moments)
    if not moments:
        return None

    start_raw, end_raw = min(moments), max(moments)
    span = (end_raw - start_raw).total_seconds()

    # 桶宽选择：
    # 1. 单日态势（有地理时间点）按目标帧数选档，避免采样过密，保证逐帧显示；
    # 2. 跨多日/纯时序沿用"各时间源最细档位 + 桶数上限收敛"，不改变历史页面行为；
    # 3. 配置 IPAGE_TIMELINE_BUCKET 可强制覆盖（排障用）。
    forced = config.IPAGE_TIMELINE_BUCKET
    same_day = start_raw.date() == end_raw.date()
    if forced not in (None, "", "auto"):
        step = bucket_step_for(forced, span)
    elif same_day and geo_moments:
        step = page_frame_step(span, config.IPAGE_TIMELINE_TARGET_FRAMES)
    else:
        candidates: List[int] = []
        if step_hint > 0:
            candidates.append(bucket_step_for(step_hint, span))
        if geo_moments:
            geo_span = (max(geo_moments) - min(geo_moments)).total_seconds()
            candidates.append(bucket_step_for(None, geo_span))
        step = bucket_step_for(min(candidates) if candidates else None, span)

    def floor_to(d: dt.datetime, sec: int) -> dt.datetime:
        if sec >= 86400:
            return d.replace(hour=0, minute=0, second=0, microsecond=0)
        epoch = int(d.timestamp())
        return dt.datetime.fromtimestamp(epoch - epoch % sec)

    def fmt_label(d: dt.datetime) -> str:
        # 末尾补帧可能落在非整分时刻，此时标签补上秒，保证"真实时刻"可读
        has_sec = d.second != 0
        if step >= 86400 or span > 172800:
            return d.strftime("%m-%d %H:%M:%S" if has_sec else "%m-%d %H:%M")
        return d.strftime("%H:%M:%S" if has_sec else "%H:%M")

    start = floor_to(start_raw, step)
    buckets = []
    cur = start
    # 末桶也要包含 end_raw 所在桶
    while cur <= end_raw and len(buckets) < config.IPAGE_TIMELINE_MAX_BUCKETS:
        buckets.append({"t": cur.strftime("%Y-%m-%d %H:%M:%S"), "label": fmt_label(cur)})
        cur = cur + dt.timedelta(seconds=step)
    # 末尾补帧：粗步长时最后一个对齐桶可能早于 end_raw，
    # 不补则末尾事件（如最后一刻的打击）永远等不到自己的帧。
    # 用 end_raw 的精确秒数（不回退到整分），保证末帧能覆盖 end_raw 当时的事件。
    tail = end_raw.replace(microsecond=0)
    last_key = buckets[-1]["t"] if buckets else ""
    if tail.strftime("%Y-%m-%d %H:%M:%S") != last_key \
            and len(buckets) < config.IPAGE_TIMELINE_MAX_BUCKETS:
        buckets.append({"t": tail.strftime("%Y-%m-%d %H:%M:%S"), "label": fmt_label(tail)})
    # 只有一个桶时的时间轴没有拖动意义，按"不生成时间轴"处理，图表保持静态
    if len(buckets) < 2:
        return None

    return {
        "granularity": _BUCKET_NAMES.get(step, f"{step}s"),
        "bucketSeconds": step,
        "startTime": buckets[0]["t"],
        "endTime": (end_raw.strftime("%Y-%m-%d %H:%M:%S")),
        "buckets": buckets,
        "sources": {"geo": has_geo, "timeseries": has_ts},
    }


def execute_sub_question(sq: Dict[str, Any], meta: Dict[str, Any],
                         query: str, entity_scope: Dict[str, Any] = None,
                         entity_hits: List[Dict[str, Any]] = None) -> Dict[str, Any]:
    """执行一个子问题取数（同步，供 to_thread 并行）。

    entity_scope: 本次提问的实体白名单 {tableName: {列: set(允许值)}}，
    由 orchestrator 经通用维度解析得到；本表存在对应白名单时，无论 LLM SQL
    是否遵守，都会在 rows 进入数据包前做确定性行级过滤。

    Returns:
        数据包条目 dict（含 rows/geoFeatures/summary/sqlLog）。
    """
    qid = str(sq.get("id") or "q")
    dataset_id = str(sq.get("datasetId") or "")
    mode = str(sq.get("mode") or "aggregate")
    geo_hint = str(sq.get("geo") or "none")
    ds_meta = _dataset_name_map(meta).get(dataset_id, {})
    name = str(ds_meta.get("name") or ds_meta.get("tableName") or dataset_id)
    table_name = str(ds_meta.get("tableName") or "")
    dataset_sensitive = {
        str(c).strip().lower()
        for c in (ds_meta.get("sensitiveColumns") or [])
    }

    # 本表实体白名单（可能含本表维度列或外键 ID 集合）
    scope = dict((entity_scope or {}).get(table_name) or {})
    # 注入 LLM SQL 提示的白名单（ID 数量过大时不注入，仅靠服务端兜底过滤）
    scope_hint = None
    if scope:
        total_ids = sum(len(v) for v in scope.values())
        scope_hint = {col: sorted(ids) for col, ids in scope.items()} if total_ids <= 500 else None

    sql_log: Dict[str, Any] = {"qid": qid, "datasetId": dataset_id, "mode": mode}
    warnings: List[str] = []

    structure = admin_client.fetch_dataset_structure(dataset_id)
    fields = structure.get("fields") or []
    # SQL 方言在 timeseries / detail / aggregate 各分支都要用，必须在分支前初始化；
    # 否则 detail 分支引用未赋值的局部变量会抛 UnboundLocalError，导致地图子问题全部失败。
    dialect = profiler.dialect_for(meta, dataset_id)
    payload: Dict[str, Any] = {}
    ts_meta: Dict[str, Any] = {}

    if mode == "timeseries" and fields:
        # 时间桶聚合：确定性 SQL（不依赖 LLM），时间列由注解/列名解析
        all_columns = [str((f or {}).get("column") or "") for f in fields]
        resolver = build_resolver(meta, table_name, all_columns)
        time_col = str(sq.get("timeField") or "").strip()
        if time_col not in all_columns:
            time_col = resolver.event_time_column() or ""
        if not time_col:
            warnings.append("未找到可用的态势时间列，时序数据集降级为普通聚合")
            mode = "aggregate"
        else:
            bucket_hint = {"minute": 60, "5minute": 300, "15minute": 900,
                           "hour": 3600, "day": 86400}.get(
                               str(sq.get("bucket") or "").strip().lower(), None)
            span_seconds = 0.0
            spec = sql_dialect.get(dialect)
            if bucket_hint is None:
                # auto：先用一次 MIN/MAX 轻量探测时间跨度，再收敛桶宽（避免行数爆炸）
                probe_sql = (f"SELECT MIN({spec.quote(time_col)}) AS mn, "
                             f"MAX({spec.quote(time_col)}) AS mx FROM {spec.quote(table_name)}")
                probe = admin_client.execute_dataset_sql(dataset_id, probe_sql)
                if probe.get("success"):
                    _, probe_rows = _extract_rows_columns(probe)
                    if probe_rows:
                        mn = _parse_any_time(probe_rows[0].get("mn"))
                        mx = _parse_any_time(probe_rows[0].get("mx"))
                        if mn and mx:
                            span_seconds = (dt.datetime.fromisoformat(mx)
                                            - dt.datetime.fromisoformat(mn)).total_seconds()
            step = bucket_step_for(bucket_hint, span_seconds)
            group_cols = [str(c) for c in (sq.get("groupBy") or [])
                          if str(c) in all_columns][:3]
            sql = build_timeseries_sql(dialect, table_name, all_columns, time_col, step,
                                       group_cols, sq.get("metric") or {},
                                       sq.get("filters") or {})
            if not sql:
                # 未知方言没有可用的时间桶函数：不猜语法，显式降级
                warnings.append("数据源类型未识别或不支持时间桶表达式，时序数据集降级为普通聚合")
                mode = "aggregate"
            else:
                if scope:
                    sql = _inject_scope_where(sql, scope, dialect)
                    sql_log["scopeInjected"] = True
                sql, limited = _limit_sql(sql, config.IPAGE_TIMESERIES_ROW_LIMIT, dialect)
                if not limited:
                    sql_log["limitApplied"] = False
                sql_log["sql"] = sql
                payload = admin_client.execute_dataset_sql(dataset_id, sql)
                sql_log["viaSql"] = bool(payload.get("success"))
            if sql and payload.get("success"):
                ts_columns, ts_rows = _extract_rows_columns(payload)
                low_cols = [str(c).lower() for c in ts_columns]
                if "bucketkey" not in low_cols or "value" not in low_cols or not ts_rows:
                    warnings.append("时序聚合结果缺少 bucketKey/value，降级为普通聚合")
                    payload = {}
                else:
                    ts_meta = {"bucketSeconds": step, "valueField": "value",
                               "timeField": time_col, "groupBy": group_cols}
            elif sql:
                warnings.append(
                    f"时序聚合 SQL 执行失败，降级为普通聚合: {str(payload.get('message'))[:120]}")
                payload = {}
            if not payload:
                mode = "aggregate"
    elif fields:
        try:
            sql_result = call_llm_json(
                prompts.build_sql_messages(sq.get("question") or query, structure, mode,
                                           scope_hint=scope_hint),
                temperature=0.2,
                max_tokens=min(config.LLM_MAX_TOKENS, 4000),
                thinking_type=config.IPAGE_STRUCT_THINKING,
            )
            sql = str((sql_result or {}).get("sql") or "").strip()
        except Exception as exc:
            sql = ""
            warnings.append(f"SQL 生成失败: {str(exc)[:120]}")

        if sql:
            # 确定性兜底：无论 LLM 是否遵守 scope_hint，都强制注入白名单 WHERE
            if scope:
                sql = _inject_scope_where(sql, scope, dialect)
                sql_log["scopeInjected"] = True
            if mode == "detail":
                sql, limited = _limit_sql(sql, config.IPAGE_DETAIL_ROW_LIMIT, dialect)
                if not limited:
                    sql_log["limitApplied"] = False
            sql_log["sql"] = sql
            payload = admin_client.execute_dataset_sql(dataset_id, sql)
            sql_log["viaSql"] = bool(payload.get("success"))
            if not payload.get("success"):
                warnings.append(f"SQL 执行失败，回退整表: {str(payload.get('message'))[:120]}")
                payload = {}
        else:
            warnings.append("LLM 未生成 SQL，回退整表查询")
    else:
        warnings.append("数据集无字段元数据，回退整表查询")

    # 地理明细 SQL 成功但 0 行：回退整表查询后再统一应用实体过滤。
    # 无实体白名单时行为同现状（回退整表保地图不空白）；
    # 有实体白名单时，回退结果必须重新过滤，过滤后仍为空则如实呈现空态，
    # 严禁偷偷回退成全量（旧逻辑会把"问侦察机"放大成"所有飞机"）。
    if payload.get("success") and mode == "detail" and geo_hint != "none":
        _, _probe_rows = _extract_rows_columns(payload)
        if not _probe_rows:
            warnings.append("地理明细 SQL 返回 0 行，已回退整表查询后重新应用过滤条件")
            sql_log["fallbackFullForEmptyGeo"] = True
            payload = {}

    if not payload.get("success"):
        payload = admin_client.query_dataset_full(dataset_id, config.IPAGE_DATA_ROW_LIMIT)
        sql_log["viaSql"] = False
        if not payload.get("success"):
            raise RuntimeError(f"数据集 {dataset_id} 取数失败: {payload.get('message', '未知错误')}")

    columns, raw_rows = _extract_rows_columns(payload)
    # 实体白名单确定性过滤（脱敏/截断之前，保证图表/地图/表格口径一致）
    raw_rows, applied_scope = _apply_entity_scope(raw_rows, columns, scope)
    if applied_scope:
        sql_log["entityFilter"] = applied_scope
    # 轨迹列必须用完整原文解析：先识别（注解优先、其次嗅探），再脱敏/截断并豁免该列
    safe_columns = [c for c in columns if not _is_sensitive(c, dataset_sensitive)]
    geo_resolver = None
    path_hint: Optional[Dict[str, Any]] = None
    keep_full_columns = set()
    if mode == "detail" and geo_hint != "none":
        geo_resolver = build_resolver(meta, table_name, safe_columns)
        annotated_spec = geo_resolver.path_spec()
        if annotated_spec.get("column"):
            keep_full_columns.add(str(annotated_spec["column"]))
        else:
            has_pairs = bool(
                geo_resolver.coord_pairs() or geo_resolver.annotated_coord_pair()
                or geo_resolver.profile_geo_pair() or _find_coord_pairs(safe_columns)
            )
            if not has_pairs:
                sniffed = path_sniff.detect_path_spec(raw_rows, safe_columns)
                if sniffed and sniffed.get("column"):
                    path_hint = sniffed
                    keep_full_columns.add(str(sniffed["column"]))
    rows = _sanitize_rows(raw_rows, columns, dataset_sensitive, keep_full_columns)
    columns = [c for c in columns if not _is_sensitive(c, dataset_sensitive)]

    # 实体过滤后为空：给出明确中文提示并保留空态（不再二次回退全量）
    if scope and not rows:
        terms = _entity_hit_terms(entity_hits)
        tip = f"未找到与『{terms}』匹配的记录，已按该条件过滤" if terms \
            else "按问题中的筛选条件未找到匹配记录"
        warnings.append(tip)
        sql_log["entityFilterEmpty"] = True

    total_rows = len(rows)
    truncated = False
    if mode == "timeseries":
        row_cap = config.IPAGE_TIMESERIES_ROW_LIMIT
    elif mode == "aggregate":
        row_cap = config.IPAGE_CHART_ROW_LIMIT
    else:
        row_cap = config.IPAGE_DETAIL_ROW_LIMIT
    if len(rows) > row_cap:
        rows = rows[:row_cap]
        truncated = True

    geo = {"kind": "none", "tracks": [], "points": [], "circles": [], "units": []}
    detail_resolver: Optional[FieldResolver] = None
    if mode == "detail" and geo_hint != "none":
        # 字段解析器：注解优先（坐标/事件时间/拆分键/半径/单位大类/符号/阵营值映射），
        # 列名启发式兜底；数据源无注解时输出与改造前逐字一致
        resolver = geo_resolver or build_resolver(meta, table_name, columns)
        detail_resolver = resolver
        # 航迹档案补全：统一走通用维度 enrich（自动发现外键档案，不硬编码任何业务表名）
        aircraft_index = {}
        if geo_hint == "tracks":
            aircraft_index = load_entity_enrich_index(meta, table_name)
        geo = build_geo_features(rows, columns, geo_hint, table_name=table_name,
                                 aircraft_index=aircraft_index, resolver=resolver,
                                 path_spec_hint=path_hint)
        path_source = str(geo.pop("_pathSource", "") or "")
        path_column = str(geo.pop("_pathColumn", "") or "")
        if path_source:
            sql_log["pathSource"] = path_source
            sql_log["pathColumn"] = path_column
        if path_source == "sniff" and path_column:
            warnings.append(f"未配置轨迹注解，已按取值自动识别轨迹列 {path_column}")
        if geo["kind"] == "none":
            warnings.append(f"规划的地理形态 {geo_hint} 未在字段中找到可用坐标")
        # 注解问题如实上报，不阻断生成：
        # 1) 注解列在结果集中缺失（SQL 可能未投影该列）→ 回落列名启发式；
        # 2) 值域漂移：真实取值落在注解值域外（零成本，用内存行比对，不查库）；
        # 3) 值域采样比对：默认关闭（校验已左移到保存期），仅供排障打开。
        notes = list(resolver.notes) + resolver.value_drift_notes(rows)
        if config.IPAGE_ANNOTATION_SAMPLE_CHECK:
            notes += resolver.value_domain_notes()
        for note in dict.fromkeys(notes):
            warnings.append(note)

    # 筛选维度元数据化：把本次结果集中真实存在的归属/类别/状态列随数据包下发，
    # 前端据此渲染筛选条（历史数据包没有该字段时仍走前端旧逻辑）。
    filter_resolver = detail_resolver or build_resolver(meta, table_name, columns)
    filter_columns = _filter_columns(filter_resolver)
    filter_labels = _filter_value_labels(filter_resolver, filter_columns, rows)

    entry = {
        "id": qid,
        "datasetId": dataset_id,
        "name": name,
        "tableName": table_name,
        "purpose": str(sq.get("question") or ""),
        "mode": mode,
        "columns": columns,
        "rows": rows,
        "totalRows": total_rows,
        "truncated": truncated,
        "geo": {"kind": geo["kind"]},
        "geoFeatures": {k: geo[k] for k in ("tracks", "points", "circles", "units")},
        "summary": build_summary(columns, rows),
        "warnings": warnings,
        "_sqlLog": sql_log,
    }
    if filter_columns:
        entry["filterColumns"] = filter_columns
    if filter_labels:
        entry["filterValueLabels"] = filter_labels
    if mode == "timeseries" and ts_meta:
        # 前端按 bucketSeconds 把页面 tick 归属到数据桶，valueField 指示聚合值列
        entry.update({
            "bucketSeconds": ts_meta["bucketSeconds"],
            "valueField": ts_meta["valueField"],
            "timeField": ts_meta["timeField"],
            "groupBy": ts_meta.get("groupBy") or [],
        })
    return entry
