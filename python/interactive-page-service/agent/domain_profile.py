"""领域简报 —— 把数据源元数据归纳成一段"这批数据讲什么"的中文说明。

定位：替换提示词里写死的军事语境。换库后页面叙事应跟随新数据源的领域，
      而不是被要求硬凑"阵营/敌我/军用大屏"。
作用：供 Planner 与 PageWriter 注入同一份简报，保证规划与写作看到一致的数据画像。

生成策略（两层）：
1. 确定性简报：只用 /export/for-llm 的数据集名称/说明/能力画像，零 LLM、零查库，
   结果可复现，任何异常都不影响生成；
2. LLM 增强：由 ``IPAGE_DOMAIN_PROFILE_LLM=true`` 显式开启，按"数据源 + 数据集结构/描述
   指纹"做进程内缓存，同一数据源只调用一次；调用失败/超时自动回退确定性简报。

缓存随注解变更失效：本模块把清理函数注册到 ``cache_registry``，admin 侧注解保存后
通过现有缓存失效回调即可让简报按新结构重算。
"""
import hashlib
import json
import logging
import threading
from typing import Any, Dict, List, Optional

import config
import cache_registry
from llm_client import call_llm
from agent import semantic_view

logger = logging.getLogger("ipage-service")

# 能力标签的展示顺序（与 profiler 的能力段顺序一致，前端/提示词读起来稳定）
_CAPABILITY_ORDER = ("坐标", "时间", "实体", "归属/阵营", "类别", "状态", "度量")

# 能力画像字段 → 中文标签
_CAP_RULES = {
    "geo": "坐标",
    "time": "时间",
    "affiliation": "归属/阵营",
    "category": "类别",
    "status": "状态",
    "measures": "度量",
}

# 领域简报缓存：指纹 → {"databaseId", "tables", "text"}
_CACHE: Dict[str, Dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()

# 数据集名称最多列举条数（避免简报过长撑大提示词）
_MAX_DATASETS = 8


def _schemas(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    """取出元数据中的数据集结构列表（异常/空数据返回空列表）。"""
    if not isinstance(meta, dict) or not meta.get("success"):
        return []
    data = meta.get("data") or {}
    rows = data.get("schemas") if isinstance(data, dict) else None
    return [s for s in (rows or []) if isinstance(s, dict)]


def _dataset_name(schema: Dict[str, Any]) -> str:
    """数据集展示名（名称 → 表名 → ID）。"""
    return str(schema.get("datasetName") or schema.get("name")
               or schema.get("tableName") or schema.get("datasetId") or "").strip()


def _dataset_id(schema: Dict[str, Any]) -> str:
    """数据集 ID。"""
    return str(schema.get("datasetId") or schema.get("id") or "").strip()


def _profile_of(meta: Dict[str, Any], dataset_id: str) -> Dict[str, Any]:
    """取能力画像（未构建时返回空字典，不主动触发画像）。"""
    profiles = (meta.get("_profiles") or {}).get("byId") or {}
    profile = profiles.get(dataset_id)
    return profile if isinstance(profile, dict) else {}


def _capabilities_of(profile: Dict[str, Any]) -> List[str]:
    """把一个数据集的能力画像转成中文标签列表（按固定顺序）。"""
    cap = profile.get("capabilities") if isinstance(profile, dict) else None
    if not isinstance(cap, dict):
        return []
    tags: List[str] = []
    if (cap.get("geo") or {}).get("lng") and (cap.get("geo") or {}).get("lat"):
        tags.append("坐标")
    if (cap.get("time") or {}).get("column"):
        tags.append("时间")
    if (cap.get("entity") or {}).get("key"):
        tags.append("实体")
    if cap.get("affiliation"):
        tags.append("归属/阵营")
    if cap.get("category"):
        tags.append("类别")
    if cap.get("status"):
        tags.append("状态")
    if cap.get("measures"):
        tags.append("度量")
    return tags


def _fingerprint(meta: Dict[str, Any]) -> str:
    """数据源结构/描述指纹：结构或描述变化即视为不同简报。"""
    fingerprint_src = {
        "databaseId": str(meta.get("databaseId") or meta.get("dataSourceId") or ""),
        "schemas": [
            {
                "id": _dataset_id(schema),
                "name": _dataset_name(schema),
                "description": str(schema.get("description")
                                   or schema.get("businessMeaning") or ""),
                "columns": [
                    str((f or {}).get("name") or (f or {}).get("column") or "")
                    for f in (schema.get("fields") or schema.get("columns") or [])
                    if isinstance(f, dict)
                ],
            }
            for schema in _schemas(meta)
        ],
    }
    text = json.dumps(fingerprint_src, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def build_profile(meta: Dict[str, Any]) -> Dict[str, Any]:
    """确定性领域画像（纯函数、零 LLM、零 IO）。

    Args:
        meta: /export/for-llm 元数据（可含 ``_profiles`` 能力画像）。

    Returns:
        {"line": 一句话概述, "capabilities": [能力标签], "datasets": [数据集说明]}
        数据源不可用时返回空结构（调用方据此不注入简报）。
    """
    schemas = _schemas(meta)
    if not schemas:
        return {"line": "", "capabilities": [], "datasets": []}

    names: List[str] = []
    dataset_lines: List[str] = []
    all_tags: set = set()
    for schema in schemas:
        name = _dataset_name(schema)
        if not name:
            continue
        names.append(name)
        tags = _capabilities_of(_profile_of(meta, _dataset_id(schema)))
        all_tags.update(tags)
        # 多实体组数据集：把分组标签带给页面写作，便于按组叙事/生成筛选
        view = semantic_view.build_semantic_view(schema)
        group_labels = [
            str(group.get("label") or group.get("key") or "").strip()
            for group in (view.get("groups") or [])
            if str(group.get("key") or "").strip() or str(group.get("label") or "").strip()
        ]
        extra = []
        if len(group_labels) > 1:
            extra.append("实体组:" + "/".join(group_labels))
        tag_list = tags + extra
        dataset_lines.append(f"{name}（{'、'.join(tag_list)}）" if tag_list else name)

    if not names:
        return {"line": "", "capabilities": [], "datasets": []}

    shown = names[:_MAX_DATASETS]
    line = f"本数据源共 {len(names)} 个可用数据集：{'、'.join(shown)}"
    if len(names) > _MAX_DATASETS:
        line += " 等"
    capabilities = [tag for tag in _CAPABILITY_ORDER if tag in all_tags]
    return {
        "line": line,
        "capabilities": capabilities,
        "datasets": dataset_lines[: _MAX_DATASETS],
    }


def format_for_prompt(profile: Optional[Dict[str, Any]]) -> str:
    """把领域画像格式化为可注入提示词的中文简报；空画像返回空串。"""
    if not isinstance(profile, dict):
        return ""
    line = str(profile.get("line") or "").strip()
    if not line:
        return ""
    blocks = ["【数据领域简报】", line]
    capabilities = [str(c) for c in (profile.get("capabilities") or []) if str(c).strip()]
    if capabilities:
        blocks.append("可用能力：" + "、".join(capabilities))
    datasets = [str(d) for d in (profile.get("datasets") or []) if str(d).strip()]
    if datasets:
        blocks.append("数据集结构：" + "；".join(datasets))
    blocks.append(
        "叙事要求：页面标题、图表选型与结论只能围绕上述数据本身的领域与维度展开，"
        "不得套用与数据无关的行业术语，也不得臆造数据中不存在的分类维度。"
    )
    return "\n".join(blocks)


def _llm_brief(profile: Dict[str, Any], query: str) -> str:
    """调用一次轻量 LLM 归纳领域概述；失败返回空串由调用方回退。"""
    messages = [
        {"role": "system", "content":
            "你是数据目录分析助手。根据给定的数据集目录，用不超过 120 字的中文概括"
            "这批数据讲什么业务、有哪些自然的分类维度、适合哪类图表与叙事。"
            "只能描述目录中存在的信息，禁止臆造业务或维度。只返回一段纯文本，不要标题。"},
        {"role": "user", "content":
            f"{format_for_prompt(profile)}\n\n用户问题：{query}"},
    ]
    text = call_llm(messages, temperature=0.2, max_tokens=320,
                    thinking_type="disabled")
    return str(text or "").strip()


def build_brief(meta: Dict[str, Any], query: str = "") -> str:
    """生成可直接注入提示词的领域简报（带进程内缓存与降级）。

    缓存键 = 数据源 + 数据集结构/描述指纹；``IPAGE_DOMAIN_PROFILE_LLM`` 关闭时不调用模型，
    只用确定性简报，保证测试与离线环境零延迟、零外部依赖。
    """
    profile = build_profile(meta)
    text = format_for_prompt(profile)
    if not text:
        return ""

    key = _fingerprint(meta)
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
    if cached:
        return str(cached.get("text") or text)

    if not config.IPAGE_DOMAIN_PROFILE_LLM:
        return text

    try:
        enhanced = _llm_brief(profile, query)
    except Exception as exc:  # LLM 不可用属正常降级路径，不影响生成
        logger.warning("领域简报 LLM 增强失败，回退元数据简报: %s", exc)
        enhanced = ""

    if enhanced:
        text = format_for_prompt({**profile, "line": enhanced})

    tables = [_dataset_name(schema) for schema in _schemas(meta)]
    with _CACHE_LOCK:
        _CACHE[key] = {
            "databaseId": str(meta.get("databaseId") or meta.get("dataSourceId") or ""),
            "tables": [t for t in tables if t],
            "text": text,
        }
    return text


def clear_cache(database_id: Optional[str] = None,
                tables: Optional[Any] = None) -> int:
    """清理领域简报缓存（供 cache_registry 回调）。

    Args:
        database_id: 数据源标识；空表示不限
        tables: 发生变更的表名列表；空表示该数据源全量清理

    Returns:
        清理掉的缓存条目数。
    """
    table_set = {
        str(t).strip() for t in (tables or []) if str(t).strip()
    } if tables else set()
    with _CACHE_LOCK:
        if not database_id and not table_set:
            removed = len(_CACHE)
            _CACHE.clear()
            return removed
        removed = 0
        for key in list(_CACHE.keys()):
            entry = _CACHE.get(key) or {}
            if database_id and str(entry.get("databaseId") or "") != str(database_id):
                continue
            if table_set and not (set(entry.get("tables") or []) & table_set):
                continue
            _CACHE.pop(key, None)
            removed += 1
        return removed


cache_registry.register_cache("domain_profile", clear_cache)
