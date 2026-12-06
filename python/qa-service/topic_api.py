"""专题定制接口。

用户通过对话"点单式"生成可视化分析界面：说一句"展示 XX 的 XX 图"，系统
解析意图 → 查询数据 → 生成一个板块；多个板块累积成一个专题，可保存并单独访问。

数据来源包括：指标计算（airpower_metrics）、数据库查询、MCP 工具；本模块先
落地确定性的指标计算 + 地图态势，SQL / MCP 作为板块数据源预留扩展。
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from airpower_metrics import load_rows, compute_side

TOPIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "topics")

router = APIRouter(prefix="/topic", tags=["专题定制"])

# 板块类型关键词（规则化解析，LLM 未配置时兜底）
TYPE_KEYWORDS = [
    ("map", ["地图", "态势", "分布", "位置", "区域"]),
    ("line", ["折线", "趋势", "变化", "走势"]),
    ("pie", ["饼", "占比", "构成", "比例"]),
    ("bar", ["柱", "条形", "对比", "排名", "比较"]),
    ("metric", ["指数", "数值", "多少", "得分"]),
    ("table", ["表", "明细", "列表", "清单"]),
]

# 指标 key 关键词（规则化识别）
METRIC_KEYWORDS = [
    ("index", ["制空权", "指数"]),
    ("ready_rate", ["战备完好", "完好率", "可用率"]),
    ("mission_success", ["任务完成", "完成率", "成功率"]),
    ("sorties", ["出动", "架次"]),
    ("radar_hours", ["雷达", "保障时长"]),
]

METRIC_NAMES = {
    "index": "制空权指数",
    "ready_rate": "战备完好率",
    "mission_success": "任务完成率",
    "sorties": "出动架次",
    "radar_hours": "雷达保障时长",
}

METRIC_UNITS = {
    "index": "分",
    "ready_rate": "%",
    "mission_success": "%",
    "sorties": "架次",
    "radar_hours": "小时/日",
}

_SIDE_LABELS = {"red": "红方", "blue": "蓝方"}


def _ensure_dir() -> None:
    os.makedirs(TOPIC_DIR, exist_ok=True)


def _detect_type(query: str) -> str:
    for block_type, keywords in TYPE_KEYWORDS:
        if any(kw in query for kw in keywords):
            return block_type
    return "table"


def _detect_metric(query: str) -> str:
    for metric_key, keywords in METRIC_KEYWORDS:
        if any(kw in query for kw in keywords):
            return metric_key
    return "ready_rate"


def _detect_side(query: str) -> str:
    if "蓝方" in query or "敌方" in query:
        return "blue"
    return "red"


def _by_base_rows(rows: list[dict], side: str, metric_key: str) -> list[dict[str, Any]]:
    """按基地聚合某个基础指标，返回 [{基地, 指标, 数值}]。"""
    column = {
        "ready_rate": "ready_rate",
        "mission_success": "mission_success_rate",
        "sorties": "sorties",
        "radar_hours": "radar_hours",
    }.get(metric_key)
    if not column:
        return []
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("side") != side:
            continue
        base = str(row.get("airbase") or "未知基地")
        groups.setdefault(base, []).append(row)
    result: list[dict[str, Any]] = []
    for base, subset in groups.items():
        if column == "sorties":
            value = sum(float(row.get(column) or 0) for row in subset)
        else:
            vals = [float(row[column]) for row in subset if row.get(column) is not None]
            value = round(sum(vals) / len(vals), 2) if vals else 0.0
        if column in ("ready_rate", "mission_success"):
            value = round(value * 100, 2)
        result.append({"基地": base, "数值": value})
    result.sort(key=lambda item: item["数值"], reverse=True)
    return result


def _index_block(rows: list[dict], side: str, block_type: str) -> dict[str, Any]:
    """制空权指数板块：红蓝对比。"""
    red = compute_side(rows, "red", "v1.2")
    blue = compute_side(rows, "blue", "v1.2")
    own, enemy = (red, blue) if side == "red" else (blue, red)
    if block_type in ("metric", "table"):
        return {
            "type": "metric",
            "title": f"{METRIC_NAMES['index']}（{_SIDE_LABELS[side]}）",
            "value": own["index"],
            "unit": METRIC_UNITS["index"],
            "extra": f"{_SIDE_LABELS['red' if side == 'blue' else 'blue']} {enemy['index']} 分",
        }
    return {
        "type": block_type,
        "title": f"红蓝双方{METRIC_NAMES['index']}对比",
        "columns": ["阵营", "数值"],
        "rows": [
            {"阵营": "红方", "数值": red["index"]},
            {"阵营": "蓝方", "数值": blue["index"]},
        ],
        "config": {"xField": "阵营", "yField": "数值", "unit": METRIC_UNITS["index"]},
    }


def _metric_block(rows: list[dict], side: str, metric_key: str, block_type: str) -> dict[str, Any]:
    """基础指标板块：按基地聚合。"""
    data = _by_base_rows(rows, side, metric_key)
    if not data:
        return {"type": "text", "title": "暂无数据", "text": "该指标暂无可用数据"}
    name = METRIC_NAMES[metric_key]
    unit = METRIC_UNITS[metric_key]
    if block_type == "metric" and len(data) == 1:
        return {"type": "metric", "title": name, "value": data[0]["数值"], "unit": unit}
    columns = ["基地", "数值"]
    return {
        "type": block_type,
        "title": f"{_SIDE_LABELS[side]}各基地{name}",
        "columns": columns,
        "rows": data,
        "config": {"xField": "基地", "yField": "数值", "unit": unit},
    }


def _build_block(query: str) -> dict[str, Any]:
    """根据用户指令生成一个板块。"""
    block_type = _detect_type(query)
    side = _detect_side(query)
    metric_key = _detect_metric(query)
    rows = load_rows()

    if block_type == "map":
        # 地图态势：第一版返回占位提示，地理数据来源由数据源坐标字段决定
        return {
            "type": "map",
            "title": f"{_SIDE_LABELS[side]}态势分布",
            "geoPoints": [],
            "routes": [],
            "areas": [],
            "hint": "地图态势需要数据源包含经纬度字段，当前未绑定地理数据",
        }

    if metric_key == "index":
        return _index_block(rows, side, block_type)
    return _metric_block(rows, side, metric_key, block_type)


class TopicGenerateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    query: str = Field(min_length=2, max_length=500)
    title: str = Field(default="", max_length=200)


class TopicSaveRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str = Field(default="", max_length=64)
    title: str = Field(default="未命名专题", max_length=200)
    blocks: list[dict] = Field(default_factory=list)


def _read_topic(topic_id: str) -> dict | None:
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


@router.post("/generate")
async def generate_block(payload: TopicGenerateRequest, request: Request):
    """根据用户指令生成一个可视化板块。"""
    block = _build_block(payload.query)
    block["id"] = f"blk_{uuid.uuid4().hex[:8]}"
    block["query"] = payload.query
    return {"success": True, "block": block}


@router.post("/save")
async def save_topic(payload: TopicSaveRequest, request: Request):
    """保存专题（板块配置 + 数据快照），支持按 id 更新已有专题。"""
    _ensure_dir()
    now = datetime.now().isoformat(timespec="seconds")
    if payload.id:
        topic_id = payload.id
        existing = _read_topic(topic_id)
        created_at = existing.get("createdAt", now) if existing else now
    else:
        topic_id = f"tpc_{uuid.uuid4().hex[:12]}"
        created_at = now
    document = {
        "id": topic_id,
        "title": payload.title,
        "blocks": payload.blocks,
        "createdAt": created_at,
        "updatedAt": now,
    }
    _atomic_write(os.path.join(TOPIC_DIR, f"{topic_id}.json"), document)
    return {"success": True, "id": topic_id, "title": payload.title}


@router.get("/list")
async def list_topics():
    """专题列表。"""
    _ensure_dir()
    items: list[dict] = []
    for name in sorted(os.listdir(TOPIC_DIR)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(TOPIC_DIR, name), encoding="utf-8") as fh:
                doc = json.load(fh)
            items.append({"id": doc.get("id"), "title": doc.get("title"),
                          "blockCount": len(doc.get("blocks", [])),
                          "createdAt": doc.get("createdAt"),
                          "updatedAt": doc.get("updatedAt")})
        except Exception:
            continue
    items.sort(key=lambda item: item.get("updatedAt") or item.get("createdAt") or "", reverse=True)
    return {"success": True, "total": len(items), "topics": items}


@router.get("/{topic_id}")
async def get_topic(topic_id: str):
    """读取专题详情。"""
    _ensure_dir()
    document = _read_topic(topic_id)
    if document is None:
        raise HTTPException(status_code=404, detail="专题不存在")
    return {"success": True, "data": document}


@router.delete("/{topic_id}")
async def delete_topic(topic_id: str):
    """删除专题。"""
    _ensure_dir()
    path = os.path.join(TOPIC_DIR, f"{topic_id}.json")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="专题不存在")
    os.remove(path)
    return {"success": True, "message": "专题已删除"}
