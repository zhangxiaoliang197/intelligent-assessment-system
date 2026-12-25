"""数据集语义视图 —— 把注解编译成“字段字典 + 实体组字典”。

定位与作用：
- 输入来自 `/export/for-llm` 的数据集元数据或 `DimensionGraph.TableSpec`；
- 输出统一的 `semanticView`，供 Planner 目录、SQL 提示、地图整形（researcher）、
  页面数据包与页面写作共同消费；
- 实体组（entity group）把同一行里的多组实体坐标与其实体属性（高度/速度/航向/状态/半径/
  名称/阵营等）归到一起，并给出中文标签与别名，供“按组筛选、按组串轨、按组展示属性”使用；
- 纯函数、零 IO、零业务硬编码：组名/标签/别名全部由注解（coordPairs.name、qualifier、
  businessMeaning/annotation/comment）与列名前缀推导。

与其它模块的边界：
- `field_resolver` 负责按列取注解、按角色/组选列；
- 本模块只做“把注解整理成结构”，不查库、不调用大模型。
"""
import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple

from agent import dimension_graph
from agent import field_resolver
from agent.dimension_graph import parse_semantic
from agent.field_text import merge_field_texts

# 各角色在“字段含义文本”里的角色词（用于从“攻击方经度”剥离出组标签“攻击方”）
_ROLE_LABEL_TOKENS: Dict[str, Tuple[str, ...]] = {
    "lng": ("longitude", "lng", "lon", "经度", "东经"),
    "lat": ("latitude", "lat", "纬度", "北纬"),
    "altitude": ("altitude", "height", "alt", "高度", "海拔"),
    "speed": ("velocity", "speed", "spd", "速度", "速率", "航速"),
    "heading": ("heading", "course", "hdg", "航向", "朝向"),
    "status": ("hit_result", "hitresult", "status", "state", "damage",
               "状态", "结果", "受损", "毁伤"),
    "radius": ("radius", "range", "半径", "范围"),
    "id": ("identifier", "id", "编号", "编码", "代码", "标识"),
    "name": ("callsign", "name", "呼号", "名称", "姓名"),
    "faction": ("faction", "camp", "side", "阵营", "归属", "隶属"),
    "time": ("time", "date", "时间", "日期", "时刻"),
    "path": ("geometry", "geom", "path", "轨迹几何", "轨迹", "路线"),
}

# 只取坐标的字段角色（不进入要素 attrs，避免重复展示经纬度）
_COORD_ROLES = ("lng", "lat")

# 组标签推导时优先参考的字段角色顺序（坐标/运动属性往往自带“攻击方经度”这类含义）
_LABEL_ROLE_ORDER = ("lng", "lat", "altitude", "speed", "heading", "status",
                     "radius", "id", "name", "faction", "measure", "dimension")

# 与 field_resolver.FACTION_PALETTE 同序同色，保证组色与既有地图配色一致
_GROUP_PALETTE = field_resolver.FACTION_PALETTE


def _stable_index(value: str, size: int) -> int:
    """按内容取稳定索引（md5，避免跨进程哈希随机化导致颜色漂移）。"""
    digest = hashlib.md5(str(value or "").encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % max(1, size)


def normalize_key(value: Any) -> str:
    """组键/限定键归一化（与 field_resolver.normalize_qualifier 同口径）。"""
    return field_resolver.normalize_qualifier(value)


def _clean_label(text: str) -> str:
    """清理从含义文本剥离角色词后的候选标签。"""
    candidate = str(text or "").strip()
    candidate = re.sub(r"^[\s_\-（）()]+|[\s_\-（）()]+$", "", candidate)
    return candidate


def _strip_role_words(text: str, role: str) -> str:
    """去掉含义文本中的角色词，得到候选实体组标签。"""
    raw = str(text or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    tokens = _ROLE_LABEL_TOKENS.get(str(role or "").strip(), ())
    remain = raw
    for token in sorted(tokens, key=len, reverse=True):
        idx = low.find(token)
        if idx >= 0:
            remain = raw[:idx] + raw[idx + len(token):]
            break
    return _clean_label(remain)


def _field_entries_from_schema(schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把导出元数据的 fields 统一成内部字段条目。"""
    entries: List[Dict[str, Any]] = []
    for item in (schema or {}).get("fields") or (schema or {}).get("columns") or []:
        if not isinstance(item, dict):
            continue
        column = str(item.get("column") or item.get("name") or item.get("fieldName") or "").strip()
        if not column:
            continue
        meaning = merge_field_texts(
            item.get("businessMeaning"), item.get("annotation"),
            item.get("comment"), item.get("label"))
        semantic_raw = item.get("semanticJson")
        if semantic_raw is None:
            semantic_raw = item.get("semantic")
        entries.append({
            "column": column,
            "type": str(item.get("type") or item.get("dataType") or ""),
            "meaning": str(meaning or "").strip(),
            "semantic": parse_semantic(semantic_raw),
        })
    return entries


def _field_entries_from_spec(spec: Any) -> List[Dict[str, Any]]:
    """把 TableSpec.columns 统一成内部字段条目。"""
    entries: List[Dict[str, Any]] = []
    for column, meta in (getattr(spec, "columns", None) or {}).items():
        meta = meta if isinstance(meta, dict) else {}
        semantic = meta.get("semantic")
        entries.append({
            "column": str(column),
            "type": str(meta.get("type") or ""),
            "meaning": str(meta.get("meaning") or "").strip(),
            "semantic": semantic if isinstance(semantic, dict) else {},
        })
    return entries


def _new_group(key: str, label: str, lng: str, lat: str) -> Dict[str, Any]:
    """构造一个实体组骨架；组色在确认是多实体组后统一分配（单组不写组色）。"""
    return {
        "key": key,
        "label": label,
        "lng": lng,
        "lat": lat,
        "aliases": [],
        "color": "",
        "fields": {"lng": lng, "lat": lat},
        "radius": [],
        "attrs": [],
    }


def _collect_coord_groups(entries: List[Dict[str, Any]],
                          ds_semantic: Dict[str, Any]) -> List[Dict[str, Any]]:
    """收集坐标组：显式 coordPairs 优先，其次字段角色 lng/lat 配对，最后 geometry 兜底。"""
    groups: List[Dict[str, Any]] = []
    by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def add_group(key: str, label: str, lng: str, lat: str) -> None:
        pair_key = (str(lng).lower(), str(lat).lower())
        existing = by_pair.get(pair_key)
        if existing is not None:
            if not existing.get("label") and label:
                existing["label"] = label
            return
        group = _new_group(key, label, lng, lat)
        groups.append(group)
        by_pair[pair_key] = group

    # 1) 数据集级显式 coordPairs（保留声明顺序与显式中文名）
    for idx, pair in enumerate(ds_semantic.get("coordPairs") or []):
        if not isinstance(pair, dict):
            continue
        lng = str(pair.get("lngColumn") or "").strip()
        lat = str(pair.get("latColumn") or "").strip()
        if not lng or not lat:
            continue
        name = str(pair.get("name") or "").strip()
        key = normalize_key(name) or dimension_graph.coord_role_key(lng, "lng") or f"group{idx + 1}"
        add_group(key, name, lng, lat)

    # 2) 字段角色 role=lng/lat 配对（与校验/运行时同一算法）
    lng_cols: List[str] = []
    lat_cols: List[str] = []
    for entry in entries:
        role = str((entry.get("semantic") or {}).get("role") or "").strip()
        if role == "lng":
            lng_cols.append(entry["column"])
        elif role == "lat":
            lat_cols.append(entry["column"])
    if lng_cols and lat_cols:
        pairs, _, _ = dimension_graph.pair_coordinate_roles(lng_cols, lat_cols)
        for key, lng, lat in dimension_graph.order_coord_pairs(list(pairs)):
            add_group(key or "", "", lng, lat)

    # 3) 数据集级 geometry 兜底（没有 coordPairs/字段角色时的单组场景）
    geometry = ds_semantic.get("geometry")
    if not groups and isinstance(geometry, dict):
        lng = str(geometry.get("lngColumn") or "").strip()
        lat = str(geometry.get("latColumn") or "").strip()
        if lng and lat:
            key = dimension_graph.coord_role_key(lng, "lng") or ""
            add_group(key, "", lng, lat)
    return groups


def _build_group_payload(group: Dict[str, Any], entries_by_col: Dict[str, Dict[str, Any]],
                         field_metas: Dict[str, Dict[str, Any]]) -> None:
    """为实体组推导中文标签、别名与 attrs。"""
    candidates: List[str] = []
    ordered_cols: List[str] = []
    for role in _LABEL_ROLE_ORDER:
        column = (group.get("fields") or {}).get(role)
        if column:
            ordered_cols.append(column)
        for item in group.get("radius") or []:
            if role == "radius" and item.get("column"):
                ordered_cols.append(item["column"])
    # 其余未在优先顺序里的绑定字段也参与候选/属性
    for column in entries_by_col:
        meta = field_metas.get(column) or {}
        if meta.get("groupKey") == group.get("key") and column not in ordered_cols:
            ordered_cols.append(column)
    for column in ordered_cols:
        meta = field_metas.get(column) or {}
        entry = entries_by_col.get(column) or {}
        role = str(meta.get("role") or "")
        meaning = str(entry.get("meaning") or meta.get("label") or "").strip()
        if meaning and meaning != column:
            candidate = _strip_role_words(meaning, role)
            if candidate and candidate.lower() != column.lower() and len(candidate) >= 2:
                if candidate not in candidates:
                    candidates.append(candidate)
    if not group.get("label") and candidates:
        group["label"] = candidates[0]
    label = str(group.get("label") or "").strip()
    aliases: List[str] = []
    for value in [str(group.get("key") or ""), label, *candidates]:
        text = str(value or "").strip()
        if text and text not in aliases:
            aliases.append(text)
    group["aliases"] = aliases
    if not group.get("label"):
        group["label"] = str(group.get("key") or "")
    # attrs：组内除经纬度外的全部注解字段（含标签/单位/值映射），供页面展示
    attrs: List[Dict[str, Any]] = []
    seen = set()
    for column in ordered_cols:
        meta = field_metas.get(column)
        if not meta or column in seen:
            continue
        seen.add(column)
        if str(meta.get("role") or "") in _COORD_ROLES:
            continue
        attrs.append(dict(meta))
    group["attrs"] = attrs


def build_semantic_view(schema: Dict[str, Any]) -> Dict[str, Any]:
    """从 `/export/for-llm` 的单数据集 schema 构建语义视图（纯函数）。"""
    schema = schema if isinstance(schema, dict) else {}
    ds_semantic = parse_semantic(schema.get("semanticJson"))
    entries = _field_entries_from_schema(schema)
    return _build_view(entries, ds_semantic, {
        "datasetId": str(schema.get("datasetId") or schema.get("id") or ""),
        "datasetName": str(schema.get("datasetName") or schema.get("name") or ""),
        "tableName": str(schema.get("tableName") or ""),
        "description": str(schema.get("description") or schema.get("businessMeaning") or ""),
    })


def build_for_meta(meta: Dict[str, Any], dataset_id: str = "",
                   table_name: str = "") -> Dict[str, Any]:
    """按 datasetId 或物理表名从 /export/for-llm 元数据构建语义视图。"""
    schemas = ((meta or {}).get("data") or {}).get("schemas") or [] \
        if isinstance(meta, dict) else []
    for schema in schemas:
        if not isinstance(schema, dict):
            continue
        sid = str(schema.get("datasetId") or schema.get("id") or "").strip()
        table = str(schema.get("tableName") or "").strip()
        if dataset_id and sid == str(dataset_id):
            return build_semantic_view(schema)
        if table_name and table == str(table_name):
            return build_semantic_view(schema)
    return {}


def build_semantic_view_from_spec(spec: Any) -> Dict[str, Any]:
    """从 DimensionGraph.TableSpec 构建语义视图（纯函数）。"""
    ds_semantic = getattr(spec, "semantic", None) if isinstance(
        getattr(spec, "semantic", None), dict) else {}
    entries = _field_entries_from_spec(spec)
    return _build_view(entries, ds_semantic, {
        "datasetId": str(getattr(spec, "dataset_id", "") or ""),
        "datasetName": "",
        "tableName": str(getattr(spec, "table", "") or ""),
        "description": "",
    })


def _build_view(entries: List[Dict[str, Any]], ds_semantic: Dict[str, Any],
                meta: Dict[str, str]) -> Dict[str, Any]:
    """统一构建语义视图：坐标分组 → 字段归组 → 标签/别名/attrs。"""
    entries_by_col = {entry["column"]: entry for entry in entries}
    groups = _collect_coord_groups(entries, ds_semantic)
    group_by_key: Dict[str, Dict[str, Any]] = {}
    for group in groups:
        group_by_key[normalize_key(group.get("key"))] = group

    field_metas: Dict[str, Dict[str, Any]] = {}
    global_columns: List[str] = []

    for entry in entries:
        column = entry["column"]
        semantic = entry.get("semantic") or {}
        role = str(semantic.get("role") or "").strip()
        explicit = normalize_key(semantic.get("qualifier"))
        qualifier = explicit or field_resolver.derive_role_qualifier(role, column)
        unit = str(semantic.get("unit") or "").strip()
        values = semantic.get("values") if isinstance(semantic.get("values"), dict) else {}
        synonyms = semantic.get("synonyms") if isinstance(semantic.get("synonyms"), dict) else {}
        meta_item: Dict[str, Any] = {
            "column": column,
            "role": role,
            "label": entry.get("meaning") or column,
            "unit": unit,
            "qualifier": qualifier,
            "groupKey": "",
            "groupLabel": "",
            "radiusKind": str(semantic.get("radiusKind") or "").strip(),
            "symbol": str(semantic.get("symbol") or "").strip(),
        }
        if values:
            meta_item["values"] = dict(values)
        if synonyms:
            meta_item["synonyms"] = dict(synonyms)
        field_metas[column] = meta_item

    # 先给坐标字段归组（按列名匹配）
    for group in groups:
        for role in _COORD_ROLES:
            column = (group.get("fields") or {}).get(role)
            if column and column in field_metas:
                field_metas[column]["groupKey"] = str(group.get("key") or "")
                field_metas[column]["qualifier"] = normalize_key(group.get("key"))

    # 再按限定键给属性字段归组
    for entry in entries:
        column = entry["column"]
        meta_item = field_metas[column]
        role = str(meta_item.get("role") or "")
        if role in _COORD_ROLES:
            if meta_item.get("groupKey") not in (None, ""):
                continue
        qualifier = normalize_key(meta_item.get("qualifier"))
        group = group_by_key.get(qualifier) if qualifier else None
        if group is None:
            global_columns.append(column)
            continue
        group_key = str(group.get("key") or "")
        meta_item["groupKey"] = group_key
        fields = group.setdefault("fields", {})
        if role == "radius":
            group.setdefault("radius", []).append({
                "column": column,
                "kind": str(meta_item.get("radiusKind") or ""),
            })
        elif role and role not in fields:
            fields[role] = column
        elif role:
            group.setdefault("extra", {}).setdefault(role, []).append(column)

    # 回填组标签并生成组 attrs
    for group in groups:
        _build_group_payload(group, entries_by_col, field_metas)
        for column, meta_item in field_metas.items():
            if meta_item.get("groupKey") == str(group.get("key") or "") \
                    and not meta_item.get("groupLabel"):
                meta_item["groupLabel"] = group.get("label") or group.get("key") or ""

    # 组色只在多实体组时用于区分并列组；单坐标组不写组色，避免压过阵营色/类型色
    for idx, group in enumerate(groups):
        if len(groups) > 1:
            group["color"] = _GROUP_PALETTE[idx % len(_GROUP_PALETTE)]
        else:
            group["color"] = ""

    # 清理仅在构建期使用的临时键
    for group in groups:
        group.pop("extra", None)

    # 全局字段（未归属实体组）：保留全部注解信息，供页面展示与筛选
    global_fields = [dict(field_metas[column]) for column in global_columns]
    value_labels = {
        column: dict(meta_item.get("values") or {})
        for column, meta_item in field_metas.items()
        if meta_item.get("values")
    }
    geometry = ds_semantic.get("geometry") if isinstance(ds_semantic.get("geometry"), dict) else {}
    view = {
        "datasetId": meta.get("datasetId", ""),
        "datasetName": meta.get("datasetName", ""),
        "tableName": meta.get("tableName", ""),
        "description": meta.get("description", ""),
        "entityKind": str(ds_semantic.get("entityKind") or ""),
        "symbolDefault": str(ds_semantic.get("symbolDefault") or ""),
        "eventTimeColumn": str(ds_semantic.get("eventTimeColumn") or ""),
        "trackGroupKey": list(ds_semantic.get("trackGroupKey") or []),
        "geometry": dict(geometry),
        "coordPairs": list(ds_semantic.get("coordPairs") or []),
        "pathSpec": dict(ds_semantic.get("pathSpec") or {}) if isinstance(
            ds_semantic.get("pathSpec"), dict) else {},
        "valueStyles": dict(ds_semantic.get("valueStyles") or {}) if isinstance(
            ds_semantic.get("valueStyles"), dict) else {},
        "groups": groups,
        "globalFields": global_fields,
        "fields": field_metas,
        "valueLabels": value_labels,
    }
    return view


def resolve_groups(view: Optional[Dict[str, Any]],
                   group_filter: Optional[Any] = None) -> List[Dict[str, Any]]:
    """按组过滤条件选取实体组；group_filter 为空表示全部。"""
    if not isinstance(view, dict):
        return []
    groups = [group for group in (view.get("groups") or []) if isinstance(group, dict)]
    if not groups:
        return []
    if not group_filter:
        return groups
    wanted = {normalize_key(item) for item in group_filter if str(item or "").strip()}
    if not wanted:
        return groups
    selected: List[Dict[str, Any]] = []
    for group in groups:
        keys = {normalize_key(group.get("key"))}
        for alias in group.get("aliases") or []:
            keys.add(normalize_key(alias))
        if keys & wanted:
            selected.append(group)
    return selected


def has_named_groups(view: Optional[Dict[str, Any]]) -> bool:
    """数据集是否具备“多实体组/具名实体组”能力。"""
    groups = [group for group in ((view or {}).get("groups") or []) if isinstance(group, dict)]
    if len(groups) > 1:
        return True
    return any(str(group.get("key") or "").strip() for group in groups)


def build_attrs(view: Optional[Dict[str, Any]], row: Dict[str, Any],
                group_key: str = "") -> List[Dict[str, Any]]:
    """按实体组与全局注解生成要素属性列表（带中文标签/单位/规范值）。

    只返回本行有值的注解字段，避免空属性噪音；坐标字段不进入 attrs（已由几何字段表达）。
    """
    if not isinstance(view, dict) or not isinstance(row, dict):
        return []
    key = normalize_key(group_key)
    selected_group = None
    for group in view.get("groups") or []:
        if isinstance(group, dict) and normalize_key(group.get("key")) == key and key:
            selected_group = group
            break
    candidates: List[Dict[str, Any]] = []
    if selected_group:
        candidates.extend(selected_group.get("attrs") or [])
    candidates.extend(view.get("globalFields") or [])
    attrs: List[Dict[str, Any]] = []
    seen = set()
    for meta in candidates:
        if not isinstance(meta, dict):
            continue
        column = str(meta.get("column") or "")
        if not column or column in seen:
            continue
        seen.add(column)
        if str(meta.get("role") or "") in _COORD_ROLES:
            continue
        value = row.get(column)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        item: Dict[str, Any] = {
            "key": column,
            "label": str(meta.get("label") or column),
            "role": str(meta.get("role") or ""),
            "value": value,
        }
        unit = str(meta.get("unit") or "")
        if unit:
            item["unit"] = unit
        values = meta.get("values") or {}
        if isinstance(values, dict) and values:
            canonical = values.get(str(value))
            if canonical is None:
                canonical = values.get(str(value).strip())
            if canonical is not None and str(canonical) != str(value):
                item["canonicalValue"] = canonical
        radius_kind = str(meta.get("radiusKind") or "")
        if radius_kind:
            item["radiusKind"] = radius_kind
        attrs.append(item)
    return attrs


def compact_view(view: Optional[Dict[str, Any]], max_fields: int = 80) -> Dict[str, Any]:
    """生成供页面数据包下发/提示词阅读的精简语义视图。"""
    if not isinstance(view, dict):
        return {}
    fields = view.get("fields") or {}
    items = list(fields.items())[:max_fields]
    compact = {
        "datasetId": view.get("datasetId", ""),
        "datasetName": view.get("datasetName", ""),
        "description": view.get("description", ""),
        "entityKind": view.get("entityKind", ""),
        "symbolDefault": view.get("symbolDefault", ""),
        "eventTimeColumn": view.get("eventTimeColumn", ""),
        "trackGroupKey": list(view.get("trackGroupKey") or []),
        "geometry": dict(view.get("geometry") or {}),
        "coordPairs": list(view.get("coordPairs") or []),
        "pathSpec": dict(view.get("pathSpec") or {}),
        "valueStyles": dict(view.get("valueStyles") or {}),
        "groups": view.get("groups") or [],
        "globalFields": view.get("globalFields") or [],
        "fields": {k: dict(v) for k, v in items},
        "valueLabels": view.get("valueLabels") or {},
    }
    if len(fields) > max_fields:
        compact["fieldsTruncated"] = f"仅展示前 {max_fields}/{len(fields)} 个字段，完整信息见 rowsSample 与列名"
    return compact
