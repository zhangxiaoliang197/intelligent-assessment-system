"""文件定位：qa-service 专题定制模块的统一配置与词表中心。

作用：
    1. 集中管理专题定制模块的全部可调预算、行数上限、超时、重试与模板阈值；
    2. 支持通过环境变量覆盖默认值，解析时做类型与范围校验，非法值回落默认并打印警告日志；
    3. 加载可选外部词表（config/topic_lexicon.json）并与内置默认词表合并，无文件也可运行；
    4. 以只读模块属性方式供各专题子模块按需读取，不改变既有函数签名。
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
from typing import Any

logger = logging.getLogger("topic.config")

# 统一截断标记：上下文、结果与投影发生裁剪时追加，避免静默截断
TRUNCATION_MARKER = "…（已截断）"


def _read_int(
    name: str,
    default: int,
    *,
    minimum: int = 1,
    maximum: int | None = None,
    aliases: tuple[str, ...] = (),
) -> int:
    """读取整数环境变量，非法或越界时回落默认值并打印警告日志。"""
    raw = os.getenv(name)
    if raw is None:
        for alias in aliases:
            raw = os.getenv(alias)
            if raw is not None:
                break
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("专题配置 %s=%r 不是合法整数，已回落默认值 %s", name, raw, default)
        return default
    if value < minimum or (maximum is not None and value > maximum):
        logger.warning(
            "专题配置 %s=%s 超出允许范围 [%s, %s]，已回落默认值 %s",
            name, value, minimum, maximum if maximum is not None else "无上限", default,
        )
        return default
    return value


def _read_str(name: str, default: str = "") -> str:
    """读取字符串环境变量，空串时回落默认值。"""
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip()
    return value if value else default


def _read_bool(name: str, default: bool) -> bool:
    """读取布尔环境变量（true/false/1/0/yes/no/on/off），非法值回落默认并告警。"""
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    logger.warning("专题配置 %s=%r 不是合法布尔值，已回落默认值 %s", name, raw, default)
    return default


def _read_float(
    name: str,
    default: float,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    """读取浮点环境变量，非法或越界时回落默认值并打印警告日志。"""
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning("专题配置 %s=%r 不是合法数值，已回落默认值 %s", name, raw, default)
        return default
    if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
        logger.warning(
            "专题配置 %s=%s 超出允许范围 [%s, %s]，已回落默认值 %s",
            name, value, minimum if minimum is not None else "无下限",
            maximum if maximum is not None else "无上限", default,
        )
        return default
    return value


# ── 候选表与字段上下文预算 ──
TOPIC_TABLE_CONTEXT_MAX_TABLES = _read_int("TOPIC_TABLE_CONTEXT_MAX_TABLES", 30, minimum=1, maximum=500)
TOPIC_TABLE_CONTEXT_MAX_CHARS = _read_int("TOPIC_TABLE_CONTEXT_MAX_CHARS", 16000, minimum=1000, maximum=200000)
TOPIC_TABLE_MAX_FIELDS = _read_int("TOPIC_TABLE_MAX_FIELDS", 60, minimum=1, maximum=2000)
TOPIC_FIELD_DESC_MAX_CHARS = _read_int("TOPIC_FIELD_DESC_MAX_CHARS", 200, minimum=10, maximum=2000)
TOPIC_INDEX_TTL_SECONDS = _read_int("TOPIC_INDEX_TTL_SECONDS", 60, minimum=0, maximum=86400)
TOPIC_ROUTE_TABLE_BOOST = _read_int("TOPIC_ROUTE_TABLE_BOOST", 30, minimum=0, maximum=1000)

# ── SQL 生成与重试预算 ──
TOPIC_SQL_LLM_MAX_TOKENS = _read_int("TOPIC_SQL_LLM_MAX_TOKENS", 8000, minimum=256, maximum=128000)
TOPIC_SQL_LLM_MAX_TOKENS_CEILING = _read_int(
    "TOPIC_SQL_LLM_MAX_TOKENS_CEILING", 12000, minimum=256, maximum=128000,
)
TOPIC_SQL_LLM_TIMEOUT = _read_int("TOPIC_SQL_LLM_TIMEOUT", 60, minimum=5, maximum=600)

# ── 专题大模型推理开关 ──
# 专题模块只需要结构化输出（SQL/路由 JSON/文字总结），默认关闭思考链，避免推理 token
# 挤占 max_tokens 导致空返回、截断重试与单轮耗时暴涨；需要深度推理时可设 enabled
TOPIC_LLM_THINKING = _read_str("TOPIC_LLM_THINKING", "disabled").lower()
if TOPIC_LLM_THINKING not in ("enabled", "disabled", "default"):
    logger.warning(
        "专题配置 TOPIC_LLM_THINKING=%r 不是合法值（enabled/disabled/default），已回落 disabled",
        TOPIC_LLM_THINKING,
    )
    TOPIC_LLM_THINKING = "disabled"
# 内网 OpenAI 兼容服务可能不接受 thinking 字段，可用 LLM_SEND_THINKING=false 关闭注入
TOPIC_LLM_SEND_THINKING = _read_bool("LLM_SEND_THINKING", True)


def llm_thinking_payload() -> dict[str, str] | None:
    """返回需要注入到大模型请求体的 thinking 字段；不需要注入时返回 None。"""
    if not TOPIC_LLM_SEND_THINKING:
        return None
    if TOPIC_LLM_THINKING not in ("enabled", "disabled"):
        return None
    return {"type": TOPIC_LLM_THINKING}
TOPIC_SQL_EXEC_TIMEOUT = _read_int("TOPIC_SQL_EXEC_TIMEOUT", 30, minimum=1, maximum=600)
TOPIC_SQL_MAX_ATTEMPTS = _read_int("TOPIC_SQL_MAX_ATTEMPTS", 3, minimum=1, maximum=10)
TOPIC_SQL_MEMORY_MAX_CHARS = _read_int("TOPIC_SQL_MEMORY_MAX_CHARS", 5000, minimum=100, maximum=100000)
TOPIC_SQL_EXTRA_MAX_CHARS = _read_int("TOPIC_SQL_EXTRA_MAX_CHARS", 3000, minimum=100, maximum=100000)
TOPIC_SQL_ERROR_MAX_CHARS = _read_int("TOPIC_SQL_ERROR_MAX_CHARS", 2000, minimum=100, maximum=100000)
TOPIC_SQL_PREVIOUS_SQL_MAX_CHARS = _read_int(
    "TOPIC_SQL_PREVIOUS_SQL_MAX_CHARS", 4000, minimum=100, maximum=100000,
)
TOPIC_SQL_PREVIOUS_NOTE_MAX_CHARS = _read_int(
    "TOPIC_SQL_PREVIOUS_NOTE_MAX_CHARS", 1200, minimum=100, maximum=100000,
)

# ── 意图路由上下文预算 ──
TOPIC_ROUTER_MAX_TOKENS = _read_int("TOPIC_ROUTER_MAX_TOKENS", 2000, minimum=128, maximum=64000)
TOPIC_ROUTER_MAX_TOKENS_CEILING = _read_int(
    "TOPIC_ROUTER_MAX_TOKENS_CEILING", 4000, minimum=128, maximum=64000,
)
TOPIC_ROUTER_LLM_TIMEOUT = _read_int("TOPIC_ROUTER_LLM_TIMEOUT", 40, minimum=5, maximum=600)
TOPIC_ROUTER_REPLY_MAX_CHARS = _read_int("TOPIC_ROUTER_REPLY_MAX_CHARS", 2000, minimum=50, maximum=20000)
TOPIC_ROUTER_SUMMARY_MAX_CHARS = _read_int("TOPIC_ROUTER_SUMMARY_MAX_CHARS", 1200, minimum=100, maximum=50000)
TOPIC_ROUTER_HISTORY_MAX_CHARS = _read_int("TOPIC_ROUTER_HISTORY_MAX_CHARS", 4000, minimum=100, maximum=50000)
TOPIC_ROUTER_MEMORY_MAX_CHARS = _read_int("TOPIC_ROUTER_MEMORY_MAX_CHARS", 4000, minimum=100, maximum=50000)
TOPIC_ROUTER_PREVIOUS_MAX_CHARS = _read_int("TOPIC_ROUTER_PREVIOUS_MAX_CHARS", 3000, minimum=100, maximum=50000)
TOPIC_ROUTER_PREVIOUS_SQL_MAX_CHARS = _read_int(
    "TOPIC_ROUTER_PREVIOUS_SQL_MAX_CHARS", 1500, minimum=50, maximum=50000,
)
TOPIC_ROUTER_PREVIOUS_MAX_COLUMNS = _read_int(
    "TOPIC_ROUTER_PREVIOUS_MAX_COLUMNS", 20, minimum=1, maximum=200,
)
# 会话卡片目录预算：控制注入路由提示词的卡片数量与字符数，避免卡片多时撑爆上下文
TOPIC_ROUTER_CARDS_MAX_COUNT = _read_int(
    "TOPIC_ROUTER_CARDS_MAX_COUNT", 60, minimum=1, maximum=500,
)
TOPIC_ROUTER_CARDS_MAX_CHARS = _read_int(
    "TOPIC_ROUTER_CARDS_MAX_CHARS", 3000, minimum=100, maximum=50000,
)
TOPIC_ROUTER_NORMALIZED_QUESTION_MAX_CHARS = _read_int(
    "TOPIC_ROUTER_NORMALIZED_QUESTION_MAX_CHARS", 1000, minimum=50, maximum=10000,
)
TOPIC_ROUTER_DISPLAY_TITLE_MAX_CHARS = _read_int(
    "TOPIC_ROUTER_DISPLAY_TITLE_MAX_CHARS", 60, minimum=4, maximum=500,
)
TOPIC_ROUTER_RAW_OUTPUT_MAX_CHARS = _read_int(
    "TOPIC_ROUTER_RAW_OUTPUT_MAX_CHARS", 2500, minimum=200, maximum=50000,
)
TOPIC_ROUTER_RULE_EVIDENCE_MAX_CHARS = _read_int(
    "TOPIC_ROUTER_RULE_EVIDENCE_MAX_CHARS", 800, minimum=100, maximum=10000,
)
TOPIC_PREVIOUS_QUESTION_MAX_CHARS = _read_int(
    "TOPIC_PREVIOUS_QUESTION_MAX_CHARS", 500, minimum=20, maximum=10000,
)

# ── 结果行数与点位数上限 ──
TOPIC_DEFAULT_MAX_ROWS = _read_int(
    "TOPIC_DEFAULT_MAX_ROWS", 500, minimum=1, maximum=100000, aliases=("TOPIC_MAX_ROWS",),
)
TOPIC_MAP_MAX_POINTS = _read_int("TOPIC_MAP_MAX_POINTS", 2000, minimum=1, maximum=200000)
TOPIC_CUSTOM_SQL_MAX_ROWS = _read_int("TOPIC_CUSTOM_SQL_MAX_ROWS", 1000, minimum=1, maximum=100000)
TOPIC_CUSTOM_SQL_MAP_MAX_POINTS = _read_int(
    "TOPIC_CUSTOM_SQL_MAP_MAX_POINTS", 2000, minimum=1, maximum=200000,
)
TOPIC_PREVIEW_ROW_LIMIT = _read_int("TOPIC_PREVIEW_ROW_LIMIT", 20, minimum=1, maximum=500)
TOPIC_PREVIEW_TIMEOUT = _read_int("TOPIC_PREVIEW_TIMEOUT", 10, minimum=1, maximum=600)
TOPIC_INFER_SAMPLE_ROWS = _read_int("TOPIC_INFER_SAMPLE_ROWS", 500, minimum=1, maximum=100000)

# ── 文字总结（指标结果的文字化展示）生成预算 ──
TOPIC_SUMMARY_LLM_TIMEOUT = _read_int("TOPIC_SUMMARY_LLM_TIMEOUT", 40, minimum=5, maximum=600)
TOPIC_SUMMARY_LLM_MAX_TOKENS = _read_int("TOPIC_SUMMARY_LLM_MAX_TOKENS", 1200, minimum=64, maximum=128000)
TOPIC_SUMMARY_MAX_CHARS = _read_int("TOPIC_SUMMARY_MAX_CHARS", 600, minimum=50, maximum=20000)
TOPIC_SUMMARY_INPUT_ROWS = _read_int("TOPIC_SUMMARY_INPUT_ROWS", 40, minimum=1, maximum=500)
TOPIC_SUMMARY_CELL_MAX_CHARS = _read_int("TOPIC_SUMMARY_CELL_MAX_CHARS", 60, minimum=5, maximum=500)

# ── 层级展开（父级维度下展开子级）结果预算 ──
TOPIC_EXPAND_MAX_ROWS = _read_int("TOPIC_EXPAND_MAX_ROWS", 1000, minimum=1, maximum=10000)

# ── SQL Harness（事实接地 + 静态校验 + 修复） ──
TOPIC_SQL_HARNESS_ENABLED = _read_bool("TOPIC_SQL_HARNESS_ENABLED", True)
TOPIC_SCHEMA_ENUM_MAX_VALUES = _read_int("TOPIC_SCHEMA_ENUM_MAX_VALUES", 30, minimum=1, maximum=500)
TOPIC_SCHEMA_ENUM_SAMPLE_LIMIT = _read_int("TOPIC_SCHEMA_ENUM_SAMPLE_LIMIT", 31, minimum=2, maximum=1000)
TOPIC_SCHEMA_ENUM_MAX_COLUMNS = _read_int("TOPIC_SCHEMA_ENUM_MAX_COLUMNS", 40, minimum=1, maximum=500)
TOPIC_SCHEMA_ENUM_TIMEOUT = _read_int("TOPIC_SCHEMA_ENUM_TIMEOUT", 3, minimum=1, maximum=60)
TOPIC_SCHEMA_ENUM_CACHE_TTL = _read_int("TOPIC_SCHEMA_ENUM_CACHE_TTL", 600, minimum=0, maximum=86400)
TOPIC_SQL_SCHEMA_REPAIR_MAX_ATTEMPTS = _read_int(
    "TOPIC_SQL_SCHEMA_REPAIR_MAX_ATTEMPTS", 2, minimum=0, maximum=5,
)
TOPIC_ZERO_ROW_DIAG_MAX_COLUMNS = _read_int("TOPIC_ZERO_ROW_DIAG_MAX_COLUMNS", 5, minimum=1, maximum=20)

# ── 比率指标口径静态校验与结果越界防护 ──
TOPIC_METRIC_GUARD_ENABLED = _read_bool("TOPIC_METRIC_GUARD_ENABLED", True)
TOPIC_RATIO_RESULT_GUARD_ENABLED = _read_bool("TOPIC_RATIO_RESULT_GUARD_ENABLED", True)
TOPIC_RATIO_MAX_PERCENT = _read_float("TOPIC_RATIO_MAX_PERCENT", 100.0, minimum=1.0, maximum=100000.0)
TOPIC_RATIO_TOLERANCE = _read_float("TOPIC_RATIO_TOLERANCE", 0.5, minimum=0.0, maximum=100.0)
TOPIC_RATIO_REPAIR_SUGGEST_MAX = _read_int(
    "TOPIC_RATIO_REPAIR_SUGGEST_MAX", 6, minimum=1, maximum=50,
)

# ── 规则兜底、模板与展示阈值 ──
TOPIC_TOP_N_MAX = _read_int("TOPIC_TOP_N_MAX", 200, minimum=1, maximum=10000)
TOPIC_AUTO_PIE_MAX_SLICES = _read_int("TOPIC_AUTO_PIE_MAX_SLICES", 12, minimum=1, maximum=1000)
TOPIC_EXPLICIT_PIE_MAX_SLICES = _read_int("TOPIC_EXPLICIT_PIE_MAX_SLICES", 50, minimum=1, maximum=10000)
TOPIC_TABLE_MIN_COLUMNS = _read_int("TOPIC_TABLE_MIN_COLUMNS", 5, minimum=2, maximum=100)
# 雷达图可读性阈值：维度（数值列）最少数量与系列（行数）最多数量，超出时模板降级柱状图
TOPIC_RADAR_MIN_INDICATORS = _read_int("TOPIC_RADAR_MIN_INDICATORS", 2, minimum=2, maximum=50)
TOPIC_RADAR_MAX_SERIES = _read_int("TOPIC_RADAR_MAX_SERIES", 8, minimum=1, maximum=100)
# 散点图自动分组着色阈值：文本列取值种类在 2~该值之间且少于行数时才启用分组图例
TOPIC_SCATTER_MAX_SERIES = _read_int("TOPIC_SCATTER_MAX_SERIES", 8, minimum=2, maximum=100)
TOPIC_TITLE_MAX_CHARS = _read_int("TOPIC_TITLE_MAX_CHARS", 32, minimum=4, maximum=200)
TOPIC_FIRST_TITLE_MAX_CHARS = _read_int("TOPIC_FIRST_TITLE_MAX_CHARS", 30, minimum=4, maximum=200)
TOPIC_METADATA_MAX_BLOCKS = _read_int("TOPIC_METADATA_MAX_BLOCKS", 300, minimum=1, maximum=10000)
TOPIC_PARAM_FIELD_LIMIT = _read_int("TOPIC_PARAM_FIELD_LIMIT", 10, minimum=1, maximum=100)

# ── 可选外部词表路径（相对路径基于 qa-service 目录解析，不写死绝对路径） ──
TOPIC_LEXICON_PATH = _read_str("TOPIC_LEXICON_PATH", "")


def clip_text(text: Any, limit: int, *, label: str = "") -> str:
    """按字符预算截断文本并追加统一截断标记，同时记录日志。"""
    raw = str(text if text is not None else "")
    if limit <= 0 or len(raw) <= limit:
        return raw
    logger.info(
        "专题文本已截断: %s, 原长度=%s, 上限=%s",
        label or "文本", len(raw), limit,
    )
    return raw[:limit].rstrip() + TRUNCATION_MARKER


# ─────────────────────────── 词表配置 ───────────────────────────
# 内置默认词表：无外部文件也能运行；外部 topic_lexicon.json 可扩展或覆盖
_DEFAULT_LEXICON: dict[str, Any] = {
    "synonymGroups": [
        ["轨迹", "航迹", "航线", "路线", "路径", "行程", "航程"],
        ["订单", "运单", "单号"],
        ["飞机", "航空器", "战机", "机型", "飞机编号"],
        ["舰船", "船只", "船舶", "舰艇"],
        ["侦察", "侦查", "探测"],
    ],
    "routeQueryKeywords": [
        "轨迹", "航迹", "路线", "路径", "航线", "运送", "运输",
        "行程", "运单", "起点", "终点", "发货", "收货",
    ],
    "dimensionKeywords": {
        "date": ["日期", "每天", "每日", "逐日", "趋势", "走势", "变化", "时间"],
        "type": ["类型", "类别", "种类", "型号", "机型", "机种", "品类", "品种"],
        "base": ["基地", "机场", "区域", "地区", "城市", "站点", "门店"],
    },
    "geo": {
        "lngTokens": ["lng", "lon", "long", "longitude"],
        "latTokens": ["lat", "latitude"],
        "lngWords": ["经度"],
        "latWords": ["纬度"],
        "destHints": ["终点", "目的", "收货", "配送", "dest", "receiver", "customer"],
        "originHints": ["起点", "出发", "发货", "origin", "start", "seller"],
    },
    "nameColumns": ["name", "名称", "title", "标题", "label", "标签"],
    "nameWords": ["city", "城市", "名称", "站点", "name", "地点", "地址", "标签", "title", "label"],
    "route": {
        "groupRoles": [
            "trackgroup", "track_group", "group", "pathgroup", "path_group",
            "routegroup", "route_group", "track", "path", "route",
        ],
        "groupSubjectTokens": [
            "track", "order", "route", "path", "trip", "shipment", "waybill", "express",
            "delivery", "flight", "aircraft", "vehicle", "vessel", "ship", "train",
            "task", "mission", "patrol", "plan", "batch",
        ],
        "groupSubjectWords": [
            "轨迹", "航迹", "订单", "路线", "路径", "行程", "运单", "航班",
            "车次", "架次", "任务", "批次", "运输",
        ],
        "groupSuffixTokens": ["id", "no", "code", "num", "number", "key", "sn"],
        "groupSuffixWords": ["编号", "编码", "单号", "序号"],
        "seqFirstTokens": [
            "seq", "sequence", "seqno", "seq_no", "pointindex", "point_index",
            "idx", "index", "step", "sort", "sortno", "sort_no",
        ],
        "seqWords": ["序号", "顺序", "次序"],
        "timeTokens": ["time", "date", "timestamp", "ts", "datetime"],
        "timeWords": ["时间", "日期"],
        "pointStartWords": ["起点", "起始", "出发", "发货", "起运", "origin", "start", "begin", "source"],
        "pointEndWords": ["终点", "到达", "目的", "收货", "送达", "dest", "end", "target", "finish"],
    },
}

_LEXICON_LOCK = threading.Lock()
_LEXICON_CACHE: dict[str, Any] = {"path": "", "mtime": None, "data": None}


def _resolve_lexicon_path() -> str:
    """解析词表文件路径：优先环境变量，相对路径基于 qa-service 目录。"""
    configured = str(TOPIC_LEXICON_PATH or "").strip()
    if configured:
        if os.path.isabs(configured):
            return configured
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), configured)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "topic_lexicon.json")


def _merge_lexicon(base: Any, extra: Any) -> Any:
    """递归合并词表：列表去重追加，字典逐键合并，标量以外部文件为准。"""
    if isinstance(base, dict) and isinstance(extra, dict):
        merged = copy.deepcopy(base)
        for key, value in extra.items():
            if key in merged:
                merged[key] = _merge_lexicon(merged[key], value)
            else:
                merged[key] = copy.deepcopy(value)
        return merged
    if isinstance(base, list) and isinstance(extra, list):
        merged_list = list(base)
        for item in extra:
            if item not in merged_list:
                merged_list.append(copy.deepcopy(item))
        return merged_list
    return copy.deepcopy(extra)


def get_lexicon() -> dict[str, Any]:
    """返回内置默认词表与外部 topic_lexicon.json 合并后的只读配置结构。"""
    path = _resolve_lexicon_path()
    mtime: float | None = None
    if path and os.path.isfile(path):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            mtime = None
    with _LEXICON_LOCK:
        if (
            _LEXICON_CACHE.get("data") is not None
            and _LEXICON_CACHE.get("path") == path
            and _LEXICON_CACHE.get("mtime") == mtime
        ):
            return _LEXICON_CACHE["data"]
    data = copy.deepcopy(_DEFAULT_LEXICON)
    if path and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                external = json.load(fh)
            if isinstance(external, dict):
                external.pop("_readme", None)
                data = _merge_lexicon(data, external)
                logger.info("专题词表已加载并合并内置默认: %s", path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取专题词表文件失败，使用内置默认词表: path=%s, err=%s", path, exc)
    with _LEXICON_LOCK:
        _LEXICON_CACHE.update({"path": path, "mtime": mtime, "data": data})
    return data


def lexicon_list(section: str, key: str) -> list[str]:
    """读取词表中的字符串列表，缺失时返回空列表。"""
    node: Any = get_lexicon()
    for part in section.split(".") if section else []:
        if isinstance(node, dict):
            node = node.get(part)
        else:
            node = None
            break
    if isinstance(node, dict) and key:
        node = node.get(key)
    if not isinstance(node, list):
        return []
    return [str(item) for item in node if str(item).strip()]
