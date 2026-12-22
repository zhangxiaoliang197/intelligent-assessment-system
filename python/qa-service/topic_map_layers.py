"""专题定制地图图层公共模型。

文件定位：qa-service 专题定制模块的地图卡片多图层数据结构与合并工具层。
作用：
    1. 定义单层地图数据结构（数据、查询定义、配色、刷新状态）；
    2. 兼容旧单层地图板块，自动归一为 layers 数组；
    3. 提供图层追加、增量块构造与多图层合并为地图板块的纯函数，供 topic_api 与 topic_refresh 共用。

说明：
    本模块只做结构归一与合并，不执行 SQL，也不写数据库。
"""
from __future__ import annotations

import copy
import uuid
from typing import Any

# 图层固定配色顺序：内置 12 色，超出后按 HSL 黄金角动态生成，避免少量颜色循环混淆
LAYER_COLORS = [
    "#2563eb", "#10b981", "#f59e0b", "#ef4444", "#8b5cf6", "#06b6d4",
    "#ec4899", "#84cc16", "#f97316", "#14b8a6", "#6366f1", "#eab308",
]


def _hsl_to_hex(hue: float, saturation: float, lightness: float) -> str:
    """把 HSL（h 0~360，s/l 0~1）转换为 #rrggbb 颜色字符串。"""
    h = (hue % 360) / 360.0
    s = max(0.0, min(1.0, saturation))
    l = max(0.0, min(1.0, lightness))

    def _hue_to_rgb(p: float, q: float, t: float) -> float:
        t = t % 1.0
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p

    if s == 0:
        r = g = b = l
    else:
        q = l * (1 + s) if l < 0.5 else l + s - l * s
        p = 2 * l - q
        r = _hue_to_rgb(p, q, h + 1 / 3)
        g = _hue_to_rgb(p, q, h)
        b = _hue_to_rgb(p, q, h - 1 / 3)
    return "#{:02x}{:02x}{:02x}".format(
        int(round(r * 255)), int(round(g * 255)), int(round(b * 255)),
    )


def layer_color(index: int) -> str:
    """按图层序号返回色板颜色，超过内置色板时按黄金角动态生成区分度更高的颜色。"""
    idx = max(0, int(index))
    if idx < len(LAYER_COLORS):
        return LAYER_COLORS[idx]
    hue = (idx * 137.508) % 360.0
    return _hsl_to_hex(hue, 0.65, 0.52)


def make_layer_from_block(block: dict[str, Any], name: str = "") -> dict[str, Any]:
    """从单层地图板块提取一个图层结构。"""
    geo_points = block.get("geoPoints") or []
    return {
        "id": f"lyr_{uuid.uuid4().hex[:8]}",
        "name": name or str(block.get("title") or "图层"),
        "title": str(block.get("title") or ""),
        "source": str(block.get("source") or ""),
        "query": str(block.get("query") or ""),
        "querySpec": block.get("querySpec") if isinstance(block.get("querySpec"), dict) else {},
        "geoPoints": geo_points,
        "routes": block.get("routes") or [],
        "areas": block.get("areas") or [],
        "circles": block.get("circles") or [],
        "truncated": bool(block.get("truncated")),
        "rowCount": int(block.get("rowCount") or len(geo_points) or 0),
        "color": "",
        "refreshedAt": str(block.get("refreshedAt") or ""),
        "refreshError": str(block.get("refreshError") or ""),
        "stale": bool(block.get("stale")),
    }


def normalize_map_block(block: dict[str, Any]) -> dict[str, Any]:
    """确保地图板块具备 layers 数组并重建平铺字段，旧单层地图自动升级为单层结构。"""
    if not isinstance(block, dict) or str(block.get("type") or "") != "map":
        return block
    layers = block.get("layers")
    if not isinstance(layers, list) or not layers:
        layer = make_layer_from_block(block)
        layer["color"] = layer_color(0)
        return combine_map_block(block, [layer])
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(layers):
        if not isinstance(item, dict):
            continue
        layer = dict(item)
        layer.setdefault("id", f"lyr_{uuid.uuid4().hex[:8]}")
        layer.setdefault("name", layer.get("title") or f"图层{idx + 1}")
        layer["color"] = str(layer.get("color") or layer_color(idx))
        normalized.append(layer)
    return combine_map_block(block, normalized)


def slim_map_block(block: dict[str, Any]) -> dict[str, Any]:
    """落库前精简地图板块：只保留图层数据，去掉顶层重复的平铺要素，加载时由归一逻辑重建。"""
    if not isinstance(block, dict) or str(block.get("type") or "") != "map":
        return block
    normalized = normalize_map_block(block)
    slim = {
        key: value
        for key, value in normalized.items()
        if key not in ("geoPoints", "routes", "areas", "circles")
    }
    return slim


def combine_map_block(base: dict[str, Any], layers: list[dict[str, Any]]) -> dict[str, Any]:
    """把多个图层合并为一个地图板块，同时维护兼容旧字段的平铺数据。"""
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(layers or []):
        if not isinstance(item, dict):
            continue
        layer = dict(item)
        layer.setdefault("id", f"lyr_{uuid.uuid4().hex[:8]}")
        layer["color"] = str(layer.get("color") or layer_color(idx))
        normalized.append(layer)

    geo_points: list[dict[str, Any]] = []
    routes: list[dict[str, Any]] = []
    areas: list[dict[str, Any]] = []
    circles: list[dict[str, Any]] = []
    total_rows = 0
    truncated = False
    stale = False
    refresh_error = ""
    refreshed_at = str(base.get("refreshedAt") or "")
    for layer in normalized:
        geo_points.extend(layer.get("geoPoints") or [])
        routes.extend(layer.get("routes") or [])
        areas.extend(layer.get("areas") or [])
        circles.extend(layer.get("circles") or [])
        total_rows += int(layer.get("rowCount") or len(layer.get("geoPoints") or []) or 0)
        truncated = truncated or bool(layer.get("truncated"))
        stale = stale or bool(layer.get("stale"))
        layer_error = str(layer.get("refreshError") or "")
        if layer_error and not refresh_error:
            refresh_error = layer_error
        if layer.get("refreshedAt"):
            refreshed_at = str(layer.get("refreshedAt")) or refreshed_at

    merged = {
        **base,
        "type": "map",
        "template": "map",
        "layers": normalized,
        "geoPoints": geo_points,
        "routes": routes,
        "areas": areas,
        "circles": circles,
        "rowCount": total_rows,
        "truncated": truncated,
        "stale": stale,
        "refreshError": refresh_error,
        "refreshedAt": refreshed_at,
    }
    if not refresh_error:
        merged.pop("refreshError", None)
    # 首层查询定义作为卡片主 querySpec，兼容旧下钻与刷新入口
    if normalized and isinstance(normalized[0].get("querySpec"), dict):
        merged["querySpec"] = normalized[0]["querySpec"]
    return merged


def append_layer_to_map(block: dict[str, Any], layer: dict[str, Any]) -> dict[str, Any]:
    """在已有地图板块上追加一个图层并返回合并后的地图板块。"""
    normalized = normalize_map_block(block)
    layers = list(normalized.get("layers") or [])
    new_layer = dict(layer or {})
    new_layer.setdefault("id", f"lyr_{uuid.uuid4().hex[:8]}")
    new_layer["color"] = str(new_layer.get("color") or layer_color(len(layers)))
    layers.append(new_layer)
    return combine_map_block(normalized, layers)


def replace_layer_in_map(
    block: dict[str, Any],
    layer_id: str,
    new_layer: dict[str, Any],
) -> dict[str, Any]:
    """原地替换地图板块中的指定图层，保留原图层 id 与配色，其他图层保持不变。"""
    normalized = normalize_map_block(block)
    layers = [dict(item) for item in (normalized.get("layers") or []) if isinstance(item, dict)]
    if not layers:
        return append_layer_to_map(normalized, new_layer)
    target_idx = next(
        (idx for idx, item in enumerate(layers) if str(item.get("id") or "") == str(layer_id or "")),
        len(layers) - 1,
    )
    old_layer = layers[target_idx]
    replaced = dict(new_layer or {})
    replaced["id"] = str(old_layer.get("id") or replaced.get("id") or "")
    replaced["color"] = str(old_layer.get("color") or replaced.get("color") or layer_color(target_idx))
    layers[target_idx] = replaced
    return combine_map_block(normalized, layers)


def make_map_layer_update_delta(
    target_block_id: str,
    layer_id: str,
    layer: dict[str, Any],
    title: str = "",
) -> dict[str, Any]:
    """构造写入助手消息 metadata 的地图图层更新增量块（替换目标图层，不新增图层）。"""
    return {
        "id": f"blk_layer_{uuid.uuid4().hex[:8]}",
        "type": "map_layer_update",
        "targetBlockId": str(target_block_id or ""),
        "layerId": str(layer_id or ""),
        "title": title or str(layer.get("title") or layer.get("name") or "地图图层"),
        "layer": layer,
        "truncated": bool(layer.get("truncated")),
        "rowCount": int(layer.get("rowCount") or 0),
    }


def make_map_layer_delta(
    target_block_id: str,
    layer: dict[str, Any],
    title: str = "",
) -> dict[str, Any]:
    """构造写入助手消息 metadata 的地图图层增量块（只含本层数据）。"""
    return {
        "id": f"blk_layer_{uuid.uuid4().hex[:8]}",
        "type": "map_layer",
        "targetBlockId": str(target_block_id or ""),
        "title": title or str(layer.get("title") or layer.get("name") or "地图图层"),
        "layer": layer,
        "truncated": bool(layer.get("truncated")),
        "rowCount": int(layer.get("rowCount") or 0),
    }


def find_layer_by_id(block: dict[str, Any], layer_id: str = "") -> tuple[int, dict[str, Any] | None]:
    """在地图板块中按图层 id 查找图层，未指定或不存在时回落到最后一层。"""
    normalized = normalize_map_block(block)
    layers = [item for item in (normalized.get("layers") or []) if isinstance(item, dict)]
    if not layers:
        return -1, None
    target = str(layer_id or "").strip()
    if target:
        for idx, item in enumerate(layers):
            if str(item.get("id") or "") == target:
                return idx, item
    return len(layers) - 1, layers[-1]


def layer_as_revision_block(
    map_block: dict[str, Any],
    layer_id: str = "",
    layer: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """把目标图层包装成仅供修订链路使用的伪板块，确保 SQL 重算以该层自身为基线。

    伪板块沿用地图块 id，但 title/querySpec/geoFields/要素数据全部取目标图层，
    避免合并地图块顶层 querySpec 恒为首层导致修改其他图层时基线错误。
    """
    normalized = normalize_map_block(map_block)
    _, target = (None, layer) if isinstance(layer, dict) else find_layer_by_id(normalized, layer_id)
    if not isinstance(target, dict):
        return None
    pseudo = copy.deepcopy(target)
    pseudo["id"] = str(normalized.get("id") or "")
    pseudo["type"] = "map"
    pseudo["template"] = "map"
    pseudo["title"] = str(target.get("name") or target.get("title") or "地图图层")
    pseudo["querySpec"] = copy.deepcopy(target.get("querySpec") or {})
    pseudo["query"] = str(target.get("query") or "")
    pseudo["source"] = str(target.get("source") or "")
    return pseudo


def map_block_from_layer(layer: dict[str, Any], block_id: str = "", title: str = "") -> dict[str, Any]:
    """在目标地图卡片不存在时，把图层提升为新的地图板块，避免图层数据丢失。"""
    normalized_layer = dict(layer or {})
    normalized_layer.setdefault("id", f"lyr_{uuid.uuid4().hex[:8]}")
    normalized_layer["color"] = str(normalized_layer.get("color") or layer_color(0))
    base = {
        "id": block_id or f"blk_{uuid.uuid4().hex[:8]}",
        "type": "map",
        "template": "map",
        "title": title or str(normalized_layer.get("title") or normalized_layer.get("name") or "地图"),
        "source": str(normalized_layer.get("source") or ""),
        "query": str(normalized_layer.get("query") or ""),
        "hint": "",
        "refreshedAt": str(normalized_layer.get("refreshedAt") or ""),
    }
    return combine_map_block(base, [normalized_layer])
