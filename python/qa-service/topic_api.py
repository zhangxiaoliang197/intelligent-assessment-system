"""专题定制接口（对话式）。

流水线：
    用户提问 → 解析指标意图 → 取指标结果 → 按结果形态选择可视化模板 → 渲染板块

模板选择规则（结果决定模板，而不是关键词硬编码）：
    结果带地理坐标（点位/航线/圆形区域） → map（地图态势）
    结果是分类计数（如跑道状态）         → pie
    结果按日期展开                       → line
    结果只有一个数值                     → metric（指标卡）
    其它                                 → bar（柱状），可显式指定 table

意图解析：优先调用管理后台配置的大模型，未配置或解析失败时回退关键词规则；
规则也认不出时返回「澄清」板块，不再默认给某个指标。

会话：复用 admin-service 的聊天会话表（type='topic'），数据落在 MySQL。
"""
from __future__ import annotations

import re

import csv
import json
import os
import re
import statistics
import time
import urllib.request
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

import chat_client
from airpower_metrics import compute_side, load_rows

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOPIC_DIR = os.path.join(BASE_DIR, "data", "topics")
DATA_DIR = os.path.join(BASE_DIR, "data", "demo_airpower")
SESSION_TYPE = "topic"

router = APIRouter(prefix="/topic", tags=["专题定制"])

_SIDE_LABELS = {"red": "红方", "blue": "蓝方", "both": "红蓝双方"}
_FACTION_COLORS = {"红方": "#ef4444", "蓝方": "#2563eb"}

# ─────────────────────────── 指标注册表 ───────────────────────────
# kind = numeric：可聚合的数值指标；kind = geo：本身带坐标的态势指标
METRICS: dict[str, dict[str, Any]] = {
    "index": {
        "name": "制空权指数", "unit": "分", "kind": "numeric", "agg": "index", "column": None,
        "keywords": ["制空权", "制空", "空权指数", "综合指数"],
    },
    "ready_rate": {
        "name": "战备完好率", "unit": "%", "kind": "numeric", "agg": "avg_pct", "column": "ready_rate",
        "keywords": ["战备完好", "完好率", "可用率", "完备率"],
    },
    "mission_success": {
        "name": "任务完成率", "unit": "%", "kind": "numeric", "agg": "avg_pct", "column": "mission_success_rate",
        "keywords": ["任务完成", "完成率", "成功率"],
    },
    "sorties": {
        "name": "出动架次", "unit": "架次", "kind": "numeric", "agg": "sum", "column": "sorties",
        "keywords": ["出动", "架次", "出击"],
    },
    "radar_hours": {
        "name": "雷达保障时长", "unit": "小时/日", "kind": "numeric", "agg": "avg", "column": "radar_hours",
        "keywords": ["雷达保障", "保障时长", "雷达"],
    },
    "losses": {
        "name": "战损数", "unit": "架", "kind": "numeric", "agg": "sum", "column": "losses",
        "keywords": ["战损", "损失", "被击落", "损伤"],
    },
    "fuel_days": {
        "name": "油料保障天数", "unit": "天", "kind": "numeric", "agg": "avg", "column": "fuel_days",
        "keywords": ["油料", "燃油", "补给天数"],
    },
    "runway": {
        "name": "跑道状态", "unit": "个", "kind": "status", "agg": "status", "column": "runway_status",
        "keywords": ["跑道", "起降条件", "跑道状态"],
    },
    # ── 带坐标的态势指标 ──
    "tracks": {
        "name": "兵力航迹", "kind": "geo", "layer": "tracks",
        "keywords": ["航迹", "轨迹", "航线", "飞行", "巡逻", "态势"],
    },
    "events": {
        "name": "侦察打击事件", "kind": "geo", "layer": "events",
        "keywords": ["事件分布", "事件位置", "侦察打击事件"],
    },
    "recon_events": {
        "name": "侦察事件", "kind": "geo", "layer": "events", "kind_filter": "侦察",
        "keywords": ["侦察事件", "侦察发现", "侦察位置", "侦察分布", "侦察"],
    },
    "strike_events": {
        "name": "打击事件", "kind": "geo", "layer": "events", "kind_filter": "打击",
        "keywords": ["打击事件", "打击位置", "打击分布", "突击事件", "打击"],
    },
    "targets": {
        "name": "目标分布", "kind": "geo", "layer": "targets",
        "keywords": ["目标", "雷达站", "指挥所", "阵地"],
    },
    "threats": {
        "name": "威胁源", "kind": "geo", "layer": "threats",
        "keywords": ["威胁", "防空", "火力", "导弹阵地"],
    },
    "bases": {
        "name": "兵力驻地", "kind": "geo", "layer": "bases",
        "keywords": ["驻地", "部署", "兵力分布", "机场分布", "基地分布"],
    },
    "ship_strikes": {
        "name": "舰船被打击", "kind": "geo", "layer": "ship_strikes",
        "keywords": ["舰船被打击", "舰船遭打击", "舰船毁伤", "舰艇被打击", "舰船损失", "舰船战损"],
    },
    "ships": {
        "name": "舰船态势", "kind": "geo", "layer": "ships",
        "keywords": ["舰船态势", "舰艇态势", "舰船分布", "舰船位置", "舰艇分布", "军舰分布", "舰船"],
    },
    "radar_strikes": {
        "name": "雷达被打击", "kind": "geo", "layer": "radar_strikes",
        "keywords": ["雷达被打击", "雷达遭打击", "雷达毁伤", "雷达损毁", "雷达战损"],
    },
    "radars": {
        "name": "雷达态势", "kind": "geo", "layer": "radars",
        "keywords": ["雷达态势", "雷达分布", "雷达部署", "雷达位置", "雷达站分布",
                     "雷达覆盖", "覆盖范围", "探测范围", "雷达侦察范围", "雷达"],
    },
    # ── 数量类指标（按机型/舰种/雷达类型计数，来自快照）──
    "aircraft_count": {
        "name": "飞机数量", "kind": "count", "csv": "map_aircraft.csv",
        "count_field": "type_name", "label": "机型", "unit": "架",
        "keywords": ["飞机数量", "各类飞机", "各型飞机", "飞机总数", "机队规模", "多少架飞机"],
    },
    "ship_count": {
        "name": "舰船数量", "kind": "count", "csv": "map_ships.csv",
        "count_field": "ship_type", "label": "舰种", "unit": "艘",
        "keywords": ["舰船数量", "各类舰船", "各型舰船", "舰艇数量", "舰船总数",
                     "多少艘", "几艘船", "多少艘船", "船有几艘", "各有几艘", "谁舰种更全",
                     "编成规模", "水面舰艇数量", "舰艇编成", "水面舰艇编成"],
    },
    "radar_count": {
        "name": "雷达数量", "kind": "count", "csv": "map_radars.csv",
        "count_field": "radar_type", "label": "雷达类型", "unit": "部",
        "keywords": ["雷达数量", "各类雷达", "各型雷达", "雷达总数", "多少部雷达",
                     "雷达部署数量", "雷达部署", "雷达编成"],
    },
    # ── 弹药消耗：按武器类型统计打击次数 ──
    "ammo_consumption": {
        "name": "弹药消耗", "kind": "count", "csv": "map_events.csv",
        "count_field": "weapon_type", "label": "弹药类型", "unit": "枚",
        "filter": {"field": "kind", "value": "打击"},
        "keywords": ["弹药消耗", "弹药数", "消耗弹药", "投放弹药", "弹药使用",
                     "投了多少弹药", "投弹", "用弹量", "弹药"],
    },
    # ── 舰船战损数量：按毁伤等级统计 ──
    "ship_strike_count": {
        "name": "舰船战损数量", "kind": "count", "csv": "map_ship_strikes.csv",
        "count_field": "damage_level", "label": "毁伤等级", "unit": "起",
        "default_template": "pie",
        "keywords": ["舰船战损数量", "舰船战损数", "舰船毁伤数量", "舰船被打击数量",
                     "舰船损失数量", "舰船战损", "舰船被打成", "舰船受伤", "舰船毁伤等级",
                     "水面舰艇战损", "舰艇战损", "舰艇毁伤情况"],
    },
    # ── 明细列表类 ──
    "strike_list": {
        "name": "打击事件详情", "kind": "list", "csv": "map_events.csv",
        "filter": {"field": "kind", "value": "打击"},
        "columns": [("时间", "event_time"), ("打击机", "aircraft_name"),
                    ("目标", "target_name"), ("武器", "weapon_type"), ("结果", "hit_result")],
        "keywords": ["打击事件详情", "打击事件列表", "打击记录", "打击明细", "打击事件明细",
                     "打击行动明细", "打击行动详情", "打击效果明细"],
    },
    "ship_strike_list": {
        "name": "对舰船打击事件详情", "kind": "list", "csv": "map_ship_strikes.csv",
        "columns": [("时间", "event_time"), ("舰船", "ship_name"), ("属方", "faction"),
                    ("武器", "weapon_type"), ("攻击方", "attacker"), ("毁伤", "damage_level")],
        "keywords": ["对舰船打击事件", "舰船打击事件详情", "舰船被打击详情",
                     "舰船被打击列表", "舰船打击明细", "舰船战损明细",
                     "舰船被谁打", "对舰打击详情", "被谁打得最狠",
                     "遭袭事件", "遭袭明细", "被袭事件", "舰艇遭袭"],
    },
    # ── 飞机毁伤等级分布（严重/中等/轻伤）──
    "damage_severity": {
        "name": "飞机毁伤等级", "kind": "count", "csv": "map_battle_damage.csv",
        "count_field": "severity", "label": "毁伤等级", "unit": "架",
        "default_template": "pie",
        "keywords": ["被打掉", "被打伤", "毁伤程度", "飞机毁伤等级", "战损等级",
                     "重伤轻伤", "毁伤分布"],
    },
    # ── 未命中/未摧毁的打击明细 ──
    "strike_miss_list": {
        "name": "未命中打击明细", "kind": "list", "csv": "map_events.csv",
        "filter": {"field": "kind", "value": "打击"},
        "row_filter": {"field": "hit_result", "values": ["未命中"]},
        "columns": [("时间", "event_time"), ("打击机", "aircraft_name"),
                    ("目标", "target_name"), ("武器", "weapon_type"), ("结果", "hit_result")],
        "keywords": ["没打中", "未命中", "脱靶", "没打掉", "打击失败", "未摧毁"],
    },
    # ── 当前在空飞机数（单值）──
    "airborne_now": {
        "name": "当前在空飞机数", "kind": "stat", "csv": "map_tracks.csv",
        "stat": "latest_distinct", "count_field": "aircraft_id", "time_field": "record_time",
        "unit": "架",
        "keywords": ["当前在空", "在空飞机数", "现在多少架在空", "当前空中飞机",
                     "在空数量", "空中飞机数", "在天上飞", "还在飞", "空中还有几架"],
    },
}

DIMENSIONS: dict[str, dict[str, str]] = {
    "base": {"name": "基地", "column": "airbase", "label": "基地"},
    "type": {"name": "机型", "column": "aircraft_type", "label": "机型"},
    "date": {"name": "日期", "column": "date", "label": "日期"},
}

# ─────────────────────────── 数据字典（供指标生成使用） ───────────────────────────
# 只有这里列出的字段才能被生成出来的指标引用，避免模型编字段
DATA_DICTIONARY: dict[str, dict[str, str]] = {
    "sorties": {"label": "出动架次", "type": "number"},
    "mission_success_rate": {"label": "任务完成率", "type": "number"},
    "ready_rate": {"label": "战备完好率", "type": "number"},
    "losses": {"label": "战损数", "type": "number"},
    "radar_hours": {"label": "雷达保障时长", "type": "number"},
    "fuel_days": {"label": "油料保障天数", "type": "number"},
    "runway_status": {"label": "跑道状态", "type": "category"},
}

ALLOWED_AGGS = {"sum", "avg", "max", "min", "count", "std", "median", "ratio"}

DYNAMIC_FILE = os.path.join(DATA_DIR, "dynamic_indicators.json")

# 运行时动态指标：key -> spec（启动时从文件加载，生成后立即持久化）
_DYNAMIC: dict[str, dict[str, Any]] = {}


def _load_dynamic() -> None:
    global _DYNAMIC
    try:
        with open(DYNAMIC_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            _DYNAMIC = {k: v for k, v in data.items() if isinstance(v, dict)}
    except Exception:
        _DYNAMIC = {}


def _save_dynamic() -> None:
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = f"{DYNAMIC_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(_DYNAMIC, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, DYNAMIC_FILE)
    except Exception:
        pass


def _metric_spec(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    return METRICS.get(key) or _DYNAMIC.get(key)


def _match_dynamic(query: str) -> str | None:
    q = query.lower()
    for key, spec in _DYNAMIC.items():
        if any(str(w).lower() in q for w in spec.get("keywords", [])):
            return key
    return None


_INDICATOR_SYSTEM = """你是指标定义生成器。系统预置指标里没有用户要的指标，请基于数据字典生成一个可执行定义。
只输出 JSON，字段：
{
  "name": "指标中文名（<=12字）",
  "unit": "单位（如 架次/%/天/架）",
  "agg": "sum|avg|max|min|count|std|median|ratio",
  "field": "字段名（agg 不是 ratio 时必填）",
  "numerator": "分子字段（ratio 时必填）",
  "denominator": "分母字段（ratio 时必填）",
  "scale": 1 或 100,
  "keywords": ["能命中该指标的中文关键词", "..."]
}
数据字典（只能引用下列字段）：
sorties=出动架次(number) mission_success_rate=任务完成率(0-1)
ready_rate=战备完好率(0-1) losses=战损数(number) radar_hours=雷达保障时长(number)
fuel_days=油料保障天数(number) runway_status=跑道状态(category，只能 count)
分组维度：airbase=基地 aircraft_type=机型 date=日期
规则：
1. 只能用数据字典里的字段；
2. 比率类（如"战损率"=战损/架次）用 agg="ratio" + numerator/denominator，scale=100 表示百分比；
3. 与评估数据无关的问题，输出 {"unsupported": true}。"""


def _llm_generate_indicator(query: str) -> dict[str, Any] | None:
    """让模型生成一个新的指标定义；校验通过后注册并返回 key。"""
    cfg = _llm_config()
    if not cfg:
        return None

    body = {
        "model": cfg["model"],
        "temperature": 0.1,
        "max_tokens": 400,
        "messages": [
            {"role": "system", "content": _INDICATOR_SYSTEM},
            {"role": "user", "content": query},
        ],
    }
    payload = _post_llm(cfg, body, timeout=25)
    if payload is None:
        return None
    text = payload["choices"][0]["message"]["content"]
    text = re.sub(r"^```(?:json)?|```$", "", str(text).strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("unsupported"):
        return None

    agg = str(data.get("agg") or "").strip()
    if agg not in ALLOWED_AGGS:
        return None
    name = str(data.get("name") or "").strip()[:12]
    if not name:
        return None

    spec: dict[str, Any] = {
        "name": name,
        "unit": str(data.get("unit") or "").strip()[:10],
        "kind": "numeric",
        "agg": agg,
        "dynamic": True,
    }
    if agg == "ratio":
        num, den = str(data.get("numerator") or ""), str(data.get("denominator") or "")
        if num not in DATA_DICTIONARY or den not in DATA_DICTIONARY:
            return None
        spec.update({"numerator": num, "denominator": den,
                     "scale": 100.0 if data.get("scale") in (100, "100", 100.0) else 1.0})
    else:
        field = str(data.get("field") or "")
        if field not in DATA_DICTIONARY:
            return None
        if agg != "count" and DATA_DICTIONARY[field]["type"] != "number":
            return None
        spec["field"] = field

    keywords = [str(k).strip() for k in (data.get("keywords") or []) if str(k).strip()][:8]
    if name not in keywords:
        keywords.insert(0, name)
    spec["keywords"] = keywords

    key = f"dyn_{abs(hash(name + agg + str(spec.get('field') or spec.get('numerator')))) % 10**8:08d}"
    _DYNAMIC[key] = spec
    _save_dynamic()
    return key


DIM_KEYWORDS: list[tuple[str, list[str]]] = [
    ("type", ["机型", "机种", "型号", "j-20", "j-16", "j-10", "f-35", "f-16", "按飞机"]),
    ("date", ["日期", "每天", "每日", "逐日", "趋势", "走势", "变化", "时间"]),
    ("base", ["基地", "机场", "各场站"]),
]

CHART_KEYWORDS: list[tuple[str, list[str]]] = [
    ("map", ["地图", "态势图", "上图"]),
    ("pie", ["饼", "占比", "构成", "比例"]),
    ("line", ["折线", "趋势", "走势", "变化"]),
    ("table", ["表", "明细", "清单", "列表"]),
    ("bar", ["柱", "条形", "对比", "排名"]),
    ("metric", ["指数", "数值", "多少", "得分"]),
]

TEMPLATES = {"map", "bar", "line", "pie", "table", "metric"}

# ─────────────────────────── 地图数据 ───────────────────────────

_LAYER_TITLES = {
    "tracks": "航迹态势",
    "events": "事件位置分布",
    "targets": "目标分布",
    "threats": "威胁源分布",
    "bases": "兵力驻地分布",
    "ships": "舰船态势分布",
    "ship_strikes": "舰船被打击位置",
    "radars": "雷达态势分布",
    "radar_strikes": "雷达被打击位置",
}

_cache: dict[str, tuple[float, list[dict[str, str]]]] = {}


def _load_csv(name: str) -> list[dict[str, str]]:
    """读取 data/demo_airpower 下的地图数据快照（带 mtime 缓存）。"""
    path = os.path.join(DATA_DIR, name)
    if not os.path.exists(path):
        return []
    mtime = os.path.getmtime(path)
    cached = _cache.get(name)
    if cached and cached[0] == mtime:
        return cached[1]
    rows: list[dict[str, str]] = []
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except Exception:
        rows = []
    _cache[name] = (mtime, rows)
    return rows


def _f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _point(name: str, lng: float, lat: float, props: dict[str, Any] | None = None,
           route_name: str = "") -> dict[str, Any]:
    point: dict[str, Any] = {
        "name": name,
        "lng": round(lng, 6),
        "lat": round(lat, 6),
        "raw": f"{name} ({lng:.4f}, {lat:.4f})",
        "props": props or {},
    }
    if props:
        point["propLabels"] = {k: k for k in props}
    if route_name:
        point["routeName"] = route_name
    return point


def _faction_key(value: str) -> str:
    """把红方/蓝方/red/blue 统一成 red/blue，避免 CSV 英文阵营与中文阵营对不上。"""
    text = str(value or "").strip().lower()
    if text in ("red", "红方", "红", "我方", "己方"):
        return "red"
    if text in ("blue", "蓝方", "蓝", "敌方", "对方"):
        return "blue"
    return text


def _match_side(faction: str, side: str) -> bool:
    return side == "both" or _faction_key(faction) == side


_coords_cache: dict[str, Any] = {"at": 0.0, "coords": {}}


def _base_coords_from_db() -> dict[str, tuple[float, float]]:
    """从数据源的 airpower_base 表读基地坐标（数据源已登记时优先走这里）。"""
    try:
        from airpower_metrics import _discover_database
        from agents.tools import execute_sql_on_database
        db_id, _ = _discover_database()
        if not db_id:
            return {}
        result = execute_sql_on_database(
            db_id,
            "SELECT base_name, lng, lat FROM airpower_base "
            "WHERE lng IS NOT NULL AND lat IS NOT NULL",
        )
        if not result.get("success"):
            return {}
        coords: dict[str, tuple[float, float]] = {}
        for row in result.get("rows") or []:
            low = {str(k).lower(): v for k, v in row.items()}
            name, lng, lat = low.get("base_name"), low.get("lng"), low.get("lat")
            if name and lng is not None and lat is not None:
                coords[str(name)] = (_f(lng), _f(lat))
        return coords
    except Exception:
        return {}


def _base_coords() -> dict[str, tuple[float, float]]:
    """基地坐标映射：优先数据库（airpower_base.lng/lat），不可用时回退 CSV 镜像。"""
    now_ts = time.time()
    if _coords_cache["coords"] and now_ts - _coords_cache["at"] < 60:
        return _coords_cache["coords"]

    coords = _base_coords_from_db()
    if coords:
        _coords_cache.update({"at": now_ts, "coords": coords})
        return coords

    for row in _load_csv("base_coords.csv"):
        lng_raw, lat_raw = row.get("lng"), row.get("lat")
        if lng_raw in (None, "") or lat_raw in (None, ""):
            continue
        coords[row.get("base_name", "")] = (_f(lng_raw), _f(lat_raw))
    _coords_cache.update({"at": now_ts, "coords": coords})
    return coords


def _geo_tracks(side: str) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in _load_csv("map_tracks.csv"):
        if not _match_side(row.get("faction", ""), side):
            continue
        grouped.setdefault(row.get("aircraft_name", "未知"), []).append(row)

    routes, points = [], []
    for name, items in grouped.items():
        items.sort(key=lambda r: _f(r.get("seq")))
        faction = items[0].get("faction", "")
        points_of_route = [
            _point(
                f"{name} #{i + 1}", _f(item.get("track_lng")), _f(item.get("track_lat")),
                {
                    "时间": item.get("record_time", ""),
                    "高度(m)": int(_f(item.get("altitude_m"))),
                    "速度(km/h)": int(_f(item.get("speed_kmh"))),
                    "阵营": faction,
                },
                route_name=name,
            )
            for i, item in enumerate(items)
        ]
        # 抽稀：地图渲染与消息存储都不需要几百个点，等间隔保留 <=30 个
        if len(points_of_route) > 30:
            step = len(points_of_route) / 30.0
            points_of_route = [points_of_route[min(int(i * step), len(points_of_route) - 1)]
                               for i in range(30)]
        route: dict[str, Any] = {"name": f"{name}（{len(items)} 点）", "points": points_of_route}
        color = _FACTION_COLORS.get(faction)
        if color:
            route["color"] = color
        routes.append(route)
        if points_of_route:
            points.append(points_of_route[0])
    return {"geo_points": points, "geo_routes": routes, "geo_circles": []}


def _geo_layer(layer: str, side: str, kind_filter: str | None = None,
               with_circles: bool = True) -> dict[str, Any]:
    points: list[dict] = []
    circles: list[dict] = []

    if layer == "targets":
        for row in _load_csv("map_targets.csv"):
            points.append(_point(row.get("target_name", ""), _f(row.get("lng")), _f(row.get("lat")), {
                "类别": row.get("category", ""),
                "重要度": row.get("importance", ""),
                "防护等级": row.get("defense_level", ""),
            }))
    elif layer == "events":
        for row in _load_csv("map_events.csv"):
            kind = row.get("kind") or row.get("event_kind", "")
            if kind_filter and kind != kind_filter:
                continue
            detail = row.get("note") or row.get("extra", "")
            points.append(_point(
                f"{kind}·{row.get('aircraft_name', '')}",
                _f(row.get("lng")), _f(row.get("lat")),
                {
                    "类型": kind,
                    "时间": row.get("event_time", ""),
                    "目标": row.get("target_name", ""),
                    "武器": row.get("weapon_type", ""),
                    "结果": row.get("hit_result", ""),
                    "说明": (detail or "")[:60],
                },
            ))
    elif layer == "bases":
        # 同一基地在 mock_aircraft 里有多条飞机记录，按基地名去重
        seen: dict[str, dict[str, str]] = {}
        for row in _load_csv("map_bases.csv"):
            faction = row.get("faction", "")
            if not _match_side(faction, side):
                continue
            name = row.get("base_name", "")
            if name:
                seen.setdefault(name, row)
        for name, row in seen.items():
            points.append(_point(name, _f(row.get("lng")), _f(row.get("lat")),
                                 {"阵营": row.get("faction", "")}))
    elif layer == "threats":
        for row in _load_csv("map_threats.csv"):
            lng, lat = _f(row.get("lng")), _f(row.get("lat"))
            points.append(_point(row.get("threat_name", ""), lng, lat, {
                "类型": row.get("threat_type", ""),
                "威胁等级": row.get("threat_level", ""),
                "探测半径(km)": row.get("detect_radius_km", ""),
            }))
            strike = _f(row.get("strike_radius_km"))
            if strike > 0:
                circles.append({
                    "name": row.get("threat_name", ""),
                    "center": {"lng": lng, "lat": lat},
                    "radiusKm": strike,
                    "color": "#f59e0b",
                })
    elif layer == "ships":
        for row in _load_csv("map_ships.csv"):
            faction = row.get("faction", "")
            if not _match_side(faction, side):
                continue
            points.append(_point(row.get("ship_name", ""), _f(row.get("lng")), _f(row.get("lat")), {
                "类型": row.get("ship_type", ""),
                "阵营": faction,
                "状态": row.get("status", ""),
                "实力值": row.get("strength", ""),
                "航速(节)": row.get("speed_kn", ""),
                "时间": row.get("record_time", ""),
            }))
    elif layer == "ship_strikes":
        for row in _load_csv("map_ship_strikes.csv"):
            faction = row.get("faction", "")
            if faction and not _match_side(faction, side):
                continue
            points.append(_point(f"舰船被打击·{row.get('ship_name', '')}",
                                 _f(row.get("lng")), _f(row.get("lat")), {
                "阵营": faction,
                "时间": row.get("event_time", ""),
                "武器": row.get("weapon_type", ""),
                "攻击方": row.get("attacker", ""),
                "毁伤": row.get("damage_level", ""),
            }))
    elif layer == "radars":
        for row in _load_csv("map_radars.csv"):
            faction = row.get("faction", "")
            if not _match_side(faction, side):
                continue
            lng, lat = _f(row.get("lng")), _f(row.get("lat"))
            points.append(_point(row.get("radar_name", ""), lng, lat, {
                "类型": row.get("radar_type", ""),
                "阵营": faction,
                "状态": row.get("status", ""),
                "探测距离(km)": row.get("detect_range_km", ""),
                "侦察范围(km)": row.get("recon_range_km", ""),
                "实力值": row.get("strength", ""),
                "时间": row.get("record_time", ""),
            }))
            detect = _f(row.get("detect_range_km"))
            if detect > 0 and with_circles:
                circles.append({
                    "name": row.get("radar_name", ""),
                    "center": {"lng": lng, "lat": lat},
                    "radiusKm": detect,
                    "color": "#22c55e",
                })
        # 雷达多时全画会糊成一片，只保留探测距离最大的若干个
        if len(circles) > 8:
            circles.sort(key=lambda c: c["radiusKm"], reverse=True)
            circles = circles[:8]
    elif layer == "radar_strikes":
        for row in _load_csv("map_radar_strikes.csv"):
            faction = row.get("faction", "")
            if faction and not _match_side(faction, side):
                continue
            points.append(_point(f"雷达被打击·{row.get('radar_name', '')}",
                                 _f(row.get("lng")), _f(row.get("lat")), {
                "阵营": faction,
                "时间": row.get("event_time", ""),
                "武器": row.get("weapon_type", ""),
                "攻击方": row.get("attacker", ""),
                "毁伤": row.get("damage_level", ""),
            }))
    return {"geo_points": points, "geo_routes": [], "geo_circles": circles}


# ─────────────────────────── 统计型问答（直连数据库） ───────────────────────────
def _run_sql(sql: str) -> list[dict[str, Any]]:
    try:
        from airpower_metrics import _discover_database
        from agents.tools import execute_sql_on_database
        db_id, _ = _discover_database()
        if not db_id:
            return []
        res = execute_sql_on_database(db_id, sql)
        return res.get("rows") or [] if res.get("success") else []
    except Exception:
        return []


_SHIP_BAND = ("CASE WHEN strength>=80 THEN '完好(80+)' WHEN strength>=50 THEN '可用(50-79)' "
              "WHEN strength>=20 THEN '受损(20-49)' ELSE '重创(<20)' END")

ANALYTICS: dict[str, dict[str, Any]] = {
    "loss_stats": {
        "name": "战损统计", "keywords": ["战损统计", "损失统计", "战损情况", "战损分布"],
        "sql": ("SELECT CONCAT(faction, '-', severity) AS 类别, COUNT(*) AS 数量 "
                "FROM mock_battle_damage GROUP BY faction, severity ORDER BY 数量 DESC"),
        "x": "类别", "y": "数量", "unit": "架次", "title": "战损统计（按阵营/严重程度）",
        "chart": "bar",
    },
    "result_stats": {
        "name": "战果统计", "keywords": ["战果", "命中统计", "毁伤效果", "打击效果"],
        "sql": ("SELECT hit_result AS 命中结果, COUNT(*) AS 数量 FROM mock_strike_event "
                "GROUP BY hit_result ORDER BY 数量 DESC"),
        "x": "命中结果", "y": "数量", "unit": "次", "title": "战果统计（打击命中结果）",
        "chart": "pie",
    },
    "airborne": {
        "name": "在空飞机", "keywords": ["在空", "空中飞机", "几架在空中", "在空中", "空中兵力"],
        "sql": ("SELECT record_time AS 时点, COUNT(DISTINCT aircraft_id) AS 在空数量 "
                "FROM mock_track_point GROUP BY record_time ORDER BY 时点 DESC LIMIT 12"),
        "x": "时点", "y": "在空数量", "unit": "架", "title": "在空飞机数量（近 12 个时点）",
        "chart": "line", "reverse": True,
    },
    "available_equipment": {
        "name": "可用装备",
          "keywords": ["可用装备", "装备可用", "完好装备", "装备状态",
                       "还能出动", "能出动", "还能打", "可用飞机", "可用舰船", "可用数量"],
        "sql": (f"SELECT '舰船' AS 装备, {_SHIP_BAND} AS 状态, COUNT(*) AS 数量 "
                "FROM mock_ship_situation WHERE record_time=(SELECT MAX(record_time) FROM mock_ship_situation) "
                "GROUP BY 状态 UNION ALL "
                f"SELECT '雷达' AS 装备, {_SHIP_BAND} AS 状态, COUNT(*) AS 数量 "
                "FROM mock_radar_situation WHERE record_time=(SELECT MAX(record_time) FROM mock_radar_situation) "
                "GROUP BY 状态 UNION ALL "
                "SELECT '飞机' AS 装备, CASE WHEN status='在役' THEN '在役(可用)' ELSE '战损' END AS 状态, "
                "COUNT(*) AS 数量 FROM mock_aircraft GROUP BY 状态"),
        "x": "状态", "y": "数量", "unit": "个", "title": "可用装备（按实力值分档，最新时点）",
        "chart": "table",
    },
}


def _match_analytic(query: str) -> str | None:
    for key, spec in ANALYTICS.items():
        if any(word in query for word in spec["keywords"]):
            return key
    return None


_EVENT_CHAIN_RE = re.compile(r"(M-\d{4})", re.IGNORECASE)


def _event_chain(mission_id: str) -> list[dict[str, Any]]:
    """按任务号串起：任务 → 侦察 → 打击 → 战损。"""
    rows: list[dict[str, Any]] = []
    base = _run_sql(
        "SELECT mission_id, mission_name, mission_type, aircraft_name, target_id, start_time, end_time "
        f"FROM mock_mission WHERE mission_id='{mission_id}'"
    )
    if not base:
        return []
    m = base[0]
    rows.append({"阶段": "任务", "时间": m.get("start_time"), "飞机": m.get("aircraft_name"),
                 "目标": m.get("target_id"), "说明": f"{m.get('mission_type')}任务：{m.get('mission_name')}"})
    for r in _run_sql(
        "SELECT event_time, aircraft_name, target_name, confidence FROM mock_recon_event "
        f"WHERE mission_id='{mission_id}' ORDER BY event_time"
    ):
        rows.append({"阶段": "侦察", "时间": r.get("event_time"), "飞机": r.get("aircraft_name"),
                     "目标": r.get("target_name"), "说明": f"置信度 {r.get('confidence')}"})
    for r in _run_sql(
        "SELECT event_time, aircraft_name, target_name, weapon_type, hit_result FROM mock_strike_event "
        f"WHERE mission_id='{mission_id}' ORDER BY event_time"
    ):
        rows.append({"阶段": "打击", "时间": r.get("event_time"), "飞机": r.get("aircraft_name"),
                     "目标": r.get("target_name"),
                     "说明": f"{r.get('weapon_type')} → {r.get('hit_result')}"})
    for r in _run_sql(
        "SELECT event_time, aircraft_name, damage_type, severity FROM mock_battle_damage "
        f"WHERE mission_id='{mission_id}' ORDER BY event_time"
    ):
        rows.append({"阶段": "战损", "时间": r.get("event_time"), "飞机": r.get("aircraft_name"),
                     "目标": "-", "说明": f"{r.get('damage_type')} / {r.get('severity')}"})
    return rows



def _detect_side(query: str) -> str:
    red_hit = any(k in query for k in ("红方", "我方", "己方", "红军"))
    blue_hit = any(k in query for k in ("蓝方", "敌方", "对手", "对方", "蓝军"))
    # 只有真的同时提到两方、或明确说"双方/各方/红蓝"时才算双方；
    # "对比"单独出现不应把明确指定的红方/蓝方抹成双方
    if any(k in query for k in ("红蓝", "双方", "两边", "各方")) or (red_hit and blue_hit):
        return "both"
    if blue_hit:
        return "blue"
    return "red"


def _detect_metric(query: str) -> str | None:
    """按关键词匹配指标：命中的关键词越长越优先（避免"雷达"抢走"雷达被打击"）。"""
    q = query.lower()
    best, best_len = None, 0
    for key, spec in METRICS.items():
        for word in spec.get("keywords", []):
            word_low = str(word).lower()
            if word_low and word_low in q and len(word_low) > best_len:
                best, best_len = key, len(word_low)
    if best:
        return best
    # 明确要求地图但没提具体指标 → 默认航迹态势
    if any(k in query for k in ("地图", "态势")):
        return "tracks"
    return None


def _detect_dimension(query: str, metric: str | None) -> str:
    q = query.lower()
    for key, words in DIM_KEYWORDS:
        if any(w in q for w in words):
            return key
    return "base"


def _detect_template_hint(query: str) -> str | None:
    q = query.lower()
    for tpl, words in CHART_KEYWORDS:
        if any(w in q for w in words):
            return tpl
    return None


def _rule_intent(query: str) -> dict[str, Any]:
    metric = _detect_metric(query)
    return {
        "side": _detect_side(query),
        "metric": metric,
        "dimension": _detect_dimension(query, metric),
        "template_hint": _detect_template_hint(query),
        "hint_source": "rule",
        "source": "rule",
        "matched": metric is not None,
    }


_LLM_SYSTEM = """你是军事评估系统的查询意图解析器。把用户的一句话解析成 JSON，只输出 JSON。
字段：
- side: "red" | "blue" | "both"
- metric: 指标键，**只能**取下列值之一：
  index(制空权指数) sorties(出动架次) mission_success(任务完成率) ready_rate(战备完好率)
  radar_hours(雷达保障时长) losses(战损数) fuel_days(油料保障天数) runway(跑道状态)
  tracks(兵力航迹/态势) events(侦察打击事件) targets(目标分布) threats(威胁源) bases(兵力驻地)
  ships(舰船态势) ship_strikes(舰船被打击) radars(雷达态势) radar_strikes(雷达被打击)
- dimension: "base" | "type" | "date"
- template_hint: "bar" | "line" | "pie" | "table" | "metric" | "map" | null
- title: 20 字内的中文标题
规则：
1. 提到"红蓝/双方/对比" → side="both"；
2. 提到具体机型或"按机型" → dimension="type"；
3. 提到趋势/每天/走势 → dimension="date"；
4. **如果用户问的指标不在上面列表里**（例如"战损率""损失率""出动强度""中位数""标准差""波动"等派生或统计指标），
   必须输出 {"metric": null, "reason": "需生成新指标"}，**不要**勉强映射到相近指标；
5. 与评估数据无关的闲聊 → {"unrelated": true}。"""


def _llm_config() -> dict[str, str] | None:
    """读取管理后台配置的活跃大模型；未配置返回 None。"""
    try:
        from main import load_llm_config  # 延迟导入，避免循环依赖
        cfg = load_llm_config() or {}
    except Exception:
        return None
    api_key = str(cfg.get("apiKey") or "").strip()
    api_url = str(cfg.get("apiUrl") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    if not api_key or not api_url or not model:
        return None
    return {"apiKey": api_key, "apiUrl": api_url, "model": model}


def _post_llm(cfg: dict[str, str], body: dict[str, Any], timeout: int = 25) -> dict[str, Any] | None:
    payload = dict(body)
    payload["model"] = cfg["model"]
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
    except Exception:
        return None


def _llm_intent(query: str) -> dict[str, Any] | None:
    cfg = _llm_config()
    if not cfg:
        return None

    body = {
        "temperature": 0.1,
        "max_tokens": 300,
        "messages": [
            {"role": "system", "content": _LLM_SYSTEM},
            {"role": "user", "content": query},
        ],
    }
    payload = _post_llm(cfg, body)
    if payload is None:
        return None
    try:
        text = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None

    text = re.sub(r"^```(?:json)?|```$", "", str(text).strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("unrelated"):
        return None

    side = data.get("side") if data.get("side") in _SIDE_LABELS else "red"
    metric = data.get("metric") if data.get("metric") in METRICS else None
    dimension = data.get("dimension") if data.get("dimension") in DIMENSIONS else None
    hint = data.get("template_hint") if data.get("template_hint") in TEMPLATES else None
    return {
        "side": side,
        "metric": metric,
        "dimension": dimension or "base",
        "template_hint": hint,
        "hint_source": "llm" if hint else None,
        "title": str(data.get("title") or "")[:40],
        "source": "llm",
        "matched": metric is not None,
    }


def _match_metric_any(query: str) -> tuple[str | None, str | None]:
    """在预置指标与已生成的动态指标之间按「最长关键词」匹配。"""
    q = query.lower()
    best, best_len, source = None, 0, None
    for key, spec in METRICS.items():
        for word in spec.get("keywords", []):
            wl = str(word).lower()
            if wl and wl in q and len(wl) > best_len:
                best, best_len, source = key, len(wl), "rule"
    for key, spec in _DYNAMIC.items():
        for word in spec.get("keywords", []):
            wl = str(word).lower()
            if wl and wl in q and len(wl) > best_len:
                best, best_len, source = key, len(wl), "dynamic"
    return best, source


def parse_intent(query: str) -> dict[str, Any]:
    """先匹配统计型问题；再匹配指标；都没有时让大模型现生成一个指标定义。"""
    # 专有指标优先（关键词足够独特）：如"当前在空数"应出单值卡片，而不是走时间序列统计
    # ship_strike_list 必须排在 strike_list 之前："对舰船打击事件详情"含"打击事件详情"子串
    for special_key in ("airborne_now", "strike_miss_list", "ship_strike_list",
                        "strike_list", "ammo_consumption", "damage_severity",
                        "ship_strike_count"):
        spec = METRICS[special_key]
        if any(word in query for word in spec["keywords"]):
            return {"side": _detect_side(query), "metric": special_key, "matched": True,
                    "dimension": "type", "template_hint": _detect_template_hint(query),
                    "hint_source": "rule" if _detect_template_hint(query) else None,
                    "source": "rule", "title": spec["name"]}

    analytic = _match_analytic(query)
    if analytic:
        return {"analytic": analytic, "side": _detect_side(query), "metric": None,
                "dimension": "base", "template_hint": None, "hint_source": None,
                "source": "analytic", "title": ANALYTICS[analytic]["name"]}

    chain_match = _EVENT_CHAIN_RE.search(query)
    if chain_match and any(k in query for k in ("链路", "事件", "经过", "过程")):
        mid = chain_match.group(1).upper()
        return {"event_chain": mid, "side": _detect_side(query), "metric": None,
                "dimension": "base", "template_hint": None, "hint_source": None,
                "source": "chain", "title": f"{mid} 事件链路"}

    intent = _llm_intent(query)
    if not intent:
        intent = _rule_intent(query)

    
    # 明确要求按类型分组（按舰种/按机型/按雷达类型）时记下来，供取数阶段使用
    if any(k in query for k in ("按舰种", "按机型", "按类型", "各舰种", "各机型", "按装备类型")):
        intent["group_by_type"] = True

    # 数量类问题优先走数量指标：模型容易把"各类飞机数"误判成"兵力驻地/态势"
    if any(k in query for k in ("数量", "多少", "总数", "统计", "几架", "几艘", "几部")):
        for count_key in ("aircraft_count", "ship_count", "radar_count"):
            spec = METRICS[count_key]
            if any(word in query for word in spec["keywords"]):
                intent["metric"] = count_key
                intent["matched"] = True
                intent["source"] = "rule"
                break

    if not intent.get("metric"):
        matched, matched_source = _match_metric_any(query)
        if matched:
            intent["metric"] = matched
            intent["matched"] = True
            intent["source"] = matched_source
        else:
            generated = _llm_generate_indicator(query)
            if generated:
                intent["metric"] = generated
                intent["matched"] = True
                intent["generated"] = True
                intent["source"] = "generated"

    # 显式阵营词以规则为准（模型的 side 判断偶尔会漏）
    red_hit = any(k in query for k in ("红方", "我方", "己方", "红军"))
    blue_hit = any(k in query for k in ("蓝方", "敌方", "对手", "对方", "蓝军"))
    if any(k in query for k in ("红蓝", "双方", "两边", "各方")) or (red_hit and blue_hit):
        intent["side"] = "both"
    elif blue_hit:
        intent["side"] = "blue"
    elif red_hit or "对比" in query:
        intent["side"] = "red"

    # 侦察 / 打击事件按提问拆开（模型统一返回 events 时按关键词细分）
    if intent.get("metric") == "events":
        has_recon = "侦察" in query
        has_strike = any(k in query for k in ("打击", "突击", "袭击", "轰炸"))
        if has_recon and not has_strike:
            intent["metric"] = "recon_events"
        elif has_strike and not has_recon:
            intent["metric"] = "strike_events"

    # 用户显式写了图表类型（如「用柱状图展示」）时，以关键词为准，覆盖模型推断
    explicit = _detect_template_hint(query)
    if explicit:
        intent["template_hint"] = explicit
        intent["hint_source"] = "rule"
    return intent


# ─────────────────────────── 取指标结果 ───────────────────────────

def _fmt_value(spec: dict[str, Any], value: float) -> float:
    if spec.get("agg") == "avg_pct":
        value *= 100
    return round(value, 2)


def _compute(subset: list[dict], spec: dict[str, Any]) -> float | None:
    """按指标定义对一个分组求值。"""
    agg = spec.get("agg")

    if agg == "count":
        return float(len(subset))

    if agg == "ratio":
        num_field, den_field = spec.get("numerator"), spec.get("denominator")
        nums = [float(r[num_field]) for r in subset if r.get(num_field) is not None]
        dens = [float(r[den_field]) for r in subset if r.get(den_field) is not None]
        if not dens or sum(dens) == 0:
            return None
        return sum(nums) / sum(dens) * float(spec.get("scale") or 1.0)

    field = spec.get("field") or spec.get("column")
    if not field:
        return None
    vals = [float(r[field]) for r in subset if r.get(field) is not None]
    if not vals:
        return None

    if agg == "sum":
        return sum(vals)
    if agg in ("avg", "avg_pct"):
        return sum(vals) / len(vals)
    if agg == "max":
        return max(vals)
    if agg == "min":
        return min(vals)
    if agg == "std":
        return statistics.pstdev(vals) if len(vals) > 1 else 0.0
    if agg == "median":
        return statistics.median(vals)
    return None


def _aggregate(rows: list[dict], side: str, metric: str, dimension: str) -> list[dict[str, Any]]:
    spec = _metric_spec(metric)
    if not spec:
        return []
    dim_column = DIMENSIONS[dimension]["column"]
    dim_label = DIMENSIONS[dimension]["label"]

    groups: dict[str, list[dict]] = {}
    for row in rows:
        if side != "both" and row.get("side") != side:
            continue
        groups.setdefault(str(row.get(dim_column) or "未知"), []).append(row)

    result: list[dict[str, Any]] = []
    for key, subset in groups.items():
        value = _compute(subset, spec)
        if value is None:
            continue
        result.append({dim_label: key, "数值": _fmt_value(spec, value)})

    if dimension == "date":
        result.sort(key=lambda item: item[dim_label])
    else:
        result.sort(key=lambda item: item["数值"], reverse=True)
    return result


def _battle_damage_by_type(side: str) -> list[dict[str, Any]]:
    """按机型统计战损架次，数据来自真实战损表快照（含阵营与机型）。"""
    counts: dict[str, int] = {}
    for row in _load_csv("map_battle_damage.csv"):
        if not _match_side(row.get("faction", ""), side):
            continue
        type_name = row.get("type_name") or row.get("aircraft_name") or "未知"
        counts[type_name] = counts.get(type_name, 0) + 1
    return [{"机型": name, "数值": float(cnt)}
            for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def fetch_result(intent: dict[str, Any]) -> dict[str, Any]:
    """取指标结果：返回 rows + 可选的地理数据。"""
    metric = intent.get("metric")
    side = intent.get("side") or "red"
    dimension = intent.get("dimension") or "base"
    spec = _metric_spec(metric or "")
    if not spec:
        return {"kind": "empty", "rows": [], "dimension": dimension}

    if spec["kind"] == "geo":
        layer = spec["layer"]
        geo = (_geo_layer(layer, side, spec.get("kind_filter"), intent.get("with_circles", True))
               if layer != "tracks" else _geo_tracks(side))
        return {
            "kind": "geo",
            "layer": layer,
            "rows": [],
            "dimension": dimension,
            "title": (f"{_SIDE_LABELS.get(side, '')}{spec['name']}" if spec.get("kind_filter")
                      else f"{_SIDE_LABELS.get(side, '')}{_LAYER_TITLES.get(layer, '态势')}"),
            **geo,
        }

    if spec["kind"] == "status":
        counts: dict[str, int] = {}
        for row in load_rows():
            if side != "both" and row.get("side") != side:
                continue
            status = str(row.get("runway_status") or "未知")
            counts[status] = counts.get(status, 0) + 1
        rows = [{"状态": k, "数量": v} for k, v in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)]
        return {"kind": "status", "rows": rows, "dimension": "base",
                "x_field": "状态", "y_field": "数量", "unit": "个",
                "title": f"{_SIDE_LABELS.get(side, '')}基地跑道状态分布"}

    if metric == "index":
        red = compute_side(load_rows(), "red", "v1.2")
        blue = compute_side(load_rows(), "blue", "v1.2")
        if side == "both":
            rows = [{"阵营": "红方", "数值": red["index"]}, {"阵营": "蓝方", "数值": blue["index"]}]
            title = "红蓝双方制空权指数对比"
        else:
            own, enemy = (red, blue) if side == "red" else (blue, red)
            rows = [{"阵营": _SIDE_LABELS[side], "数值": own["index"]},
                    {"阵营": "对方", "数值": enemy["index"]}]
            title = f"制空权指数（{_SIDE_LABELS[side]}）"
        return {"kind": "numeric", "rows": rows, "dimension": "side",
                "x_field": "阵营", "y_field": "数值", "unit": spec["unit"], "title": title}

    if side == "both" and spec.get("kind") not in ("count", "list", "stat"):
        values = []
        all_rows = load_rows()
        for s in ("red", "blue"):
            subset = [r for r in all_rows if r.get("side") == s]
            if not subset:
                continue
            value = _compute(subset, spec)
            if value is None:
                continue
            values.append({"阵营": _SIDE_LABELS[s], "数值": _fmt_value(spec, value)})
        return {"kind": "numeric", "rows": values, "dimension": "side",
                "x_field": "阵营", "y_field": "数值", "unit": spec.get("unit", ""),
                "title": f"红蓝双方{spec['name']}对比"}

    # 数量类指标：按类型/毁伤等级/武器/阵营计数
    if spec.get("kind") == "count":
        filter_cfg = spec.get("filter") or {}
        rows_all = _load_csv(spec["csv"])
        has_faction = bool(rows_all) and "faction" in rows_all[0]
        # 明确说"按舰种/按类型/按机型"时，即使双方对比也按类型分组
        group_by_type = bool(intent.get("group_by_type"))
        group_by_side = side == "both" and has_faction and not group_by_type
        counts: dict[str, int] = {}
        for row in rows_all:
            if filter_cfg and str(row.get(filter_cfg["field"], "")) != filter_cfg["value"]:
                continue
            if has_faction and not _match_side(row.get("faction", ""), side):
                continue
            if group_by_side:
                key = _SIDE_LABELS.get(_faction_key(row.get("faction", "")), row.get("faction", ""))
            else:
                key = row.get(spec["count_field"]) or "未知"
            counts[key] = counts.get(key, 0) + 1
        dim_label = "阵营" if group_by_side else spec.get("label", "项目")
        rows = [{dim_label: name, "数值": float(cnt)}
                for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
        result = {"kind": "numeric", "rows": rows, "dimension": "side" if group_by_side else "type",
                  "x_field": dim_label, "y_field": "数值", "unit": spec["unit"],
                  "title": f"{_SIDE_LABELS.get(side, '') if not group_by_side else ''}"
                           f"{'各方' if group_by_side else '各' + dim_label}{spec['name']}"}
        # 数量类默认柱状；用户显式要求饼图/表格时由规则意图覆盖
        result["forced_template"] = spec.get("default_template") or "bar"
        return result

    # 明细列表类：直接给表格
    if spec.get("kind") == "list":
        filter_cfg = spec.get("filter") or {}
        columns = spec.get("columns") or []
        rows = []
        row_filter = spec.get("row_filter") or {}
        for row in _load_csv(spec["csv"]):
            if filter_cfg and str(row.get(filter_cfg["field"], "")) != filter_cfg["value"]:
                continue
            if row_filter:
                value = str(row.get(row_filter["field"], ""))
                if value not in row_filter.get("values", []):
                    continue
            if "faction" in row and not _match_side(row.get("faction", ""), side):
                continue
            rows.append({label: row.get(field, "") for label, field in columns})
        rows.sort(key=lambda item: str(item.get("时间", "")), reverse=True)
        return {"kind": "list", "rows": rows, "dimension": "type",
                "x_field": columns[0][0] if columns else "项目", "y_field": "",
                "unit": "", "title": spec["name"], "forced_template": "table"}

    # 单值统计类（如当前在空飞机数）
    if spec.get("kind") == "stat":
        rows_all = _load_csv(spec["csv"])
        value = 0
        if spec.get("stat") == "latest_distinct" and rows_all:
            latest = max(str(r.get(spec["time_field"], "")) for r in rows_all)

            def _count(subset: list[dict[str, Any]]) -> int:
                return len({r.get(spec["count_field"]) for r in subset
                            if str(r.get(spec["time_field"], "")) == latest})

            has_faction = "faction" in rows_all[0]
            if side == "both" and has_faction:
                rows = []
                for fac in ("red", "blue"):
                    subset = [r for r in rows_all if _faction_key(r.get("faction", "")) == fac]
                    rows.append({"阵营": _SIDE_LABELS[fac], "数值": float(_count(subset))})
                return {"kind": "numeric", "rows": rows, "dimension": "side",
                        "x_field": "阵营", "y_field": "数值", "unit": spec["unit"],
                        "title": f"{spec['name']}（红蓝对比）", "forced_template": "bar"}
            subset = [r for r in rows_all if _match_side(r.get("faction", ""), side)] \
                if has_faction else rows_all
            value = _count(subset)
        return {"kind": "numeric", "rows": [{"项目": spec["name"], "数值": float(value)}],
                "dimension": "type", "x_field": "项目", "y_field": "数值",
                "unit": spec["unit"], "title": spec["name"], "forced_template": "metric"}

    # 机型维度的战损走真实战损表：airpower_case_daily.aircraft_type 是随机填充的，
    # 会把对方机型算进本方（曾出现"红方战损 F-16V 41 架"的错数）。
    if metric == "losses" and dimension == "type":
        rows = _battle_damage_by_type(side)
        return {"kind": "numeric", "rows": rows, "dimension": "type",
                "x_field": "机型", "y_field": "数值", "unit": "架次",
                "title": f"{_SIDE_LABELS.get(side, '')}各机型战损数"}

    rows = _aggregate(load_rows(), side, metric, dimension)
    dim_label = DIMENSIONS[dimension]["label"]
    result: dict[str, Any] = {
        "kind": "numeric",
        "rows": rows,
        "dimension": dimension,
        "x_field": dim_label,
        "y_field": "数值",
        "unit": spec["unit"],
        "title": (f"{_SIDE_LABELS.get(side, '')}{spec['name']}趋势" if dimension == "date"
                  else f"{_SIDE_LABELS.get(side, '')}各{dim_label}{spec['name']}"),
    }

    # 基地维度 + 有坐标映射时，结果本身可以上图
    if dimension == "base":
        coords = _base_coords()
        if coords and rows and all(r.get(dim_label) in coords for r in rows):
            result["geo_points"] = [
                _point(r[dim_label], coords[r[dim_label]][0], coords[r[dim_label]][1],
                       {"数值": r["数值"], "单位": spec["unit"]})
                for r in rows
            ]
        elif rows:
            result["geo_missing"] = [r[dim_label] for r in rows if r.get(dim_label) not in coords]
    return result


# ─────────────────────────── 选模板 + 渲染 ───────────────────────────

def _validate_template(template: str, result: dict[str, Any], max_pie: int = 8) -> str:
    """按结果形态修正模板：模型或关键词给出的模板若与数据不匹配，降级到合适模板。

    max_pie 默认 8；用户显式要求饼图时放宽到 12，尊重用户选择。
    """
    rows = result.get("rows") or []
    has_geo = bool(result.get("geo_points") or result.get("geo_routes"))
    kind = result.get("kind")

    if template == "map":
        if has_geo:
            return "map"
        return "table" if kind == "status" else "bar"
    if template == "metric" and len(rows) != 1:
        return "bar"
    if template == "pie" and len(rows) > max_pie:
        return "bar"
    if template == "line" and len(rows) < 2:
        return "bar"
    if not rows:
        return "text"
    return template


def choose_template(result: dict[str, Any], hint: str | None, hint_source: str | None = None) -> str:
    """结果形态决定模板。

    - 用户**显式**指定的图表类型（hint_source=rule，例如「…用柱状图」）优先；
    - 否则只要结果带坐标，就出地图（模型推断的图表偏好不覆盖地理能力）；
    - 其余按结果形态自动选择。
    """
    has_geo = bool(result.get("geo_points") or result.get("geo_routes"))
    rows = result.get("rows") or []
    chart_hints = {"bar", "line", "pie", "table", "metric"}

    if hint_source == "rule" and hint in chart_hints:
        candidate = hint
    elif has_geo:
        candidate = "map"
    elif hint in chart_hints:
        candidate = hint
    elif result.get("kind") == "status":
        candidate = "pie"
    elif result.get("dimension") == "date":
        candidate = "line"
    elif len(rows) == 1:
        candidate = "metric"
    else:
        candidate = "bar"

    # 用户显式要饼图时放宽分类上限（10~12 类仍可读），否则维持 8 类
    max_pie = 12 if (hint_source == "rule" and candidate == "pie") else 8
    return _validate_template(candidate, result, max_pie)


def _geo_points_table(result: dict[str, Any]) -> list[dict[str, Any]]:
    """把带坐标的结果摊平成点位清单，供「表格」模板使用。"""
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


# 当前实现不了的条件，用于在板块上明确声明（避免"看起来答了其实没照做"）
_UNSUPPORTED_RULES: list[tuple[str, list[str]]] = [
    ("时间范围过滤", ["之后", "之前", "以后", "以前", "以来", "截至", "截止", "最近", "过去"]),
    ("按具体机型筛选", ["j-20", "j-16", "j-10", "f-35", "f-16", "h-6k", "kj-500", "歼-20", "歼-16", "歼-10"]),
    ("统计聚合（标准差/同比/环比等）", ["标准差", "方差", "中位数", "同比", "环比", "增长率", "均值", "平均值", "求和", "总计", "累计"]),
]


def _unsupported_notes(query: str, intent: dict[str, Any]) -> list[str]:
    q = query.lower()
    notes = [label for label, words in _UNSUPPORTED_RULES if any(w.lower() in q for w in words)]
    metrics_hit = [k for k, spec in METRICS.items()
                   if any(str(w).lower() in q for w in spec.get("keywords", []))]
    if len(metrics_hit) > 1:
        notes.append("多指标并列（当前一次只展示一个指标）")
    return notes


_RANKING_WORDS = ("最多", "最少", "最高", "最低", "最差", "最好", "最强", "最弱",
                  "排名", "排序", "前几", "谁最", "哪个基地最", "最紧张", "最短",
                  "最不足", "最严重", "排行", "哪个最")
# 这些词表示"越少越靠前"
_ASC_WORDS = ("最紧张", "最少", "最低", "最差", "最弱", "最短", "最不足")


def _asks_ranking(query: str) -> bool:
    return any(word in query for word in _RANKING_WORDS)


_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "两": 2}
_TOP_N_RE = re.compile(r"前\s*([0-9]+|[一二三四五六七八九十两])\s*(?:个|名|项|位|类|种|条)?")


def _top_n(query: str) -> int | None:
    """从"前三/前 5 个"这类表述里取出条数，用于截断排行榜。"""
    match = _TOP_N_RE.search(query or "")
    if not match:
        return None
    token = match.group(1)
    value = int(token) if token.isdigit() else _CN_NUM.get(token, 0)
    return value if 1 <= value <= 20 else None


def _geo_ranking_rows(result: dict[str, Any]) -> dict[str, Any] | None:
    """把带数值的点位结果转成可排序的柱状数据（排名类问题用柱状比地图直观）。"""
    points = result.get("geo_points") or []
    if len(points) < 2:
        return None
    rows: list[dict[str, Any]] = []
    unit = ""
    for point in points:
        props = point.get("props") or {}
        value = props.get("数值")
        if value is None:
            return None
        unit = unit or str(props.get("单位") or "")
        rows.append({"基地": point.get("name", ""), "数值": float(value)})
    rows.sort(key=lambda item: item["数值"], reverse=True)
    return {"kind": "numeric", "rows": rows, "dimension": "base",
            "x_field": "基地", "y_field": "数值", "unit": unit,
            "title": result.get("title", "")}


def render_block(result: dict[str, Any], template: str, intent: dict[str, Any], query: str) -> dict[str, Any]:
    spec = _metric_spec(intent.get("metric")) or {}
    notes = _unsupported_notes(query, intent)
    block: dict[str, Any] = {
        "type": template,
        "title": result.get("title") or spec.get("name") or "分析结果",
        "template": template,
    }

    if template == "map":
        block["geoPoints"] = result.get("geo_points") or []
        block["routes"] = result.get("geo_routes") or []
        block["circles"] = result.get("geo_circles") or []
        if not (block["geoPoints"] or block["routes"]):
            block["hint"] = "该指标暂无带坐标的数据"
        if notes:
            block["hint"] = ((block.get("hint") or "") + " ").strip() + \
                "当前未实现：" + "、".join(notes) + "；结果按全量数据展示。"
        return block

    rows = result.get("rows") or []
    if not rows and result.get("kind") == "geo":
        # 态势指标 + 图表模板：把点位摊平成表格
        rows = _geo_points_table(result)
        if rows:
            block["type"] = "table"
            block["template"] = "table"
            block["rows"] = rows
            block["columns"] = list(rows[0].keys())
            block["hint"] = "该指标是点位数据，已按表格展示坐标明细"
            return block

    if not rows:
        text = "该指标在当前数据源下没有可用数据"
        if notes:
            text += "\n当前未实现：" + "、".join(notes)
        return {"type": "text", "title": "暂无数据", "text": text}

    if template == "metric":
        block["value"] = rows[0].get("数值")
        block["unit"] = result.get("unit", "")
        if len(rows) > 1:
            block["extra"] = " / ".join(f"{r.get('阵营') or r.get('状态')} {r.get('数值')}" for r in rows[1:])
        if notes:
            block["hint"] = "当前未实现：" + "、".join(notes) + "；结果按全量数据展示。"
        return block

    block["rows"] = rows
    row_keys = list(rows[0].keys())
    x_field = result.get("x_field", "项目")
    y_field = result.get("y_field", "数值")
    # 明细类结果（如打击事件列表）column 不止两列，直接按行字段给全量列
    if len(row_keys) > 2 or y_field not in row_keys:
        block["columns"] = row_keys
    else:
        block["columns"] = [x_field, y_field]
    block["config"] = {
        "xField": x_field,
        "yField": y_field,
        "unit": result.get("unit", ""),
    }
    hints: list[str] = []
    if result.get("geo_missing"):
        hints.append("以下基地缺少坐标，结果以图表展示：" + "、".join(result["geo_missing"][:6])
                     + "；在 base_coords.csv 补上坐标后会自动切换为地图模板")
    if notes:
        hints.append("当前未实现：" + "、".join(notes) + "；结果按全量数据展示")
    if hints:
        block["hint"] = "；".join(hints) + "。"
    return block


def _generate(query: str) -> tuple[dict[str, Any], dict[str, Any]]:
    intent = parse_intent(query)

    if intent.get("analytic"):
        spec = ANALYTICS[intent["analytic"]]
        rows = _run_sql(spec["sql"])
        if spec.get("reverse"):
            rows = list(reversed(rows))
        if rows:
            result = {
                "kind": "numeric", "rows": rows, "dimension": "base",
                "x_field": spec["x"], "y_field": spec["y"], "unit": spec.get("unit", ""),
                "title": spec["title"],
            }
            chart = spec.get("chart", "bar")
            if chart == "table":
                block = {"type": "table", "template": "table", "title": spec["title"],
                         "rows": rows, "columns": list(rows[0].keys())}
            else:
                template = _validate_template(chart, result)
                block = render_block(result, template, intent, query)
        else:
            block = {"type": "text", "template": "text", "title": spec["name"],
                     "text": "该统计暂无可用的数据（数据源未连通或表为空）"}
        intent["template"] = block["type"]
        block["id"] = f"blk_{uuid.uuid4().hex[:8]}"
        block["query"] = query
        block["intent"] = intent
        return block, intent

    if intent.get("event_chain"):
        mission_id = intent["event_chain"]
        rows = _event_chain(mission_id)
        if rows:
            block = {"type": "table", "template": "table",
                     "title": f"{mission_id} 事件链路（任务→侦察→打击→战损）",
                     "rows": rows, "columns": list(rows[0].keys()),
                     "hint": f"共 {len(rows)} 个节点，按时间排序"}
        else:
            block = {"type": "text", "template": "text", "title": f"{mission_id} 事件链路",
                     "text": f"未找到任务 {mission_id} 的记录，请确认任务号（形如 M-0001）"}
        intent["template"] = block["type"]
        block["id"] = f"blk_{uuid.uuid4().hex[:8]}"
        block["query"] = query
        block["intent"] = intent
        return block, intent

    if not intent.get("metric"):
        builtin = [spec["name"] for key, spec in METRICS.items() if spec.get("kind") != "geo"]
        geo = [spec["name"] for spec in METRICS.values() if spec.get("kind") == "geo"]
        generated = [spec.get("name", "") for spec in _DYNAMIC.values() if spec.get("name")]
        lines = [
            "没匹配到可用指标，可能是问法太泛，也可能是该指标需要的数据字段当前没有。",
            "数值指标：" + "、".join(builtin + generated),
            "态势指标（可出地图）：" + "、".join(geo),
            "也可以问预置指标之外的派生指标，比如「红方战损率」「雷达保障时长中位数」，"
            "只要能从上面这些字段算出来，系统会自动生成指标定义。",
        ]
        block = {
            "type": "text",
            "title": "没匹配到可用指标",
            "text": "\n".join(lines),
            "template": "text",
        }
        intent["template"] = "text"
    else:
        # 只有问"覆盖/探测范围"时才画雷达/威胁源的影响圈，否则点位过多会糊住地图
        intent["with_circles"] = any(k in query for k in ("覆盖", "探测范围", "侦察范围", "影响范围"))
        result = fetch_result(intent)
        # 排名/最值类问题：点位结果转成按数值排序的柱状，便于比较
        wants_map = any(k in query for k in ("地图", "态势图", "上图", "圈出来", "标出来"))
        if result.get("geo_points") and _asks_ranking(query) and not wants_map:
            ranked = _geo_ranking_rows(result)
            if ranked:
                result = ranked
        # "最紧张/最少"这类语义要升序，默认排行榜是降序
        if result.get("rows") and any(w in query for w in _ASC_WORDS):
            try:
                result["rows"].sort(key=lambda item: float(item.get("数值") or 0))
            except Exception:
                pass
        # 排行榜类问题截断到前 N 条（"前三个/前 5 名"）
        if result.get("rows"):
            limit = _top_n(query)
            if limit:
                result["rows"] = result["rows"][:limit]
        hint = intent.get("template_hint")
        hint_source = intent.get("hint_source")
        if hint_source == "rule" and hint:
            template = hint
        elif result.get("forced_template"):
            template = result["forced_template"]
        else:
            template = choose_template(result, hint, hint_source)
        max_pie = 12 if (hint_source == "rule" and template == "pie") else 8
        template = _validate_template(template, result, max_pie)
        # 状态类指标（跑道/雷达状态等）默认饼图：分类少、看占比更直观
        if result.get("kind") == "status" and hint_source != "rule" and len(result.get("rows") or []) <= 8:
            template = "pie"
        intent["template"] = template
        block = render_block(result, template, intent, query)

    block["id"] = f"blk_{uuid.uuid4().hex[:8]}"
    block["query"] = query
    block["intent"] = intent
    return block, intent


# ─────────────────────────── 会话接口 ───────────────────────────

class ConversationCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    title: str = Field(default="", max_length=200)


class ConversationRename(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    title: str = Field(min_length=1, max_length=200)


class AskRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    query: str = Field(min_length=1, max_length=500)


def _conversation_from_session(session: dict[str, Any]) -> dict[str, Any]:
    """把 admin 返回的会话/历史索引记录统一成前端需要的结构。

    注意：admin 的 /sessions 列表返回的是「历史索引表」记录，
    真正的会话 id 在 sessionId 字段，记录自身的 id 是索引 id。
    """
    return {
        "id": session.get("sessionId") or session.get("id"),
        "title": session.get("title") or "新对话",
        "summary": session.get("summary") or "",
        "messageCount": int(session.get("messageCount") or 0),
        "createdAt": session.get("createTime") or session.get("createdAt"),
        "updatedAt": session.get("lastActiveAt") or session.get("updateTime") or session.get("createTime"),
    }


def _load_conversation(conv_id: str) -> dict[str, Any]:
    resp = chat_client.get_session(conv_id)
    if not resp.get("success") or not resp.get("data"):
        raise HTTPException(status_code=404, detail="会话不存在")
    session = resp["data"]
    messages = (chat_client.get_messages(conv_id).get("data") or [])
    blocks: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role") or "assistant"
        history.append({"role": role, "content": msg.get("content") or "", "sequence": msg.get("sequenceNum")})
        raw_meta = msg.get("metadata")
        if not raw_meta:
            continue
        try:
            meta = json.loads(raw_meta) if isinstance(raw_meta, str) else raw_meta
            if isinstance(meta, dict) and isinstance(meta.get("block"), dict):
                blocks.append(meta["block"])
        except (json.JSONDecodeError, TypeError):
            continue
    info = _conversation_from_session(session)
    info["messages"] = history
    info["blocks"] = blocks
    return info


@router.post("/conversations")
def create_conversation(payload: ConversationCreate):
    conv_id = uuid.uuid4().hex
    resp = chat_client.create_session(conv_id, SESSION_TYPE, payload.title or "新对话")
    if not resp.get("success"):
        raise HTTPException(status_code=503, detail=f"创建会话失败：{resp.get('error') or resp}")
    return {"success": True, "data": {"id": conv_id, "title": payload.title or "新对话", "messages": [], "blocks": []}}


@router.get("/conversations")
def list_conversations(page: int = 1, size: int = 50):
    resp = chat_client.list_sessions(SESSION_TYPE, page=page, size=size)
    if not resp.get("success"):
        raise HTTPException(status_code=503, detail="读取会话列表失败")
    items = [_conversation_from_session(s) for s in (resp.get("items") or [])]
    return {"success": True, "total": len(items), "items": items}


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: str):
    return {"success": True, "data": _load_conversation(conv_id)}


@router.put("/conversations/{conv_id}")
def rename_conversation(conv_id: str, payload: ConversationRename):
    if not chat_client.update_session(conv_id, title=payload.title).get("success"):
        raise HTTPException(status_code=503, detail="重命名失败")
    return {"success": True, "data": {"id": conv_id, "title": payload.title}}


@router.delete("/conversations/{conv_id}")
def delete_conversation(conv_id: str):
    if not chat_client.delete_session(conv_id).get("success"):
        raise HTTPException(status_code=503, detail="删除失败")
    return {"success": True, "message": "会话已删除"}


@router.post("/conversations/{conv_id}/ask")
def ask_in_conversation(conv_id: str, payload: AskRequest):
    """提指标 → 取结果 → 选模板 → 落库。"""
    last_seq = chat_client.get_last_seq(conv_id)
    if last_seq is None:
        last_seq = -1

    if not chat_client.add_message(conv_id, "user", payload.query, last_seq + 1).get("success"):
        raise HTTPException(status_code=503, detail="写入用户消息失败")

    block, intent = _generate(payload.query)
    reply = block.get("title") or "已生成板块"
    metadata = json.dumps({"block": block, "intent": intent}, ensure_ascii=False)
    is_first = last_seq < 0
    if not chat_client.add_message(
        conv_id, "assistant", reply, last_seq + 2, metadata=metadata,
        title=payload.query[:30] if is_first else "",
    ).get("success"):
        raise HTTPException(status_code=503, detail="写入助手消息失败")

    if is_first:
        chat_client.update_session(conv_id, title=payload.query[:30])

    return {"success": True, "block": block, "intent": intent, "reply": reply, "conversationId": conv_id}


# ─────────────────────────── 无状态生成 + 专题 ───────────────────────────

class TopicGenerateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    query: str = Field(min_length=2, max_length=500)
    title: str = Field(default="", max_length=200)


@router.post("/generate")
def generate_block(payload: TopicGenerateRequest, request: Request):
    block, intent = _generate(payload.query)
    return {"success": True, "block": block, "intent": intent}


class TopicSaveRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: str = Field(default="", max_length=64)
    title: str = Field(default="未命名专题", max_length=200)
    blocks: list[dict] = Field(default_factory=list)


def _ensure_dir() -> None:
    os.makedirs(TOPIC_DIR, exist_ok=True)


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


@router.post("/save")
def save_topic(payload: TopicSaveRequest, request: Request):
    _ensure_dir()
    now = datetime.now().isoformat(timespec="seconds")
    if payload.id:
        topic_id = payload.id
        existing = _read_topic(topic_id)
        created_at = existing.get("createdAt", now) if existing else now
    else:
        topic_id = f"tpc_{uuid.uuid4().hex[:12]}"
        created_at = now
    document = {"id": topic_id, "title": payload.title, "blocks": payload.blocks,
                "createdAt": created_at, "updatedAt": now}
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
            items.append({"id": doc.get("id"), "title": doc.get("title"),
                          "blockCount": len(doc.get("blocks", [])),
                          "createdAt": doc.get("createdAt"),
                          "updatedAt": doc.get("updatedAt")})
        except Exception:
            continue
    items.sort(key=lambda item: item.get("updatedAt") or item.get("createdAt") or "", reverse=True)
    return {"success": True, "total": len(items), "topics": items}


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
    path = os.path.join(TOPIC_DIR, f"{topic_id}.json")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="专题不存在")
    os.remove(path)
    return {"success": True, "message": "专题已删除"}


# 启动时加载已生成的动态指标
_load_dynamic()
