"""上一轮评估结果的加载与投影。

文件定位：qa-service agents 层的会话上下文模块，供结果变换能力使用。
作用：
    1. 从 MySQL 会话消息中读取最近一轮 assistant 结果；
    2. 对结果做轻量投影，只把列名、样例和图表信息交给大模型；
    3. 没有上一轮结果时返回 None，由调用方转成澄清，不做猜测。
说明：
    完整 rawResults 始终留在服务端变换引擎里，避免撑爆模型上下文。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Optional

from chat_client import get_messages

logger = logging.getLogger("evaluation.session_context")


@dataclass
class PreviousResult:
    """上一轮可操作的评估结果。"""

    result: dict[str, Any]
    question: str = ""
    message_id: str = ""
    database_id: str = ""
    database_name: str = ""
    sequence_num: int = 0


def _parse_metadata(metadata: Any) -> dict[str, Any]:
    """解析消息 metadata，兼容字符串和已解析字典。"""
    if isinstance(metadata, dict):
        return metadata
    if not isinstance(metadata, str) or not metadata.strip():
        return {}
    try:
        parsed = json.loads(metadata)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def load_previous_result(session_id: str) -> Optional[PreviousResult]:
    """读取最近一条带结果的 assistant 消息。

    Args:
        session_id: 已规范化的会话 ID。

    Returns:
        PreviousResult；会话不存在、没有 assistant 结果或读取失败时返回 None。
    """
    if not session_id:
        return None
    try:
        resp = get_messages(session_id, limit=8)
    except Exception as exc:
        logger.warning("读取上一轮结果失败: %s", exc)
        return None
    if not resp.get("success"):
        return None

    messages = resp.get("data") or []
    previous_question = ""
    for message in reversed(messages):
        role = str(message.get("role") or "")
        content = str(message.get("content") or "")
        if role == "user":
            previous_question = content
            continue
        if role != "assistant":
            continue
        meta = _parse_metadata(message.get("metadata"))
        result = meta.get("summary") or {}
        if not isinstance(result, dict) or not result:
            continue
        if str(result.get("type") or "") in ("clarification", "error"):
            continue
        return PreviousResult(
            result=result,
            question=previous_question,
            message_id=str(message.get("id") or ""),
            database_id=str(meta.get("databaseId") or ""),
            database_name=str(meta.get("databaseName") or ""),
            sequence_num=int(message.get("sequenceNum") or 0),
        )
    return None


def project_previous_result(previous: PreviousResult, max_rows: int = 20) -> dict[str, Any]:
    """把上一轮结果压缩成给大模型看的投影。

    Args:
        previous: 上一轮结果。
        max_rows: 最多保留的样例行数。

    Returns:
        只包含列名、样例行、图表配置和 SQL 的轻量结构。
    """
    result = previous.result or {}
    rows = result.get("rawResults") or []
    if not isinstance(rows, list):
        rows = []
    columns: list[str] = []
    if rows and isinstance(rows[0], dict):
        columns = [str(key) for key in rows[0].keys()]
    sample = [row for row in rows[:max_rows] if isinstance(row, dict)]

    # 多步分析时，把每一步的中间产物一并投影，避免追问只能看到主结果
    step_results: list[dict[str, Any]] = []
    for item in (result.get("stepResults") or [])[:6]:
        if not isinstance(item, dict):
            continue
        step_rows = item.get("rows")
        if not isinstance(step_rows, list):
            step_rows = []
        step_columns = item.get("columns")
        if not isinstance(step_columns, list) or not step_columns:
            step_columns = (
                [str(key) for key in step_rows[0].keys()]
                if step_rows and isinstance(step_rows[0], dict)
                else []
            )
        step_results.append(
            {
                "stepId": str(item.get("stepId") or ""),
                "tool": str(item.get("tool") or ""),
                "sql": str(item.get("sql") or "")[:600],
                "columns": [str(column) for column in step_columns][:20],
                "rowCount": int(item.get("rowCount") or len(step_rows)),
                "rowsSample": [
                    row for row in step_rows[:3] if isinstance(row, dict)
                ],
                "summary": str(item.get("summary") or "")[:200],
            }
        )

    return {
        "question": previous.question,
        "queryType": result.get("query_type") or result.get("type") or "",
        "columns": columns,
        "rowCount": result.get("totalRows") or len(rows),
        "rowsSample": sample,
        "chartConfig": result.get("chartConfig") or None,
        "generatedSql": str(result.get("generatedSql") or "")[:1000],
        "stepResults": step_results,
        "databaseId": previous.database_id,
        "databaseName": previous.database_name,
    }


def result_columns(result: dict[str, Any]) -> list[str]:
    """读取结果的行列名。"""
    rows = (result or {}).get("rawResults") or []
    if rows and isinstance(rows[0], dict):
        return [str(key) for key in rows[0].keys()]
    return []


def load_previous_topic_block(session_id: str) -> tuple[Optional[dict[str, Any]], str]:
    """读取专题会话最近一条带板块的助手消息。

    返回 (上一板块字典, 上一轮用户问题)；不存在或读取失败时返回 (None, "")。
    """
    if not session_id:
        return None, ""
    try:
        resp = get_messages(session_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取上一专题板块失败: %s", exc)
        return None, ""
    if not resp.get("success"):
        return None, ""
    messages = resp.get("data") or []
    previous_question = ""
    for message in reversed(messages):
        role = str(message.get("role") or "")
        if role == "user":
            if not previous_question:
                previous_question = str(message.get("content") or "")
            continue
        if role != "assistant":
            continue
        meta = _parse_metadata(message.get("metadata"))
        block = meta.get("block")
        # 文本回复与地图图层增量块不是完整看板板块，不能直接作为「上一板块」
        block_type = str((block or {}).get("type") or "").lower() if isinstance(block, dict) else ""
        if isinstance(block, dict) and block and block_type not in ("text", "map_layer"):
            return block, previous_question
    return None, ""


def project_topic_block(block: dict[str, Any] | None, max_rows: int = 5) -> dict[str, Any] | None:
    """把上一专题板块投影成给大模型参考的轻量结构。"""
    if not isinstance(block, dict):
        return None
    query_spec = block.get("querySpec") or {}
    rows = block.get("rows") if isinstance(block.get("rows"), list) else []
    geo_points = block.get("geoPoints") if isinstance(block.get("geoPoints"), list) else []
    return {
        "blockId": block.get("id", ""),
        "title": block.get("title", ""),
        "type": block.get("type", ""),
        "template": block.get("template", ""),
        "metric": query_spec.get("metric", ""),
        "question": query_spec.get("question", ""),
        "sqlSource": query_spec.get("sqlSource", ""),
        "sql": str(query_spec.get("sql") or "")[:600],
        "params": query_spec.get("params") or {},
        "columns": [str(c) for c in (block.get("columns") or [])][:12],
        "rowSample": [
            {k: str(v)[:30] for k, v in list(r.items())[:8]}
            for r in rows[:max_rows] if isinstance(r, dict)
        ],
        "rowCount": len(rows) if rows else len(geo_points),
    }
