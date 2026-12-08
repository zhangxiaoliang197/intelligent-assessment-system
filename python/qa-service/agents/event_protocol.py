"""统一事件协议。

文件定位：qa-service 的 agents 层协议模块，供评估分析流式入口、Skill 执行与后续
Agent 循环共用。

作用：
    定义 step / observation / result / error 四类标准事件的结构与序列化方式；
    为历史事件补齐 schemaVersion 与规范分类（kind），在不删除、不改写现有字段的
    前提下，保证前端与新增 Agent 循环使用同一套事件语义。
"""
from __future__ import annotations

import json
from typing import Any

# 协议版本：结构发生不兼容变更时递增
SCHEMA_VERSION = "1.0"

# 规范事件类型
CANONICAL_KINDS = ("step", "observation", "result", "error")

# 历史事件类型到规范分类的映射；未登记的类型统一归为 other
_LEGACY_KIND_MAP = {
    "step": "step",
    "skill": "step",        # Skill 执行进度沿用步骤语义
    "observation": "observation",
    "result": "result",
    "final": "result",
    "error": "error",
}


def canonical_kind(event_type: str) -> str:
    """把历史事件类型映射为规范分类。

    Args:
        event_type: 事件原本的 type 字段值。

    Returns:
        step / observation / result / error / other 之一。
    """
    return _LEGACY_KIND_MAP.get(str(event_type or "").strip().lower(), "other")


def make_event(kind: str, **payload: Any) -> dict[str, Any]:
    """构造一个规范事件。

    Args:
        kind: 规范事件类型，必须是 CANONICAL_KINDS 之一。
        **payload: 事件业务字段。

    Returns:
        含 type 与 schemaVersion 的事件字典。

    Raises:
        ValueError: 事件类型非法时抛出。
    """
    if kind not in CANONICAL_KINDS:
        raise ValueError(f"未知事件类型: {kind}")
    event: dict[str, Any] = {"type": kind, "schemaVersion": SCHEMA_VERSION}
    event.update(payload)
    return event


def step_event(step: dict[str, Any], *, session_id: str = "", **extra: Any) -> dict[str, Any]:
    """构造执行步骤事件。"""
    payload: dict[str, Any] = {"step": step}
    if session_id:
        payload["session_id"] = session_id
    payload.update(extra)
    return make_event("step", **payload)


def observation_event(tool: str, observation: Any, **extra: Any) -> dict[str, Any]:
    """构造工具观察结果事件（Agent 循环在执行工具后产出）。"""
    return make_event("observation", tool=tool, observation=observation, **extra)


def result_event(
    result: dict[str, Any],
    final_answer: str = "",
    *,
    session_id: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """构造最终结果事件。"""
    payload: dict[str, Any] = {"result": result, "final_answer": final_answer}
    if session_id:
        payload["session_id"] = session_id
    payload.update(extra)
    return make_event("result", **payload)


def error_event(message: str, *, session_id: str = "", **extra: Any) -> dict[str, Any]:
    """构造错误事件。"""
    payload: dict[str, Any] = {"message": message}
    if session_id:
        payload["session_id"] = session_id
    payload.update(extra)
    return make_event("error", **payload)


def normalize_event(event: dict[str, Any]) -> dict[str, Any]:
    """为历史事件补齐协议字段。

    说明：只做增量补充，不删除也不改写原有字段，确保前端无需同步改造。

    Args:
        event: 现有流式事件。

    Returns:
        补齐 schemaVersion 与 kind 的新字典。
    """
    normalized = dict(event or {})
    normalized.setdefault("schemaVersion", SCHEMA_VERSION)
    normalized.setdefault("kind", canonical_kind(str(normalized.get("type") or "")))
    return normalized


def encode_event(event: dict[str, Any]) -> str:
    """把事件序列化为 NDJSON 的一行（含换行符）。

    与现有流式下发格式保持一致，中文不转义，非标准类型自动转字符串。
    """
    return json.dumps(event, ensure_ascii=False, default=str) + "\n"
