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


# 投影时优先保留的关键列名特征（经纬度、序号、阵营、时间、度量等）
_PROJECTION_KEY_TOKENS = (
    "lng", "lon", "long", "lat", "latitude", "seq", "faction", "time",
    "date", "radius", "status", "measure", "path", "group", "name",
)


def _select_projection_columns(
    columns: list[Any],
    max_columns: int,
    geo_fields: dict[str, Any] | None = None,
) -> tuple[list[str], list[str]]:
    """按关键角色列优先、原始顺序输出，选出投影要保留的列并返回被省略列。"""
    raw = [str(c) for c in columns]
    if max_columns <= 0 or len(raw) <= max_columns:
        return raw, []
    prioritized: list[str] = []
    for key in ("lng", "lat", "name", "group", "seq", "time", "type"):
        col = str((geo_fields or {}).get(key) or "")
        if col and col in raw and col not in prioritized:
            prioritized.append(col)
    for col in raw:
        low = col.lower()
        if col in prioritized:
            continue
        if any(token in low for token in _PROJECTION_KEY_TOKENS):
            prioritized.append(col)
    for col in raw:
        if col not in prioritized:
            prioritized.append(col)
    kept_set = set(prioritized[:max_columns])
    kept = [col for col in raw if col in kept_set]
    omitted = [col for col in raw if col not in kept_set]
    return kept, omitted


def project_topic_block(
    block: dict[str, Any] | None,
    max_rows: int = 5,
    *,
    sql_max_chars: int | None = None,
    max_columns: int | None = None,
) -> dict[str, Any] | None:
    """把上一专题板块投影成给大模型参考的受控轻量结构（按字段预算裁剪并带截断标记）。"""
    if not isinstance(block, dict):
        return None
    try:
        import topic_config as _cfg
        if sql_max_chars is None:
            sql_max_chars = int(_cfg.TOPIC_ROUTER_PREVIOUS_SQL_MAX_CHARS)
        if max_columns is None:
            max_columns = int(_cfg.TOPIC_ROUTER_PREVIOUS_MAX_COLUMNS)
        marker = _cfg.TRUNCATION_MARKER
    except Exception:  # noqa: BLE001
        sql_max_chars = 1500 if sql_max_chars is None else sql_max_chars
        max_columns = 20 if max_columns is None else max_columns
        marker = "…（已截断）"
    query_spec = block.get("querySpec") or {}
    if not isinstance(query_spec, dict):
        query_spec = {}
    rows = block.get("rows") if isinstance(block.get("rows"), list) else []
    geo_points = block.get("geoPoints") if isinstance(block.get("geoPoints"), list) else []
    mapping = query_spec.get("resultMapping") if isinstance(query_spec.get("resultMapping"), dict) else {}
    geo_fields = mapping.get("geoFields") if isinstance(mapping.get("geoFields"), dict) else {}
    columns, omitted_columns = _select_projection_columns(
        block.get("columns") or [], max(1, int(max_columns)), geo_fields,
    )
    raw_sql = str(query_spec.get("sql") or "")
    sql_truncated = len(raw_sql) > max(0, int(sql_max_chars))
    sql_text = raw_sql[:max(0, int(sql_max_chars))].rstrip() + marker if sql_truncated else raw_sql
    params = query_spec.get("params") if isinstance(query_spec.get("params"), dict) else {}
    truncated_fields: list[str] = []
    if sql_truncated:
        truncated_fields.append("sql")
        logger.info(
            "上一板块投影 SQL 已截断: block=%s, original=%s, limit=%s",
            block.get("id"), len(raw_sql), sql_max_chars,
        )
    if omitted_columns:
        truncated_fields.append("columns")
        logger.info(
            "上一板块投影列已裁剪: block=%s, omitted=%s, names=%s",
            block.get("id"), len(omitted_columns), omitted_columns[:20],
        )
    projection: dict[str, Any] = {
        "blockId": block.get("id", ""),
        "title": block.get("title", ""),
        "type": block.get("type", ""),
        "template": block.get("template", ""),
        "dimension": params.get("dimension", ""),
        "metric": query_spec.get("metric", ""),
        "question": query_spec.get("question", ""),
        "sqlSource": query_spec.get("sqlSource", ""),
        "sql": sql_text,
        "params": params,
        "columns": columns,
        "columnsOmitted": len(omitted_columns),
        "rowSample": [
            {k: str(v)[:30] for k, v in list(r.items())[:8]}
            for r in rows[:max_rows] if isinstance(r, dict)
        ],
        "rowCount": len(rows) if rows else len(geo_points),
    }
    if truncated_fields:
        projection["truncatedFields"] = truncated_fields
    return projection


def project_topic_cards(
    blocks: list[dict[str, Any]] | None,
    *,
    max_count: int | None = None,
    question_max_chars: int = 60,
) -> list[dict[str, Any]]:
    """把会话可见卡片投影为带稳定编号的紧凑目录，供路由按编号/标题选择修订目标。

    编号只覆盖主看板可见卡片（地图块已独立到地图页，不参与卡片编号），与前端徽标同源；
    超出数量上限的卡片被裁剪并记录日志，不改变已保留卡片的编号。
    """
    try:
        import topic_config as _cfg
        if max_count is None:
            max_count = int(_cfg.TOPIC_ROUTER_CARDS_MAX_COUNT)
        marker = _cfg.TRUNCATION_MARKER
    except Exception:  # noqa: BLE001
        max_count = 60 if max_count is None else max_count
        marker = "…（已截断）"
    max_count = max(1, int(max_count))
    items = [
        b for b in (blocks or [])
        if isinstance(b, dict) and str(b.get("type") or "") != "map"
    ]
    if len(items) > max_count:
        logger.info("专题路由卡片目录已截断: 总数=%s, 上限=%s", len(items), max_count)
    catalog: list[dict[str, Any]] = []
    for idx, block in enumerate(items[:max_count]):
        query_spec = block.get("querySpec") if isinstance(block.get("querySpec"), dict) else {}
        params = query_spec.get("params") if isinstance(query_spec.get("params"), dict) else {}
        question = str(query_spec.get("question") or "")
        if len(question) > question_max_chars:
            question = question[:question_max_chars].rstrip() + marker
        catalog.append({
            "no": idx + 1,
            "blockId": str(block.get("id") or ""),
            "title": str(block.get("title") or ""),
            "type": str(block.get("type") or ""),
            "template": str(block.get("template") or block.get("type") or ""),
            "dimension": str(params.get("dimension") or ""),
            "metric": str(query_spec.get("metric") or ""),
            "question": question,
        })
    return catalog


def fit_projection_json(projection: dict[str, Any] | None, max_chars: int) -> str:
    """在字符预算内序列化投影对象，逐级裁剪字段值但始终保持 JSON 合法。"""
    if not projection:
        return ""
    try:
        import topic_config as _cfg
        marker = _cfg.TRUNCATION_MARKER
    except Exception:  # noqa: BLE001
        marker = "…（已截断）"
    data = dict(projection)
    text = json.dumps(data, ensure_ascii=False)
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    trimmed: list[str] = list(data.get("truncatedFields") or [])

    def _mark(field: str) -> None:
        if field not in trimmed:
            trimmed.append(field)

    # 1. 去掉样例行
    if data.get("rowSample"):
        data["rowSample"] = []
        _mark("rowSample")
        text = json.dumps(data, ensure_ascii=False)
    # 2. 逐级缩短 SQL
    if len(text) > max_chars and isinstance(data.get("sql"), str) and data["sql"]:
        current = str(data["sql"])
        while len(text) > max_chars and current:
            overflow = len(text) - max_chars
            keep = max(0, len(current) - max(40, overflow + len(marker) + 2))
            if keep >= len(current):
                break
            current = current[:keep].rstrip() + marker if keep > 0 else marker
            data["sql"] = current
            _mark("sql")
            text = json.dumps(data, ensure_ascii=False)
    # 3. 逐级减少列信息
    if len(text) > max_chars and data.get("columns"):
        columns = list(data.get("columns") or [])
        while len(text) > max_chars and columns:
            remove_count = max(1, len(columns) // 3)
            columns = columns[:-remove_count]
            data["columns"] = columns
            data["columnsOmitted"] = int(data.get("columnsOmitted") or 0) + remove_count
            _mark("columns")
            text = json.dumps(data, ensure_ascii=False)
    if len(text) > max_chars:
        data["projectionTruncated"] = True
        data["truncatedFields"] = trimmed
        text = json.dumps(data, ensure_ascii=False)
        logger.info(
            "上一板块投影超过字符预算仍保留完整 JSON: length=%s, limit=%s",
            len(text), max_chars,
        )
    elif trimmed:
        data["truncatedFields"] = trimmed
        text = json.dumps(data, ensure_ascii=False)
    return text
