"""数据包元信息：运行时数据包需要与页面写作契约对齐的派生字段。

页面写作提示词（prompts.RUNTIME_API_GUIDE）声明了 ``data.mapAvailable``，
业务页面的地图区块会以它为开关。若运行时数据包缺少该字段，模型生成的
``if (data.mapAvailable) { SitMap.render(...) }`` 永远不会执行，表现为
「勾选时标记地图可用、页面地图却是空白」。本模块统一计算该字段，
生成与读取历史页面时都保证数据包带有它。
"""
from typing import Any, Dict, Iterable, List

_GEO_KEYS = ("tracks", "points", "units", "circles")

# 可下发给前端筛选条的维度（与 researcher.filterColumns 的键一致）
_DIMENSION_KINDS = ("faction", "category", "status")
# 单个维度下发的最大去重值个数（前端浮层空间有限，多值反而不可用）
_MAX_FILTER_VALUES = 20


def has_geo_features(geo: Any) -> bool:
    """geoFeatures 是否包含可上图要素（缺字段或空数组均视为无）。"""
    if not isinstance(geo, dict):
        return False
    return any(isinstance(geo.get(key), list) and bool(geo.get(key)) for key in _GEO_KEYS)


def map_available(entries: Iterable[Dict[str, Any]]) -> bool:
    """数据包内是否存在任一可渲染的地理要素。"""
    return any(
        has_geo_features(entry.get("geoFeatures"))
        for entry in entries
        if isinstance(entry, dict)
    )


def build_filter_dimensions(datasets: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """汇总前端筛选维度：每类（阵营/分类/状态）最多一个维度。

    取值来自本页结果行的真实取值（去重、保持出现顺序、最多 20 个）；
    只有至少 2 个取值时才下发 —— 单一取值没有筛选意义，只会占满浮层。
    注解配置了值映射时同时下发 ``labels``（展示用规范值），``values`` 仍是原始值（过滤用）。
    """
    picked: Dict[str, Dict[str, Any]] = {}
    for ds in datasets:
        columns = ds.get("filterColumns") or {}
        if not isinstance(columns, dict):
            continue
        rows = [r for r in (ds.get("rows") or []) if isinstance(r, dict)]
        label_sources = ds.get("filterValueLabels") or {}
        for kind in _DIMENSION_KINDS:
            if kind in picked:
                continue
            names = columns.get(kind) or []
            column = str(names[0]) if names else ""
            if not column:
                continue
            values: List[str] = []
            for row in rows:
                if column not in row:
                    continue
                raw = row.get(column)
                if raw is None:
                    continue
                text = str(raw).strip()
                if text and text not in values:
                    values.append(text)
                if len(values) >= _MAX_FILTER_VALUES:
                    break
            if len(values) < 2:
                continue
            item: Dict[str, Any] = {"column": column, "kind": kind, "values": values}
            labels = (label_sources or {}).get(column) or {}
            if isinstance(labels, dict) and labels:
                item["labels"] = [str(labels.get(v, v)) for v in values]
            picked[kind] = item
    return [picked[kind] for kind in _DIMENSION_KINDS if kind in picked]


def apply_bundle_meta(bundle: Dict[str, Any]) -> Dict[str, Any]:
    """就地补齐数据包的派生字段，返回同一个数据包便于链式使用。"""
    if not isinstance(bundle, dict):
        return bundle
    datasets: List[Dict[str, Any]] = [
        ds for ds in (bundle.get("datasets") or []) if isinstance(ds, dict)
    ]
    bundle["mapAvailable"] = map_available(datasets)
    dimensions = build_filter_dimensions(datasets)
    if dimensions:
        bundle["filterDimensions"] = dimensions
    else:
        # 历史页面/无维度数据时不保留空数组：前端以"字段是否存在"作为新旧逻辑开关
        bundle.pop("filterDimensions", None)
    return bundle
