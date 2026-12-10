"""
评估分析 API — 多智能体协作流式端点
"""
import json
import logging
import asyncio
import copy
import os
import uuid
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional

from agents.react_workflow import run_react_workflow
from agents.tools import fetch_all_databases
from agents.skill_catalog import (
    SkillCatalogError,
    SkillConflictError,
    SkillNotFoundError,
    SkillPermissionError,
    SkillReadOnlyError,
    SkillStoreUnavailableError,
    create_custom_skill,
    delete_custom_skill,
    get_skill,
    get_custom_catalog_warning,
    load_catalog,
    list_skills,
    recommend_skills,
    skill_availability,
    update_custom_skill,
)
from agents.skill_runner import run_skill_workflow
from agents.geo_artifacts import collect_geo_artifact
from agents.event_protocol import SCHEMA_VERSION
from agents.tool_registry import list_tools as list_agent_tool_specs
from agents.agent_loop import agent_loop_enabled, run_agent_loop
from agents.intent_router import RouteContext, RouterPlanningError, router_enabled
from agents.route_executor import RouteExecutionError, run_evaluation_router
from agents.errors import (
    ACTION_RETRY,
    CAPABILITY_UNAVAILABLE,
    EvaluationError,
    INTERNAL,
    classify_llm_exception,
    clarify_error,
    llm_error,
)
from agents.session_context import load_previous_result

# Phase 1: 多轮对话记忆持久化依赖
from agents.token_budget import (
    TokenUsage,
    allocate_budget,
    calibrated_estimate,
    estimate_tokens,
    load_context_window_from_config,
    should_trigger_memory_compact,
)
from chat_client import (
    get_context as _cs_get_ctx,
    update_context as _cs_update_ctx,
)
from evaluation_metric_query import try_answer_metric_question
from skill_api import skill_actor_from_request
from mcp_client import list_mcp_tools, match_mcp_tool, call_mcp_tool

logger = logging.getLogger("evaluation.api")
_thread_pool = ThreadPoolExecutor(max_workers=8)

# LLM 调用 usage 缓存：最近一次 _sync_llm_call / async_llm_call 的真实 usage。
# 模块级单例，供 Phase 1/2 预算估算与校准使用。
_LAST_LLM_USAGE: Optional["TokenUsage"] = None
_usage_lock = threading.Lock()


def _get_last_llm_usage():
    """获取最近一次 LLM 调用的真实 usage（TokenUsage 或 None）。"""
    with _usage_lock:
        return _LAST_LLM_USAGE


def _set_last_llm_usage(usage) -> None:
    """内部：LLM 调用后更新 usage 缓存。"""
    global _LAST_LLM_USAGE
    with _usage_lock:
        _LAST_LLM_USAGE = usage
_io_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="evaluation-history")

evaluation_router = APIRouter(prefix="/evaluation", tags=["评估分析"])

# ─── MySQL 持久化（替代 evaluation_sessions.json / evaluation_history.json）──
from chat_client import (
    create_session as _cs_create,
    delete_session as _cs_delete,
    get_session as _cs_get,
    add_message as _cs_add_msg,
    get_messages as _cs_get_msgs,
    get_last_seq as _cs_last_seq,
    update_session as _cs_update,
    list_sessions as _cs_list,
    DEFAULT_USER_ID,
)


# ─── Harness 执行框架：自我检测与反馈 ─────────────────────────
_HARNESS_FAIL_KEYWORDS = ("失败", "错误", "不存在", "超时", "异常", "无法")


def _harness_self_check(steps: list[dict], result: dict | None) -> list[dict]:
    """对执行过程做 Harness 自检，返回自检步骤（体现自我检测与反馈闭环）。

    规则化自检不依赖 LLM，保证任何执行都能稳定产出可展示的自检结论：
    逐个校验业务步骤的状态/输出，末尾追加一条综合结论自检。
    """
    checks: list[dict] = []
    for index, step in enumerate(steps):
        base_id = step.get("step", index + 1)
        desc = str(step.get("description") or f"步骤 {index + 1}")
        detail = str(step.get("detail") or "").strip()
        status = str(step.get("status") or "completed")
        warning = False
        if status == "error":
            verdict, feedback = "error", "执行失败，反馈：请检查数据源或输入后重试"
        elif status == "skipped":
            warning = True
            verdict, feedback = "completed", "步骤被跳过，反馈：请确认上游查询是否成功"
        elif not detail:
            verdict, feedback = "error", "缺少输出结果，反馈：疑似执行中断，已标记需修正"
        elif any(kw in detail for kw in _HARNESS_FAIL_KEYWORDS):
            # 回答正文是业务内容，出现“无法/不存在”等词不代表执行失败；
            # 只作为提示，避免把正常降级回答误判为异常。
            warning = True
            verdict, feedback = "completed", "回答包含提示性表述，反馈：请结合上下文核对，不判为失败"
        else:
            verdict, feedback = "completed", "自检通过：输出完整、无异常标记"
        checks.append({
            "step": f"{base_id}-harness",
            "description": f"自检 · {desc}",
            "status": verdict,
            "warning": warning,
            "detail": feedback,
            "harness": True,
            "thinking": "",
            "progress": 100 if verdict == "completed" else 0,
        })

    final_answer = str((result or {}).get("final_answer") or "").strip()
    checks.append({
        "step": "final-harness",
        "description": "自检 · 综合结论",
        "status": "completed" if final_answer else "error",
        "detail": "最终结论已生成，交付完整" if final_answer else "未生成最终结论，反馈：需补充分析步骤",
        "harness": True,
        "thinking": "",
        "progress": 100 if final_answer else 0,
    })
    return checks


# MySQL TEXT 列上限 65535 字节，留出转义余量
_METADATA_MAX_BYTES = 60000
_CONTENT_MAX_BYTES = 60000


def _truncate_by_bytes(text: str, limit: int) -> str:
    """按 UTF-8 字节数截断文本，避免中文写入 TEXT 列时溢出。"""
    raw = str(text or "")
    encoded = raw.encode("utf-8")
    if len(encoded) <= limit:
        return raw
    return encoded[:limit].decode("utf-8", errors="ignore")


def _apply_step_row_limit(metadata: dict, limit: int) -> None:
    """裁剪中间步骤的行样本。

    主结果 rawResults 不在这里裁剪：图表、筛选都直接消费它，
    行数缺失会导致图表统计错误，所以优先牺牲中间步骤的样本行。
    """
    result = metadata.get("summary")
    if not isinstance(result, dict):
        return
    for item in result.get("stepResults") or []:
        if not isinstance(item, dict):
            continue
        step_rows = item.get("rows")
        if isinstance(step_rows, list) and len(step_rows) > limit:
            item["rows"] = step_rows[:limit]
            item["truncated"] = True


def _apply_row_limit(metadata: dict, limit: int) -> None:
    """把主结果与查询结果中的原始行裁剪到指定行数，作为最后兜底。"""
    result = metadata.get("summary")
    if not isinstance(result, dict):
        return
    rows = result.get("rawResults")
    if isinstance(rows, list) and len(rows) > limit:
        result["rawResults"] = rows[:limit]
    for query in result.get("queryResults") or []:
        if not isinstance(query, dict):
            continue
        query_rows = query.get("rows")
        if isinstance(query_rows, list) and len(query_rows) > limit:
            query["rows"] = query_rows[:limit]


def _fit_metadata(metadata: dict) -> str:
    """序列化 metadata，超出 MySQL TEXT 上限时按优先级压缩。

    裁剪顺序：执行思考 → 审计用 schemaContext → 长答案 → 原始行数 → 思考整体丢弃。
    只影响历史持久化，本次流式下发给前端的结果保持完整。

    Args:
        metadata: 待持久化的消息元数据。

    Returns:
        可直接写入 TEXT 列的 JSON 字符串。
    """
    original = json.dumps(metadata, ensure_ascii=False, default=str)
    original_bytes = len(original.encode("utf-8"))
    if original_bytes <= _METADATA_MAX_BYTES:
        return original

    result = metadata.get("summary") if isinstance(metadata.get("summary"), dict) else {}
    steps = metadata.get("executionSteps")
    if not isinstance(steps, list):
        steps = []

    # 1. 执行思考通常最长，先截断
    for step in steps:
        if isinstance(step, dict) and step.get("thinking"):
            step["thinking"] = str(step["thinking"])[:1000]
    text = json.dumps(metadata, ensure_ascii=False, default=str)

    # 2. 去掉仅用于审计的语义上下文
    if len(text.encode("utf-8")) > _METADATA_MAX_BYTES:
        route_plan = result.get("routePlan")
        if isinstance(route_plan, dict):
            route_plan.pop("schemaContext", None)
        text = json.dumps(metadata, ensure_ascii=False, default=str)

    # 3. 截断超长答案
    if len(text.encode("utf-8")) > _METADATA_MAX_BYTES:
        for key in ("final_answer", "analysis"):
            value = result.get(key)
            if isinstance(value, str) and len(value) > 12000:
                result[key] = value[:12000]
        text = json.dumps(metadata, ensure_ascii=False, default=str)

    # 4. 先压缩中间步骤的样本行，保留主结果用于图表与筛选
    for limit in (50, 20, 10, 5, 2, 0):
        if len(text.encode("utf-8")) <= _METADATA_MAX_BYTES:
            break
        _apply_step_row_limit(metadata, limit)
        text = json.dumps(metadata, ensure_ascii=False, default=str)

    # 5. 仍超限：再压缩主结果行数
    for limit in (200, 120, 80, 50, 30, 20, 10, 5, 2, 0):
        if len(text.encode("utf-8")) <= _METADATA_MAX_BYTES:
            break
        _apply_row_limit(metadata, limit)
        text = json.dumps(metadata, ensure_ascii=False, default=str)

    # 6. 仍超限：丢弃执行思考
    if len(text.encode("utf-8")) > _METADATA_MAX_BYTES:
        for step in steps:
            if isinstance(step, dict):
                step.pop("thinking", None)
        text = json.dumps(metadata, ensure_ascii=False, default=str)

    final_bytes = len(text.encode("utf-8"))
    if final_bytes > _METADATA_MAX_BYTES:
        logger.warning(
            f"metadata 压缩后仍超出 TEXT 上限: {original_bytes} -> {final_bytes} 字节"
        )
    else:
        logger.warning(
            f"metadata 超出 TEXT 上限，已压缩: {original_bytes} -> {final_bytes} 字节"
        )
    return text


def _save_session_to_mysql(
    sid: str,
    question: str,
    final_answer: str,
    skill_id: str = "",
    result: Optional[dict] = None,
    steps: Optional[list] = None,
    database_id: str = "",
    database_name: str = "",
    extra_meta: Optional[dict] = None,
):
    """保存评估会话到 MySQL"""
    # 构建 metadata
    import json as _json
    metadata = {
        "resultType": "skill",
        "summary": result or {},
        "skillId": skill_id,
        "databaseId": database_id,
        "databaseName": database_name,
        "executionSteps": steps or [],
    }
    if extra_meta:
        metadata.update(extra_meta)
    meta = _fit_metadata(metadata)

    last_seq = _cs_last_seq(sid)

    # 仅首次消息创建会话并设置标题
    is_first = last_seq == -1
    if is_first:
        _cs_create(sid, "evaluation")

    seq_user = last_seq + 1
    seq_asst = last_seq + 2

    _cs_add_msg(sid, "user", question, seq_user, metadata="")
    # content 同样是 TEXT 列，超长中文必须按字节截断，否则整条消息写入失败，
    # 下一轮追问就读不到上一轮结果。
    _cs_add_msg(sid, "assistant", _truncate_by_bytes(final_answer, _CONTENT_MAX_BYTES),
                seq_asst, metadata=meta)

    # 通过 update_session 显式设置标题（不依赖 addMessage 或 createSession 的 title 参数）
    if is_first:
        title = question[:30] + ("..." if len(question) > 30 else "")
        _cs_update(sid, title=title, summary=title[:200])

    # Phase 1.2: 本轮产物写入记忆（不影响主流程，失败静默吞掉）
    _save_turn_memory(sid, result or {}, seq_asst)


# ============================================================================
# Phase 1: 多轮对话记忆持久化 —— 核心函数
# ============================================================================


# ── 记忆优先级（分档裁剪时先丢低优先级的）────────────────────────────
_MEMORY_PRIORITY_ORDER = ["metric", "data_query", "knowledge_qa", "chart",
                          "geo", "skill", "mcp", "ontology_trace", "ontology_attribution"]
_MEMORY_HIGH_PRIORITY = {"metric", "data_query"}  # 追问"这个指标/刚才的SQL"最常见


def _load_history_dialogue(sid: str, max_rounds: int = 8) -> str:
    """从 MySQL 读取最近 N 轮 user/assistant 消息，拼成 LLM 可读的历史文本。

    每轮的 assistant 消息可能很长（最终答案），截断到 500 字，
    但 metadata.result 里的产物会被 _load_memory_artifacts 单独读取，
    这里只负责对话文本上下文（让 LLM 理解前后轮对话关系）。
    """
    try:
        resp = _cs_get_msgs(sid, limit=max_rounds * 2)
        if not resp.get("success"):
            return ""
    except Exception as e:
        logger.warning(f"加载历史对话失败: {e}")
        return ""

    msgs = resp.get("data") or []
    if not msgs:
        return ""

    lines = []
    for m in msgs:
        role = m.get("role", "")
        content = (m.get("content") or "")[:500]
        if role == "user":
            lines.append(f"用户：{content}")
        elif role == "assistant":
            lines.append(f"助手：{content}")
    return "\n".join(lines)


def _extract_artifacts(turn_result: dict) -> list[dict]:
    """从一轮执行的 result 对象里提取产物摘要。

    丢弃冗长的 rawResults 原始数据行（只留前 10 行样本 + 行数），
    保留对追问最有价值的字段：指标值、SQL、图表标题、地图范围。
    """
    artifacts = []
    r = turn_result or {}

    # 1. 指标计算结果
    for m in (r.get("metricResults") or []):
        artifacts.append({
            "type": "metric",
            "name": m.get("metricName", ""),
            "value": str(m.get("value", ""))[:50],
            "unit": m.get("unit", ""),
            "definition": (m.get("definition") or m.get("description") or "")[:200],
        })

    # 2. 数据查询：优先使用 stepResults（保留每一步的 SQL、列名、样本与行数），
    #    兼容旧结果只有 rawResults（行字典列表）的情况。
    step_results = r.get("stepResults")
    if isinstance(step_results, list) and step_results:
        for item in step_results:
            if not isinstance(item, dict):
                continue
            rows = [row for row in (item.get("rows") or [])[:10] if isinstance(row, dict)]
            if not rows and not item.get("sql"):
                continue
            artifacts.append({
                "type": "data_query",
                "step": str(item.get("stepId") or ""),
                "sql": str(item.get("sql") or "")[:500],
                "columns": [str(c) for c in (item.get("columns") or [])][:12],
                "rows_sample": [
                    {k: str(v)[:30] for k, v in list(row.items())[:10]}
                    for row in rows
                ],
                "rowCount": int(item.get("rowCount") or 0),
            })
    else:
        rows = r.get("rawResults") or []
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            artifacts.append({
                "type": "data_query",
                "sql": str(r.get("generatedSql") or "")[:500],
                "columns": [
                    str(c) for c in (r.get("columns") or [])
                ][:12] or [str(key) for key in list(rows[0].keys())[:12]],
                "rows_sample": [
                    {k: str(v)[:30] for k, v in list(row.items())[:10]}
                    for row in rows[:10] if isinstance(row, dict)
                ],
                "rowCount": int(r.get("totalRows") or len(rows)),
            })

    # 3. 图表配置：chartConfig 可能是单个对象，也可能是列表
    charts = r.get("chartConfig")
    if isinstance(charts, dict):
        charts = [charts]
    if not isinstance(charts, list):
        charts = []
    for c in charts:
        if not isinstance(c, dict):
            continue
        artifacts.append({
            "type": "chart",
            "title": c.get("title", ""),
            "kind": c.get("kind", c.get("type", "")),
            "xAxis": c.get("xAxis", ""),
            "yAxis": c.get("yAxis", ""),
        })

    # 4. 地图产物：范围 + 要素类型
    for g in (r.get("geoArtifacts") or []):
        artifacts.append({
            "type": "geo",
            "bbox": g.get("bbox", []),
            "featureCount": g.get("featureCount", 0),
            "categories": g.get("categories", [])[:4],
        })

    # 5. Skill / MCP / 本体溯源
    if r.get("executedSkillId"):
        artifacts.append({"type": "skill", "skillId": r["executedSkillId"]})
    for m in (r.get("mcpResults") or []):
        artifacts.append({
            "type": "mcp",
            "tool": m.get("tool", ""),
            "summary": (m.get("summary") or m.get("result") or "")[:300],
        })
    if r.get("ontology_trace"):
        artifacts.append({"type": "ontology_trace", "summary": str(r["ontology_trace"])[:300]})
    if r.get("ontology_attribution"):
        artifacts.append({"type": "ontology_attribution", "summary": str(r["ontology_attribution"])[:300]})

    return artifacts


def _format_artifacts_for_prompt(artifacts_by_round: list[dict]) -> str:
    """把 artifact JSON 渲染成 LLM 好读的结构化文本。

    输入：[ {"round": seq_asst, "items": [artifact, ...]}, ... ]
    输出：带轮次标注的中文描述文本。
    """
    if not artifacts_by_round:
        return ""

    sections = []
    for round_block in artifacts_by_round:
        round_num = round_block.get("round", "?")
        items = round_block.get("items", [])
        if not items:
            continue

        section_lines = []
        section_lines.append(f"── 第 {round_num} 轮产物 ──")

        # 按 type 分组
        grouped = {}
        for art in items:
            t = art.get("type", "other")
            grouped.setdefault(t, []).append(art)

        # 优先级排序：metric → data_query → chart → geo → ...
        for priority_type in _MEMORY_PRIORITY_ORDER:
            for art in grouped.get(priority_type, []):
                if priority_type == "metric":
                    line = (f"指标[{art.get('name', '')}] = {art.get('value', '')}"
                            f"{(' ' + art['unit']) if art.get('unit') else ''}")
                    if art.get("definition"):
                        line += f" 口径：{art['definition']}"
                elif priority_type == "data_query":
                    line = f"数据查询 SQL: {art.get('sql', '')}"
                    if art.get("columns"):
                        line += f"\n  列: {', '.join(str(c) for c in art['columns'])}"
                    if art.get("rows_sample"):
                        line += f"\n  样本: {art['rows_sample'][:5]}"
                    line += f"\n  总行数: {art.get('rowCount', 0)}"
                elif priority_type == "chart":
                    line = f"图表 标题: {art.get('title', '')}  类型: {art.get('kind', '')}"
                    if art.get("xAxis"):
                        line += f"  X轴: {art['xAxis']}"
                    if art.get("yAxis"):
                        line += f"  Y轴: {art['yAxis']}"
                elif priority_type == "geo":
                    line = (f"地图 范围: bbox={art.get('bbox', [])}"
                            f"  要素数: {art.get('featureCount', 0)}"
                            f"  类型: {art.get('categories', [])}")
                elif priority_type == "skill":
                    line = f"Skill 执行: {art.get('skillId', '')}"
                elif priority_type == "mcp":
                    line = f"MCP 工具[{art.get('tool', '')}] 结果摘要: {art.get('summary', '')}"
                elif priority_type in ("ontology_trace", "ontology_attribution"):
                    label = "溯源" if priority_type == "ontology_trace" else "归因"
                    line = f"本体{label}: {art.get('summary', '')}"
                else:
                    line = f"{art}"
                section_lines.append(line)

        sections.append("\n".join(section_lines))

    return "\n\n".join(sections)


def _apply_budget(history_text: str, artifacts_text: str, summary_text: str,
                  remaining_budget: int) -> tuple[str, str, str, dict]:
    """按剩余预算分档裁剪，返回裁剪后的 (summary, history, artifacts, debug_info)。

    分档策略（从方案 v2 来）：
      档 1 宽松 ≤70%：完整保留
      档 2 拥挤 70%~90%：history 裁最近 3 轮，artifacts 只保留 metric + data_query
      档 3 紧张 90%~100%：history 丢完只剩 summary，artifacts 只留最近 2 轮的高优类型
      档 4 超限：调用方在 _prepare_budget_and_memory 里触发压缩，这里兜底只留 summary
    """
    used_summary = estimate_tokens(summary_text) if summary_text else 0
    used_history = estimate_tokens(history_text) if history_text else 0
    used_artifacts = estimate_tokens(artifacts_text) if artifacts_text else 0

    total_before = used_summary + used_history + used_artifacts
    debug_info = {
        "budget_remaining": remaining_budget,
        "tokens_before": {"summary": used_summary, "history": used_history,
                          "artifacts": used_artifacts, "total": total_before},
        "trim_applied": False,
    }

    if total_before <= remaining_budget:
        # 档 1：宽松，全保留
        debug_info["tier"] = 1
        return summary_text, history_text, artifacts_text, debug_info

    # 总超了，开始裁剪
    debug_info["trim_applied"] = True

    # summary 最多占 25%（浓缩的，留着最划算）
    summary_budget = int(remaining_budget * 0.25)
    if used_summary > summary_budget and summary_text:
        # summary 自己就超了，截断到 summary_budget / 4.5 ≈ 字数
        keep_chars = max(int(summary_budget * 2.5), 100)
        summary_text = summary_text[:keep_chars] + "…（摘要截断）"
        used_summary = estimate_tokens(summary_text)

    # history 最多占 35%
    history_budget = int(remaining_budget * 0.35) - used_summary
    if history_budget > 0 and used_history > history_budget and history_text:
        # 按轮次从旧到新丢：history_text 是按 "用户/助手" 对组织的，直接按行丢
        lines = history_text.split("\n")
        # 从旧往新丢，直到行数够
        # history_text 的结构是：\n.join(["用户：xxx", "助手：xxx", "用户：xxx", ...])
        # 每轮两条，所以先丢最前面的 pair
        while len(lines) > 4 and estimate_tokens("\n".join(lines)) > history_budget:
            # 每轮 2 条（user + assistant），一起丢
            if len(lines) >= 4:
                lines = lines[2:]
            else:
                break
        history_text = "\n".join(lines)
        used_history = estimate_tokens(history_text)

    # artifacts 占剩下的 40%
    artifacts_budget = max(remaining_budget - used_summary - used_history, 0)
    if artifacts_budget > 0 and used_artifacts > artifacts_budget and artifacts_text:
        # 档 3 策略：只保留 metric + data_query 类型的产物
        # artifacts_text 是 _format_artifacts_for_prompt 的输出，
        # 里面按 type 有标记，直接按字符串里的 "──" 分块
        blocks = artifacts_text.split("\n── ")
        # 只保留包含 metric / data_query / "──" 的块
        kept_blocks = []
        for block in blocks:
            if "指标" in block or "数据查询" in block:
                kept_blocks.append("── " + block if not block.startswith("──") else block)
        artifacts_text = "\n\n".join(kept_blocks) if kept_blocks else ""
        used_artifacts = estimate_tokens(artifacts_text)

    total_after = used_summary + used_history + used_artifacts
    debug_info["tokens_after"] = {"summary": used_summary, "history": used_history,
                                  "artifacts": used_artifacts, "total": total_after}
    debug_info["tier"] = 3 if total_after > remaining_budget else 2
    return summary_text, history_text, artifacts_text, debug_info


def _prepare_budget_and_memory(ctx: RouteContext, query: str,
                               system_prompt_estimate: str = "") -> None:
    """入口函数：读预算 → 加载记忆 → 分档裁剪 → 填 RouteContext。

    此函数在 RouteContext 构造之后、传入 run_evaluation_router 之前调用。
    所有读取/裁剪失败都静默降级（空字符串 + warning 日志），
    不阻断主流程。
    """
    try:
        # 1. context_window 来源
        llm_config = _get_llm_config()
        context_window = load_context_window_from_config(llm_config)

        # 2. 预算分配
        sys_est = estimate_tokens(system_prompt_estimate) if system_prompt_estimate else 1200
        alloc = allocate_budget(context_window, system_prompt_estimate or "SYSTEM", query)

        # 3. 加载记忆（都有 try/except 保护，失败降级为空）
        # 3a. 历史对话文本
        history_text = _load_history_dialogue(ctx.session_id)
        # 3b. 旧轮次 LLM 摘要（来自 ass_chat_context, context_type=summary）
        summary_text = ""
        try:
            ctx_resp = _cs_get_ctx(ctx.session_id, context_type="summary")
            if ctx_resp.get("success"):
                summary_text = (ctx_resp.get("data") or {}).get("content", "") or ""
        except Exception as e:
            logger.debug(f"加载记忆 summary 失败（新会话无数据属正常）: {e}")

        # 3c. artifact JSON → 渲染成结构化文本
        artifacts_text = ""
        try:
            art_resp = _cs_get_ctx(ctx.session_id, context_type="artifact")
            if art_resp.get("success"):
                raw = (art_resp.get("data") or {}).get("content", "") or ""
                if raw:
                    try:
                        artifact_rounds = json.loads(raw)
                        artifacts_text = _format_artifacts_for_prompt(artifact_rounds)
                    except json.JSONDecodeError:
                        logger.warning(f"记忆 artifact JSON 解析失败，跳过")
        except Exception as e:
            logger.debug(f"加载记忆 artifact 失败（新会话无数据属正常）: {e}")

        # 4. 分档裁剪
        if summary_text or history_text or artifacts_text:
            summary_text, history_text, artifacts_text, debug_info = _apply_budget(
                history_text, artifacts_text, summary_text, alloc.remaining_for_memory
            )
            ctx.budget_info = {
                "contextWindow": context_window,
                "remainingForMemory": alloc.remaining_for_memory,
                "responseReserve": alloc.response_reserve,
                **debug_info,
            }
            logger.info(
                f"记忆预算: window={context_window}, tier={debug_info.get('tier')}, "
                f"summary={estimate_tokens(summary_text)}, history={estimate_tokens(history_text)}, "
                f"artifacts={estimate_tokens(artifacts_text)}"
            )

        # 5. 填 RouteContext
        ctx.history_text = history_text
        ctx.memory_artifacts = artifacts_text
        ctx.memory_summary = summary_text

    except Exception as e:
        logger.warning(f"记忆准备失败，降级为无历史模式: {e}")
        ctx.budget_info = {"error": str(e)[:200]}


def _extract_result_from_metadata(metadata_str: str) -> Optional[dict]:
    """从 assistant 消息的 metadata JSON 里提取 result 对象。

    保存时的结构见 _save_session_to_mysql：metadata 里 key 是 "summary"。
    """
    if not metadata_str:
        return None
    try:
        meta = json.loads(metadata_str)
        return meta.get("summary") or {}
    except (json.JSONDecodeError, TypeError):
        return None


def _save_turn_memory(sid: str, turn_result: dict, seq_asst: int) -> None:
    """每轮结束后调用：提取产物 → 写入 artifact JSON → 检查是否触发压缩。

    同步执行，不阻塞流式响应（调用点已经在流式响应结束后）。
    内部所有异常都静默吞掉——记忆写入失败不影响本轮结果。
    """
    if not turn_result:
        return

    try:
        # 1. 提取本轮产物
        new_artifact = _extract_artifacts(turn_result)
        if not new_artifact:
            return  # 本轮没产出值得记忆的内容（比如纯概念问答）

        # 2. 读现有 artifact
        ctx_resp = _cs_get_ctx(sid, context_type="artifact")
        existing_rounds: list = []
        if ctx_resp.get("success"):
            raw = (ctx_resp.get("data") or {}).get("content", "") or ""
            if raw:
                try:
                    existing_rounds = json.loads(raw)
                except json.JSONDecodeError:
                    existing_rounds = []

        # 3. 追加本轮
        existing_rounds.append({"round": seq_asst, "items": new_artifact})

        # 4. 写回
        merged_json = json.dumps(existing_rounds, ensure_ascii=False)
        token_est = estimate_tokens(merged_json)
        _cs_update_ctx(sid, content=merged_json, context_type="artifact",
                       message_range=f"1-{seq_asst}", token_estimate=token_est)

        # 5. 检查是否触发异步压缩
        llm_config = _get_llm_config()
        context_window = load_context_window_from_config(llm_config)
        response_reserve = max(int(context_window / 3), 1024)

        # 读 summary 当前 token
        summary_tokens = 0
        try:
            s_resp = _cs_get_ctx(sid, context_type="summary")
            if s_resp.get("success"):
                summary_tokens = estimate_tokens((s_resp.get("data") or {}).get("content", ""))
        except Exception:
            pass

        if should_trigger_memory_compact(
            artifact_tokens=token_est,
            summary_tokens=summary_tokens,
            history_rounds=len(existing_rounds),
            context_window=context_window,
            response_reserve=response_reserve,
            system_prompt_tokens=1200,
        ):
            logger.info(f"记忆预算触发异步压缩: sid={sid}, rounds={len(existing_rounds)}, "
                        f"artifact_tokens={token_est}")
            asyncio.create_task(_run_memory_compact_async(sid))

    except Exception as e:
        logger.warning(f"保存本轮记忆失败（不影响主流程）: {e}")


async def _run_memory_compact_async(sid: str) -> None:
    """异步压缩：把最旧的轮次产物调 LLM 生成自然语言摘要，
    同时 artifact 里只保留最近 2 轮的原始产物。

    执行顺序：
      1. 读当前 artifact JSON → 至少 4 轮才压缩（3 轮没必要）
      2. 旧轮次（除了最近 2 轮）调 LLM 做结构化摘要
      3. 写摘要到 context_type=summary
      4. artifact 里只保留最近 2 轮原始产物
    """
    try:
        # 1. 读现有 artifact
        art_resp = _cs_get_ctx(sid, context_type="artifact")
        if not art_resp.get("success"):
            return
        raw = (art_resp.get("data") or {}).get("content", "") or ""
        if not raw:
            return
        try:
            all_rounds = json.loads(raw)
        except json.JSONDecodeError:
            return

        if len(all_rounds) < 4:
            return  # 轮次太少，不值得压缩

        keep_recent = 2
        old_rounds = all_rounds[:-keep_recent]
        recent_rounds = all_rounds[-keep_recent:]

        # 2. 旧轮次调 LLM 做摘要（同步，因为我们在 create_task 里，不会阻塞主流程）
        try:
            summary_text = await _llm_summarize_artifacts(old_rounds)
        except Exception as e:
            logger.warning(f"记忆压缩 LLM 调用失败，跳过: {e}")
            return

        if not summary_text:
            return

        # 3. 写 summary
        _cs_update_ctx(sid, content=summary_text, context_type="summary",
                       token_estimate=estimate_tokens(summary_text))

        # 4. artifact 只留最近 keep_recent 轮
        trimmed_json = json.dumps(recent_rounds, ensure_ascii=False)
        _cs_update_ctx(sid, content=trimmed_json, context_type="artifact",
                       message_range=f"LATEST-{keep_recent}",
                       token_estimate=estimate_tokens(trimmed_json))

        logger.info(f"记忆压缩完成: sid={sid}, 保留轮次={keep_recent}, "
                    f"artifact_tokens={estimate_tokens(trimmed_json)}, "
                    f"summary_tokens={estimate_tokens(summary_text)}")

    except Exception as e:
        logger.warning(f"异步记忆压缩异常: {e}")


async def _llm_summarize_artifacts(old_rounds: list[dict]) -> str:
    """调 LLM 把旧轮次产物生成一段不超过 800 字的自然语言总结。"""
    prompt_payload = json.dumps(old_rounds, ensure_ascii=False, indent=2)[:6000]
    system = "你是评估分析系统的会话记忆整理助手。"
    user = (
        f"以下是本会话前几轮产生的分析产物摘要（共 {len(old_rounds)} 轮）：\n\n"
        f"{prompt_payload}\n\n"
        "请用中文生成一段不超过 800 字的总结，涵盖：\n"
        "1. 讨论了哪些主题/指标/问题\n"
        "2. 关键数值结果（指标值、SQL 主要结果）\n"
        "3. 已生成的图表和地图内容（标题、类型、主要要素）\n"
        "4. 发现的主要规律或结论\n\n"
        "只输出总结文本，不要 Markdown 代码块，不要 JSON。"
    )

    # 复用现有 async_llm_call（内部处理 usage）
    result = await async_llm_call(system, user)
    return (result or "").strip()[:1500]


def _delete_session_from_mysql(sid: str) -> bool:
    """从 MySQL 删除评估会话"""
    resp = _cs_delete(sid)
    return resp.get("success", False)


def _normalize_session_id(raw: Optional[str]) -> str:
    """统一会话 ID 为 32 位无连字符格式。

    聊天表（ass_chat_message / ass_chat_history / ass_chat_context）的
    session_id 列长度为 32，而 str(uuid.uuid4()) 带连字符时是 36 位，
    直接落库会触发 “Data too long for column 'session_id'”，导致历史记录
    无法保存、侧边栏始终为空。这里统一转换为 uuid.hex（32 位）。
    """
    value = (raw or "").strip()
    if not value:
        return uuid.uuid4().hex
    try:
        return uuid.UUID(value).hex
    except ValueError:
        # 非标准 UUID（如外部传入的业务 ID）保持原样
        return value


class TokenLimitExceededError(RuntimeError):
    """运行时检测到 LLM 返回 token 超限错误（降级链触发信号）。

    HTTP 400 且错误消息含 "token limit" / "maximum context" / "exceeds" 等关键词时抛出。
    调用方（_run_router_strict）捕获后执行记忆降级重试。
    """

    def __init__(self, message: str, http_code: int = 400):
        super().__init__(message)
        self.http_code = http_code


class EvaluationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    query: str
    session_id: Optional[str] = None
    database_id: str = Field(default="", alias="dataSourceId")
    database_name: str = ""
    attachment_id: Optional[str] = None
    skill_id: Optional[str] = Field(default=None, alias="skillId")
    timeout_seconds: Optional[int] = Field(default=None, ge=30, le=1800, alias="timeoutSeconds")
    ontology_id: Optional[str] = Field(default=None, alias="ontologyId")  # B 阶段：参考本体ID
    # 用户在前端确认过的口径：指标与维度取值。确认值优先于从问题文本推断。
    metric_keys: list[str] = Field(default_factory=list, alias="metricKeys")
    dimensions: dict[str, str] = Field(default_factory=dict)
    # MCP 参数补充后回传：包含原计划、toolId 与用户填写的 arguments
    clarification: Optional[dict] = None


class SkillRecommendRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid", str_strip_whitespace=True)

    query: str
    limit: int = Field(default=3, ge=1, le=10)
    database_id: str = Field(default="", alias="dataSourceId")


class SkillStepInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid", str_strip_whitespace=True)

    id: Optional[str] = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    operation: str = Field(
        default="dataset_query",
        pattern="^(dataset_query|database_overview|table_catalog|table_structure)$",
    )
    dataset_keywords: list[str] = Field(
        min_length=1,
        max_length=12,
        alias="datasetKeywords",
    )
    allow_reuse: bool = Field(default=False, alias="allowReuse")
    dataset_id: Optional[str] = Field(default=None, max_length=128, alias="datasetId")
    dataset_name: Optional[str] = Field(default=None, max_length=160, alias="datasetName")
    depends_on: list[str] = Field(default_factory=list, max_length=12, alias="dependsOn")
    run_if: str = Field(default="all_success", pattern="^(all_success|any_success|always)$", alias="runIf")
    retry_count: int = Field(default=0, ge=0, le=3, alias="retryCount")
    timeout_seconds: int = Field(default=130, ge=5, le=300, alias="timeoutSeconds")
    on_failure: str = Field(default="continue", pattern="^(continue|stop|skip_dependents)$", alias="onFailure")


class SkillOrchestrationInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    mode: str = Field(default="sequential", pattern="^(sequential|dependency)$")
    max_concurrency: int = Field(default=1, ge=1, le=6, alias="maxConcurrency")
    timeout_seconds: int = Field(default=600, ge=30, le=1800, alias="timeoutSeconds")
    failure_policy: str = Field(default="continue", pattern="^(continue|stop)$", alias="failurePolicy")


class SkillVisualizationInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    enabled: bool = False
    preferred_type: str = Field(
        default="auto",
        pattern="^(auto|bar|line|pie)$",
        alias="preferredType",
    )


class SkillCreateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    category: str = Field(min_length=1, max_length=40)
    triggers: list[str] = Field(default_factory=list, max_length=12)
    recommended_questions: list[str] = Field(
        default_factory=list,
        max_length=5,
        alias="recommendedQuestions",
    )
    steps: list[SkillStepInput] = Field(min_length=1, max_length=12)
    output_instruction: str = Field(
        min_length=1,
        max_length=1200,
        alias="outputInstruction",
    )
    owner_id: Optional[str] = Field(default=None, max_length=128, alias="ownerId")
    team_id: Optional[str] = Field(default=None, max_length=128, alias="teamId")
    visibility: Optional[str] = Field(default=None, pattern="^(private|team|public)$")
    status: Optional[str] = Field(default=None, pattern="^(draft|published|archived)$")
    tags: Optional[list[str]] = Field(default=None, max_length=20)
    is_template: Optional[bool] = Field(default=None, alias="isTemplate")
    visualization: SkillVisualizationInput = Field(default_factory=SkillVisualizationInput)
    orchestration: SkillOrchestrationInput = Field(default_factory=SkillOrchestrationInput)


class SkillUpdateRequest(SkillCreateRequest):
    expected_revision: int = Field(ge=1, alias="expectedRevision")


def _get_llm_config():
    import importlib
    main_mod = importlib.import_module('main')
    return main_mod.load_llm_config()


def _open_llm_request(req, *, timeout: int, ssl_ctx):
    """Open an LLM request without silently inheriting a machine-wide proxy.

    API keys must not be sent through an unrelated proxy by default. Deployments
    that intentionally require an HTTP(S) proxy can opt in with
    ``LLM_TRUST_ENV=true``.
    """
    import urllib.request

    trust_setting = os.getenv("LLM_TRUST_ENV", "false").strip().lower()
    trust_env = trust_setting in {"1", "true", "yes", "on"}
    proxy_handler = (
        urllib.request.ProxyHandler()
        if trust_env
        else urllib.request.ProxyHandler({})
    )
    opener = urllib.request.build_opener(
        proxy_handler,
        urllib.request.HTTPSHandler(context=ssl_ctx),
    )
    return opener.open(req, timeout=timeout)


def _compute_safe_max_tokens(system_prompt: str, user_message: str) -> int:
    """每次调 LLM 前计算安全的 max_tokens。

    唯一目的：让 system + user + max_tokens 永远不超模型 context_window，
    防止 HTTP 400 context length exceeded 报错。

    公式：
        可用输出 token = context_window - estimate(system) - estimate(user) - SAFETY_MARGIN
        max_tokens = min(admin 配的 maxTokens, 可用输出 token)

    如果 admin 配的 maxTokens 本身就比可用输出 token 小（正常情况），
    直接用 admin 的值。只有 admin 配大了或者 prompt 特别长时才触发收缩。
    """
    from agents.token_budget import (
        calibrated_estimate,
        estimate_tokens,
        load_context_window_from_config,
    )
    config = _get_llm_config()
    context_window = load_context_window_from_config(config)
    admin_max = int(config.get("maxTokens") or 4096)
    if admin_max <= 0:
        admin_max = 4096

    # 估算当前输入 token 数
    input_tokens = calibrated_estimate(system_prompt) + calibrated_estimate(user_message)
    # SAFETY_MARGIN：留 200 token 安全余量（role 标记、消息分隔等）
    SAFETY_MARGIN = 200
    available = context_window - input_tokens - SAFETY_MARGIN

    if available <= 0:
        # prompt 本身已经超模型窗口了——这种情况只有在 admin 配了很小的 contextWindow
        # 或者 prompt 确实太长（比如带了大量记忆）才会出现，
        # Phase 1.4 的降级链会在规划阶段先拦截，这里保底给个最小值。
        logger.warning(
            "计算 max_tokens 时输入已超窗口: window=%d, input_est=%d, "
            "system_chars=%d, user_chars=%d",
            context_window, input_tokens, len(system_prompt), len(user_message),
        )
        return max(admin_max, 256)  # 保底 256 token 输出上限

    # 正常情况：admin 配的 maxTokens 应该小于 available
    safe_max = min(admin_max, available)
    if safe_max < admin_max:
        logger.info(
            "动态收缩 max_tokens: admin=%d → safe=%d (window=%d, input_est=%d)",
            admin_max, safe_max, context_window, input_tokens,
        )
    return max(safe_max, 256)


def _sync_llm_call(system_prompt: str, user_message: str) -> str:
    import urllib.request
    import urllib.error
    import ssl

    config = _get_llm_config()
    api_key = config.get("apiKey", "")
    api_url = config.get("apiUrl", "https://api.deepseek.com/v1").rstrip("/")
    model = config.get("model", "deepseek-chat")
    temperature = config.get("temperature", 0.7)
    max_tokens = _compute_safe_max_tokens(system_prompt, user_message)

    if not api_key and config.get("type") != "vllm":
        raise llm_error(
            "LLM_NOT_CONFIGURED",
            message="未配置可用的大模型。请在「基础管理 → 大模型配置」中新增并激活模型。",
            detail="active LLM config has empty apiKey",
        )

    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message}
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False
    }).encode("utf-8")

    url = f"{api_url}/chat/completions"
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")

    ca_cert_file = os.getenv("LLM_CA_CERT_FILE") or config.get("caCertPath") or None
    try:
        ssl_ctx = ssl.create_default_context(cafile=ca_cert_file)
    except (OSError, ssl.SSLError) as exc:
        raise llm_error(
            "LLM_TLS_INVALID",
            message="大模型 CA 证书配置无效。请检查证书路径和内容。",
            detail=str(exc)[:300],
        ) from exc

    tls_setting = os.getenv("LLM_TLS_VERIFY", str(config.get("tlsVerify", True))).strip().lower()
    verify_tls = tls_setting not in {"0", "false", "no", "off"}
    if not verify_tls:
        if config.get("type") != "vllm":
            raise llm_error(
                "LLM_TLS_INVALID",
                message="仅内网自签名 vLLM 允许关闭 TLS 校验；公网模型必须校验证书。",
                detail="LLM_TLS_VERIFY=false with non-vllm config",
            )
        logger.warning("TLS certificate verification is disabled for the configured vLLM endpoint")
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE

    try:
        with _open_llm_request(req, timeout=180, ssl_ctx=ssl_ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"] or ""
            # Phase 0.4: 记录 usage（用于预算估算与校准）
            try:
                from agents.token_budget import TokenUsage
                _set_last_llm_usage(TokenUsage.from_openai_response(data))
            except Exception:
                pass
            if not content:
                finish = data["choices"][0].get("finish_reason", "")
                detail = f"maxTokens={max_tokens}, finish_reason={finish}"
                raise llm_error(
                    "LLM_EMPTY_RESPONSE",
                    message=(
                        f"大模型返回空内容（{detail}）。"
                        "请增大 maxTokens 或更换模型。"
                    ),
                    detail=detail,
                )
            return content
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        try:
            err = json.loads(err_body)
            msg = err.get("error", {}).get("message", err_body)
        except Exception:
            msg = err_body
        # Phase 1.4: 检测 token 超限，抛出专用异常触发降级链
        if e.code in (400, 429) and _is_token_limit_error(msg):
            raise TokenLimitExceededError(msg[:500], http_code=e.code)
        raise classify_llm_exception(e) from e
    except EvaluationError:
        raise
    except Exception as e:
        raise classify_llm_exception(e) from e


# Phase 1.4: token 超限错误关键词（各 LLM 兼容）
_TOKEN_LIMIT_KEYWORDS = (
    "token limit", "maximum context", "context length", "context window",
    "exceeds the limit", "too many tokens", "input length",
    "超出", "超过", "上下文", "token", "长度限制",
)


def _is_token_limit_error(message: str) -> bool:
    """判断 LLM HTTP 错误消息是否指向 token 超限。"""
    if not message:
        return False
    lower = message.lower()
    return any(kw in lower or kw in message for kw in _TOKEN_LIMIT_KEYWORDS)


async def async_llm_call(system_prompt: str, user_message: str,
                         on_token=None) -> str:
    """调用 LLM，可选择通过 *on_token* 回调逐个流式传输 token。

    当提供 *on_token* 时，函数内部使用 SSE 流式传输，
    对每个接收到的 token 调用 ``on_token(chunk)``。
    不提供 *on_token* 时，将标准的阻塞调用派发到线程池。

    两种模式均返回完整的响应文本。
    """
    if on_token:
        return await _async_stream_llm_internal(
            system_prompt, user_message, on_token)
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        _thread_pool, _sync_llm_call, system_prompt, user_message)


class McpCallRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    query: str = ""
    tool_id: str = Field(default="", alias="toolId")
    arguments: dict = Field(default_factory=dict)


@evaluation_router.get("/mcp/tools")
async def list_mcp_tools_endpoint(request: Request):
    """列出后台管理系统中已启用的 MCP 工具结构。"""
    skill_actor_from_request(request)
    tools = await asyncio.to_thread(list_mcp_tools)
    return {"success": True, "total": len(tools), "tools": tools}


@evaluation_router.post("/mcp/call")
async def call_mcp_tool_endpoint(payload: McpCallRequest, request: Request):
    """根据用户问题匹配最合适的 MCP 工具并调用，返回结果供前端可视化。"""
    skill_actor_from_request(request)
    tools = await asyncio.to_thread(list_mcp_tools)
    if not tools:
        raise HTTPException(status_code=404, detail="尚未配置可用的 MCP 工具")

    tool = None
    if payload.tool_id:
        tool = next((t for t in tools if t.get("id") == payload.tool_id), None)
    if tool is None:
        tool = await match_mcp_tool(payload.query, tools, async_llm_call)
    if tool is None:
        raise HTTPException(status_code=404, detail="未找到与问题匹配的 MCP 工具")

    result = await asyncio.to_thread(call_mcp_tool, tool, payload.arguments)
    return {
        "success": True,
        "tool": {
            "id": tool.get("id"),
            "name": tool.get("name"),
            "description": tool.get("description"),
            "scenario": tool.get("scenario"),
            "outputSchema": tool.get("outputSchema"),
        },
        "result": result,
    }


@evaluation_router.get("/agent/tools")
async def get_agent_tools(category: str = "", readOnly: bool = False):
    """返回 Agent 工具注册表中登记的能力元数据。

    说明：P0 阶段该接口仅用于诊断与自检，不参与任何业务分流；
    后续 Agent 循环将从同一注册表读取可用能力与只读白名单。

    Args:
        category: 按分类过滤，空串表示不过滤。
        readOnly: 为 True 时只返回只读能力。

    Returns:
        能力元数据列表与协议版本。
    """
    tools = list_agent_tool_specs(read_only_only=readOnly, category=category)
    return {
        "success": True,
        "schemaVersion": SCHEMA_VERSION,
        "total": len(tools),
        "tools": tools,
    }


async def _async_stream_llm_internal(
    system_prompt: str, user_message: str,
    on_token,
) -> str:
    """通过 SSE 流式传输 LLM token，对每个 token 调用 *on_token*。

    使用 ``asyncio.Queue`` 桥接到线程池工作线程，该线程读取
    SSE 流（urllib 是同步的）。异步调用者消费队列并调用 ``on_token``。
    """
    import urllib.request
    import urllib.error
    import ssl

    config = _get_llm_config()
    api_key = config.get("apiKey", "")
    api_url = config.get("apiUrl", "https://api.deepseek.com/v1").rstrip("/")
    model = config.get("model", "deepseek-chat")
    temperature = config.get("temperature", 0.7)
    max_tokens = _compute_safe_max_tokens(system_prompt, user_message)

    if not api_key and config.get("type") != "vllm":
        raise llm_error(
            "LLM_NOT_CONFIGURED",
            message="未配置可用的大模型。请在「基础管理 → 大模型配置」中新增并激活模型。",
            detail="active LLM config has empty apiKey",
        )

    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }).encode("utf-8")

    url = f"{api_url}/chat/completions"
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")

    ca_cert_file = os.getenv("LLM_CA_CERT_FILE") or config.get("caCertPath") or None
    try:
        ssl_ctx = ssl.create_default_context(cafile=ca_cert_file)
    except (OSError, ssl.SSLError) as exc:
        raise llm_error(
            "LLM_TLS_INVALID",
            message="大模型 CA 证书配置无效。请检查证书路径和内容。",
            detail=str(exc)[:300],
        ) from exc

    tls_setting = (
        os.getenv("LLM_TLS_VERIFY",
                   str(config.get("tlsVerify", True))).strip().lower()
    )
    verify_tls = tls_setting not in {"0", "false", "no", "off"}
    if not verify_tls:
        if config.get("type") != "vllm":
            raise llm_error(
                "LLM_TLS_INVALID",
                message="仅内网自签名 vLLM 允许关闭 TLS 校验；公网模型必须校验证书。",
                detail="LLM_TLS_VERIFY=false with non-vllm config",
            )
        logger.warning("已为 vLLM 端点禁用 TLS 校验")
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE

    token_queue: asyncio.Queue = asyncio.Queue()
    full_text = ""
    error_ref = []

    def _read_sse():
        """线程池工作线程，读取 SSE 行并将 token 送入队列"""
        nonlocal full_text
        try:
            with _open_llm_request(req, timeout=300,
                                   ssl_ctx=ssl_ctx) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:]
                    if payload == "[DONE]":
                        break
                    try:
                        ev = json.loads(payload)
                        delta = (
                            ev.get("choices", [{}])[0]
                              .get("delta", {})
                              .get("content", "")
                        )
                        if delta:
                            full_text += delta
                            # Schedule push to the queue on the event-loop
                            asyncio.run_coroutine_threadsafe(
                                token_queue.put(delta), loop
                            )
                    except json.JSONDecodeError:
                        pass
        except Exception as exc:
            error_ref.append(exc)
        finally:
            asyncio.run_coroutine_threadsafe(
                token_queue.put(None), loop
            )

    loop = asyncio.get_event_loop()
    # Start the SSE reader in the thread pool
    fut = loop.run_in_executor(_thread_pool, _read_sse)

    # Consume tokens from the queue
    while True:
        chunk = await token_queue.get()
        if chunk is None:
            break
        if on_token:
            on_token(chunk)

    # Check for errors
    if error_ref:
        raise classify_llm_exception(error_ref[0])

    await fut  # re-raise any exception from the worker

    if not full_text:
        raise llm_error(
            "LLM_EMPTY_RESPONSE",
            message="大模型流式返回空内容。请增大 maxTokens 或更换模型。",
        )

    return full_text


async def async_gen_llm_stream(
    system_prompt: str, user_message: str,
):
    """异步生成器，通过 SSE 逐个生成 LLM 响应 token。

    生成：
        str: 从流式 API 到达的每个文本 token。
    """
    collected = []

    def _collect(chunk: str):
        collected.append(chunk)

    await _async_stream_llm_internal(system_prompt, user_message, _collect)

    for token in collected:
        yield token


async def _agent_loop_with_fallback(
    *,
    request: EvaluationRequest,
    session_id: str,
    attachment_text: str,
):
    """先尝试受限全局循环，失败时自动降级到现有 ReAct 工作流。

    说明：两种路径共用同一套流式事件，调用方无需区分来源；
    降级时追加一条可见步骤，便于排查问题，且不改变既有结果结构。

    Args:
        request: 评估请求。
        session_id: 已规范化的会话 ID。
        attachment_text: 附件文本。

    Yields:
        dict: 统一流式事件。
    """
    try:
        async for event in run_agent_loop(
            request.query,
            async_llm_call,
            session_id=session_id,
            database_id=request.database_id,
            database_name=request.database_name,
            attachment_text=attachment_text,
            ontology_id=request.ontology_id or "",
            dimensions=request.dimensions,
        ):
            yield event
        return
    except Exception as exc:
        logger.warning("全局 Agent 循环未完成，降级到标准 ReAct：%s", exc)

    yield {
        "type": "step",
        "step": {
            "step": "agent-fallback",
            "description": "全局调度未完成，切换标准分析",
            "status": "completed",
            "detail": "已自动降级到现有 ReAct 工作流，分析结果不受影响",
            "progress": 100,
        },
        "session_id": session_id,
    }

    async for event in run_react_workflow(
        question=request.query,
        llm_call_fn=async_llm_call,
        session_id=session_id,
        database_id=request.database_id,
        database_name=request.database_name,
        attachment_text=attachment_text,
        ontology_id=request.ontology_id or "",
    ):
        yield event


_DATA_REQUEST_WORDS = (
    "统计", "查询", "列出", "对比", "排名", "趋势", "多少", "数量",
    "战损", "出动架次", "成功率", "完好率", "平均值", "汇总", "占比",
)


def _looks_like_data_request(query: str) -> bool:
    """判断问题是否明显需要业务数据（用于未选数据源时的澄清）。"""
    text = str(query or "")
    if not text:
        return False
    if any(word in text for word in (
        "什么是", "定义", "原理", "概念", "什么意思", "方法", "区别", "含义", "介绍",
    )):
        return False
    return any(word in text for word in _DATA_REQUEST_WORDS)


async def _run_router_strict(
    *,
    request: EvaluationRequest,
    session_id: str,
    attachment_text: str,
    actor,
    previous_result=None,
):
    """进入意图识别与功能路由；失败时按错误类型直接下发，不回退旧链路。"""
    ctx = RouteContext(
        question=request.query,
        session_id=session_id,
        database_id=request.database_id,
        database_name=request.database_name,
        attachment_text=attachment_text,
        ontology_id=request.ontology_id or "",
        dimensions=dict(request.dimensions or {}),
        metric_keys=list(request.metric_keys or []),
        actor=actor,
        actor_id=str(getattr(actor, "user_id", "") or ""),
        timeout_seconds=request.timeout_seconds,
        clarification=dict(request.clarification or {}),
        previous_result=previous_result,
        previous_question=str(getattr(previous_result, "question", "") or ""),
        has_previous_result=bool(previous_result),
    )
    # 指导性指令但没有上一轮结果：直接澄清，不猜测、不重新查库
    try:
        from agents.result_transform import is_transform_instruction

        if is_transform_instruction(request.query) and not previous_result:
            yield clarify_error(
                "RESULT_CONTEXT_MISSING",
                "当前会话没有可操作的上一轮结果。请先提问获取数据，再做图表或筛选。",
                hint="例如先问：统计红蓝双方各机型的出动架次",
                clarification={
                    "kind": "result_context",
                    "originalQuestion": request.query,
                    "fields": [],
                },
            ).to_event(session_id)
            return
    except EvaluationError:
        raise
    except Exception as exc:
        logger.debug("指导性指令预检失败：%s", exc)

    # 需要数据的明显问题但没选数据源：先澄清，不让模型猜测或编造
    if not request.database_id and _looks_like_data_request(request.query):
        yield clarify_error(
            "DATA_SOURCE_REQUIRED",
            "该问题需要查询数据，请先在顶部选择一个数据源。",
            hint="选择数据源后重新发送问题即可。",
            clarification={
                "kind": "data_source",
                "originalQuestion": request.query,
                "fields": [],
            },
        ).to_event(session_id)
        return

    # Phase 1.1: 组装预算 + 多轮记忆（新会话自动降级为空）
    await asyncio.to_thread(_prepare_budget_and_memory, ctx, request.query)

    # Phase 1.4: token 超限降级链 —— 最多 2 级降级重试
    _token_degrade_tiers = [
        {"summary": ctx.memory_summary, "history": ctx.history_text,
         "artifacts": ctx.memory_artifacts},  # 级 0：当前（完整记忆）
        {"summary": ctx.memory_summary, "history": "", "artifacts": ""},     # 级 1：只留 summary
        {"summary": "", "history": "", "artifacts": ""},                     # 级 2：全丢
    ]
    try:
        for _tier_idx, _tier in enumerate(_token_degrade_tiers):
            if _tier_idx > 0:
                ctx.memory_summary = _tier["summary"]
                ctx.history_text = _tier["history"]
                ctx.memory_artifacts = _tier["artifacts"]
                logger.warning(
                    "token 超限降级 级 %d: summary=%s history=%s artifacts=%s",
                    _tier_idx, bool(ctx.memory_summary),
                    bool(ctx.history_text), bool(ctx.memory_artifacts),
                )
            try:
                async for event in run_evaluation_router(ctx, async_llm_call):
                    yield event
                return
            except TokenLimitExceededError as exc:
                logger.warning("检测到 token 超限，准备降级重试: %s", exc)
                if _tier_idx == len(_token_degrade_tiers) - 1:
                    yield EvaluationError(
                        code="BUDGET_EXHAUSTED",
                        message="上下文超出大模型上限，已丢弃历史记忆仍无法完成。请缩短问题或更换上下文更大的模型。",
                        category=CAPABILITY_UNAVAILABLE,
                        recoverable=True,
                        action=ACTION_RETRY,
                        hint="可以缩短问题、减少附件，或在模型配置中更换上下文更大的模型。",
                        detail=str(exc)[:300],
                    ).to_event(session_id)
                    return
            except EvaluationError as exc:
                cause = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
                if cause and isinstance(cause, TokenLimitExceededError) \
                        and _tier_idx < len(_token_degrade_tiers) - 1:
                    logger.warning("规划错误内含 token 超限，降级重试: %s", cause)
                    continue
                logger.warning("路由失败（%s）：%s", exc.code, exc.message)
                yield exc.to_event(session_id)
                return
    except EvaluationError as exc:
        logger.warning("路由异常（%s）：%s", exc.code, exc.message)
        yield exc.to_event(session_id)
    except Exception as exc:
        logger.error("路由内部异常: %s", exc, exc_info=True)
        yield EvaluationError(
            code="INTERNAL_ERROR",
            message="系统内部错误，已记录日志。请稍后重试。",
            category=INTERNAL,
            recoverable=True,
            action=ACTION_RETRY,
            detail=str(exc)[:300],
        ).to_event(session_id)


@evaluation_router.post("/analyze/stream")
async def analyze_stream(request: EvaluationRequest, http_request: Request):
    logger.info(
        f"评估请求: {request.query[:100]}, 数据库={request.database_id}, "
        f"技能={request.skill_id or 'default-workflow'}"
    )

    session_id = _normalize_session_id(request.session_id)
    actor = skill_actor_from_request(http_request)
    selected_skill = None
    if request.skill_id:
        selected_skill = get_skill(request.skill_id, actor)
        if not selected_skill:
            raise HTTPException(
                status_code=404,
                detail=f"Skill 不存在或当前用户无权访问: {request.skill_id}",
            )

    # 获取附件文本；读取失败必须可见，不能静默当作没有附件
    attachment_text = ""
    attachment_warning = ""
    if request.attachment_id:
        try:
            from attachment_handler import get_attachment_text
            attachment_text = get_attachment_text(request.attachment_id) or ""
        except Exception as exc:
            attachment_warning = str(exc)[:200]
            logger.warning("附件读取失败 %s: %s", request.attachment_id, exc)

    # 默认状态（未显式选择 Skill 或动态本体）先进入意图识别与功能路由。
    # 显式选择时保留既有确定性流程，避免路由改写用户已经确认的口径。
    use_router = (
        router_enabled()
        and not selected_skill
        and not (request.ontology_id or "").strip()
    )

    async def generate():
        final_answer = ""
        final_result = {}
        execution_steps = []
        # 反应式工作流可能多次下发同一 result，空间分布产物只尝试一次
        geo_enriched = False
        # Harness 自检只注入一次，避免多次下发重复自检步骤
        harness_emitted = False
        try:
            if attachment_warning:
                warning_step = {
                    "step": "attachment-warning",
                    "description": "附件读取提示",
                    "status": "completed",
                    "warning": True,
                    "detail": f"附件读取失败，本次分析未使用附件：{attachment_warning}",
                    "progress": 100,
                }
                execution_steps.append(warning_step)
                yield json.dumps({
                    "type": "step",
                    "step": warning_step,
                    "session_id": session_id,
                }, ensure_ascii=False, default=str) + "\n"

            # 命中动态本体指标时，直接按本体口径在案例库上计算，避免被通用编排误判为知识问答
            metric_answer = None
            if not use_router:
                try:
                    metric_answer = await asyncio.to_thread(
                        try_answer_metric_question,
                        request.query,
                        request.ontology_id or "",
                        "v1.2",
                        request.metric_keys,
                        request.dimensions,
                    )
                except Exception as metric_error:
                    logger.warning("数据库指标问答降级到通用编排：%s", metric_error)

            if metric_answer:
                for step in metric_answer["steps"]:
                    execution_steps.append(step)
                    yield json.dumps({
                        "type": "step",
                        "step": step,
                        "session_id": session_id,
                    }, ensure_ascii=False, default=str) + "\n"
                metric_result = metric_answer["result"]
                final_result = metric_result
                final_answer = metric_result.get("final_answer", "")
                # ── Harness 自检：结果下发前注入自我检测与反馈 ──
                harness_checks = _harness_self_check(execution_steps, final_result)
                execution_steps.extend(harness_checks)
                for check in harness_checks:
                    yield json.dumps({
                        "type": "step",
                        "step": check,
                        "session_id": session_id,
                    }, ensure_ascii=False, default=str) + "\n"
                try:
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(
                        _io_pool,
                        partial(
                            _save_session_to_mysql,
                            session_id,
                            request.query,
                            final_answer,
                            request.skill_id or "",
                            final_result,
                            execution_steps,
                            request.database_id,
                            request.database_name,
                        ),
                    )
                except Exception as save_error:
                    logger.error("持久化指标问答会话失败: %s", save_error, exc_info=True)
                    yield json.dumps({
                        "type": "step",
                        "step": {
                            "step": "persist-warning",
                            "description": "会话保存提示",
                            "status": "completed",
                            "warning": True,
                            "detail": "本次结果已生成，但会话保存失败，刷新后可能无法在历史记录中找到。",
                            "progress": 100,
                        },
                        "session_id": session_id,
                    }, ensure_ascii=False, default=str) + "\n"
                yield json.dumps({
                    "type": "result",
                    "session_id": session_id,
                    "result": metric_result,
                    "final_answer": final_answer,
                }, ensure_ascii=False, default=str) + "\n"
                return

            if selected_skill:
                workflow = run_skill_workflow(
                    question=request.query,
                    llm_call_fn=async_llm_call,
                    session_id=session_id,
                    database_id=request.database_id,
                    database_name=request.database_name,
                    skill=selected_skill,
                    attachment_text=attachment_text,
                    actor_id=actor.user_id,
                    timeout_seconds=request.timeout_seconds,
                    ontology_id=request.ontology_id or "",
                )
            elif use_router:
                logger.info("评估路由已启用，进入意图识别与功能路由路径")
                previous_result = await asyncio.to_thread(
                    load_previous_result, session_id
                )
                workflow = _run_router_strict(
                    request=request,
                    session_id=session_id,
                    attachment_text=attachment_text,
                    actor=actor,
                    previous_result=previous_result,
                )
            elif agent_loop_enabled():
                logger.info("全局 Agent 循环已启用，进入受限调度路径")
                workflow = _agent_loop_with_fallback(
                    request=request,
                    session_id=session_id,
                    attachment_text=attachment_text,
                )
            else:
                workflow = run_react_workflow(
                    question=request.query,
                    llm_call_fn=async_llm_call,
                    session_id=session_id,
                    database_id=request.database_id,
                    database_name=request.database_name,
                    attachment_text=attachment_text,
                    ontology_id=request.ontology_id or "",
                )

            async for event in workflow:
                if event.get("type") == "step":
                    incoming_step = event.get("step", {})
                    existing_index = next(
                        (
                            index
                            for index, step in enumerate(execution_steps)
                            if step.get("step") == incoming_step.get("step")
                        ),
                        -1,
                    )
                    if existing_index >= 0:
                        execution_steps[existing_index] = incoming_step
                    else:
                        execution_steps.append(incoming_step)
                if event.get("type") == "result":
                    event["session_id"] = session_id
                    final_result = event.get("result", {})
                    # ── 补充空间分布产物 ──
                    # 评估主查询多为聚合统计，行内没有经纬度；在落库与下发前额外执行
                    # 一条只读坐标明细查询，供态势页面地图渲染。失败或超时均降级跳过，
                    # 不影响评估主结果。
                    if (
                        final_result
                        and request.database_id
                        and not geo_enriched
                        and str(final_result.get("query_type") or "") != "metric_query"
                    ):
                        geo_enriched = True
                        try:
                            geo_artifact = await asyncio.wait_for(
                                asyncio.get_running_loop().run_in_executor(
                                    _thread_pool,
                                    partial(
                                        collect_geo_artifact,
                                        request.database_id,
                                        request.query,
                                        final_result,
                                        str((selected_skill or {}).get("name") or ""),
                                    ),
                                ),
                                timeout=8.0,
                            )
                            if geo_artifact:
                                final_result["geoArtifacts"] = [geo_artifact]
                                event["result"] = final_result
                        except asyncio.TimeoutError:
                            logger.warning("空间分布产物生成超时（8秒），已跳过")
                        except Exception as geo_error:
                            logger.warning(
                                "空间分布产物生成失败，已跳过：%s", geo_error
                            )
                    final_answer = event.get("final_answer", "") or final_result.get("final_answer", "")
                    # ── Harness 自检：结果下发前注入自我检测与反馈（仅一次）──
                    if not harness_emitted and execution_steps:
                        harness_emitted = True
                        harness_checks = _harness_self_check(execution_steps, final_result)
                        execution_steps.extend(harness_checks)
                        for check in harness_checks:
                            yield json.dumps({
                                "type": "step",
                                "step": check,
                                "session_id": session_id,
                            }, ensure_ascii=False, default=str) + "\n"
                    if final_answer:
                        extra_meta = {}
                        if final_result.get("transformSpec"):
                            extra_meta = {
                                "transformOf": final_result.get("transformOf", ""),
                                "transformSpec": final_result.get("transformSpec"),
                                "basedOnQuestion": final_result.get("basedOnQuestion", ""),
                            }
                        try:
                            loop = asyncio.get_running_loop()
                            await loop.run_in_executor(
                                _io_pool,
                                partial(
                                    _save_session_to_mysql,
                                    session_id,
                                    request.query,
                                    final_answer,
                                    request.skill_id
                                    or str(final_result.get("executedSkillId") or ""),
                                    final_result,
                                    execution_steps,
                                    request.database_id,
                                    request.database_name,
                                    extra_meta=extra_meta,
                                ),
                            )
                        except Exception as save_error:
                            # 持久化失败不能将已成功的分析变成第二个矛盾的流错误
                            logger.error(f"持久化评估会话失败: {save_error}", exc_info=True)
                            warning_step = {
                                "step": "persist-warning",
                                "description": "会话保存提示",
                                "status": "completed",
                                "warning": True,
                                "detail": "本次结果已生成，但会话保存失败，刷新后可能无法在历史记录中找到。",
                                "progress": 100,
                            }
                            yield json.dumps({
                                "type": "step",
                                "step": warning_step,
                                "session_id": session_id,
                            }, ensure_ascii=False, default=str) + "\n"
                yield json.dumps(event, ensure_ascii=False, default=str) + "\n"

        except EvaluationError as exc:
            logger.warning("评估流返回结构化错误（%s）：%s", exc.code, exc.message)
            yield json.dumps(exc.to_event(session_id), ensure_ascii=False, default=str) + "\n"
        except Exception as e:
            logger.error(f"评估流错误: {e}", exc_info=True)
            internal_error = EvaluationError(
                code="INTERNAL_ERROR",
                message="系统内部错误，已记录日志。请稍后重试。",
                category=INTERNAL,
                recoverable=True,
                action=ACTION_RETRY,
                detail=str(e)[:300],
            )
            yield json.dumps(internal_error.to_event(session_id), ensure_ascii=False, default=str) + "\n"

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


def _raise_skill_http_error(exc: SkillCatalogError) -> None:
    if isinstance(exc, SkillStoreUnavailableError):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(exc, (SkillReadOnlyError, SkillPermissionError)):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if isinstance(exc, SkillNotFoundError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, SkillConflictError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    raise HTTPException(status_code=400, detail=str(exc)) from exc


@evaluation_router.get("/skills")
async def get_skills(
    request: Request,
    dataSourceId: str = "",
    status: str = "",
    visibility: str = "",
    tag: str = "",
    favorite: bool = False,
    template: Optional[bool] = None,
    includeArchived: bool = False,
):
    """返回 30 个内置 Skill 加上所有用户创建的 Skill"""
    actor = skill_actor_from_request(request)
    try:
        skills = list_skills(
            actor,
            include_archived=includeArchived,
            statuses=[status] if status else None,
            tags=[tag] if tag else None,
            template=template,
            favorites_only=favorite,
        )
    except SkillCatalogError as exc:
        raise HTTPException(status_code=500, detail=f"Skill 目录加载失败: {exc}")
    if visibility:
        skills = [skill for skill in skills if skill.get("visibility") == visibility]
    datasets = []
    availability_error = ""
    if dataSourceId:
        from agents.tools import fetch_skill_datasets_for_database

        try:
            datasets = await asyncio.to_thread(
                fetch_skill_datasets_for_database, dataSourceId, True, False
            )
        except Exception as exc:
            logger.warning(f"计算 Skill 可用性失败: {exc}")
            availability_error = str(exc)[:300]

    items = []
    for skill in skills:
        item = dict(skill)
        item["stepCount"] = len(skill.get("steps", []))
        if dataSourceId:
            item["availability"] = (
                {
                    "status": "unknown",
                    "available": False,
                    "complete": False,
                    "matchedSteps": 0,
                    "totalSteps": len(skill.get("steps", [])),
                    "datasetPlan": [],
                    "error": availability_error,
                }
                if availability_error
                else {"status": "ready", **skill_availability(skill, datasets)}
            )
        items.append(item)
    return {
        "success": True,
        "version": str(load_catalog().get("version") or "2.0.0"),
        "skills": items,
        "total": len(items),
        "builtInTotal": sum(1 for item in items if item.get("source") == "builtin"),
        "customTotal": sum(1 for item in items if item.get("source") == "custom"),
        "tags": sorted({tag for item in items for tag in item.get("tags", [])}),
        "customStoreStatus": "warning" if get_custom_catalog_warning() else "ready",
        "customStoreMessage": get_custom_catalog_warning(),
        "availabilityStatus": "error" if availability_error else "ready",
        "availabilityMessage": availability_error,
    }


@evaluation_router.post("/skills", status_code=201)
async def create_evaluation_skill(request: SkillCreateRequest, http_request: Request):
    """创建全局共享的自定义 Skill；不接受 SQL 作为输入"""
    try:
        skill = await asyncio.to_thread(
            create_custom_skill,
            request.model_dump(by_alias=True, exclude_none=True),
            skill_actor_from_request(http_request),
        )
    except SkillCatalogError as exc:
        _raise_skill_http_error(exc)
    return {"success": True, "skill": skill}


@evaluation_router.post("/skills/recommend")
async def recommend_evaluation_skills(request: SkillRecommendRequest, http_request: Request):
    actor = skill_actor_from_request(http_request)
    # 检索稍宽的词汇候选集，然后与数据源就绪状态结合。
    # 这避免了自信地推荐一个无法针对用户所选源运行的 Skill。
    recommendations = recommend_skills(request.query, min(10, max(request.limit * 3, request.limit)), actor=actor)
    datasets = []
    availability_error = ""
    if request.database_id:
        from agents.tools import fetch_skill_datasets_for_database

        try:
            datasets = await asyncio.to_thread(
                fetch_skill_datasets_for_database, request.database_id, True, False
            )
        except Exception as exc:
            logger.warning("无法用可用性信息丰富 Skill 推荐: %s", exc)
            availability_error = str(exc)[:300]

    ranked = []
    for position, skill in enumerate(recommendations):
        item = dict(skill)
        base_score = int(item.get("recommendationScore") or item.get("score") or 0)
        if request.database_id:
            availability = skill_availability(item, datasets)
            total = max(int(availability.get("totalSteps") or 0), 1)
            completeness = int(availability.get("matchedSteps") or 0) / total
            readiness_score = (
                0
                if availability_error
                else round(completeness * 80) + (30 if availability.get("complete") else 0)
            )
            item["availability"] = {
                "status": "unknown" if availability_error else "ready",
                "completeness": round(completeness, 4),
                "error": availability_error,
                **availability,
            }
            item["recommendationScore"] = base_score + readiness_score
            item["recommendationReason"] = (
                "已按场景匹配；当前数据源完整度暂不可用"
                if availability_error
                else (
                    f"命中 {len(item.get('matchedTriggers', []))} 个场景词，"
                    f"当前数据源可匹配 {availability['matchedSteps']}/{availability['totalSteps']} 步"
                )
            )
        else:
            item["recommendationReason"] = (
                f"命中场景词：{'、'.join(item.get('matchedTriggers', []))}"
                if item.get("matchedTriggers")
                else "名称或数据集关键词与当前问题匹配"
            )
        ranked.append((int(item.get("recommendationScore") or 0), position, item))
    ranked.sort(key=lambda candidate: (-candidate[0], candidate[1]))
    recommendations = [candidate[2] for candidate in ranked[: request.limit]]
    return {"success": True, "skills": recommendations, "total": len(recommendations)}


@evaluation_router.get("/skills/{skill_id}")
async def get_skill_detail(skill_id: str, request: Request):
    skill = get_skill(skill_id, skill_actor_from_request(request), include_archived=True)
    if not skill:
        raise HTTPException(status_code=404, detail=f"Skill 不存在: {skill_id}")
    return {"success": True, "skill": skill}


@evaluation_router.put("/skills/{skill_id}")
async def update_evaluation_skill(
    skill_id: str,
    request: SkillUpdateRequest,
    http_request: Request,
):
    """使用乐观修订检查更新自定义 Skill"""
    payload = request.model_dump(by_alias=True, exclude_none=True)
    expected_revision = int(payload.pop("expectedRevision"))
    try:
        skill = await asyncio.to_thread(
            update_custom_skill,
            skill_id,
            payload,
            expected_revision,
            skill_actor_from_request(http_request),
        )
    except SkillCatalogError as exc:
        _raise_skill_http_error(exc)
    return {"success": True, "skill": skill}


@evaluation_router.delete("/skills/{skill_id}")
async def delete_evaluation_skill(
    skill_id: str,
    request: Request,
    expectedRevision: int = Query(ge=1),
):
    """删除自定义 Skill；内置 Skill 为永久只读"""
    try:
        skill = await asyncio.to_thread(
            delete_custom_skill,
            skill_id,
            expectedRevision,
            skill_actor_from_request(request),
        )
    except SkillCatalogError as exc:
        _raise_skill_http_error(exc)
    return {"success": True, "skill": skill}


# ========== 指标查询端点（由 indicator-service 确认查询后调用） ==========

class IndicatorQueryRequest(BaseModel):
    question: str
    database_id: str
    database_name: str = ""
    indicator_defs: list = Field(default_factory=list)
    analysis_plan: str = ""
    # 用户在前端勾选的要查询的指标名称列表；非空时仅查询这些指标，
    # 数据充分性判定也只针对这些指标。为空时查询全部指标（向后兼容）。
    selected_indicator_names: Optional[list] = None


class IndicatorSpecSuggestRequest(BaseModel):
    indicator_name: str = ""
    formula: str = ""
    database_id: str = ""
    current_spec: Optional[dict] = None


def _extract_formula_terms(formula: str) -> list:
    """公式分词：中文连续词 + 英文/数字标识符，用于 LLM 绑定建议的 term 清单。"""
    import re as _re
    terms = []
    for m in _re.finditer(r"[\u4e00-\u9fff]{2,}|[A-Za-z_][A-Za-z0-9_]{1,}", formula or ""):
        t = m.group()
        if t and t not in terms:
            terms.append(t)
    return terms[:20]


def _catalog_to_text(catalog: dict) -> str:
    """语义目录 → prompt 上下文文本。"""
    lines = []
    for t in catalog.get("tables", []) or []:
        lines.append(f"### 表 {t.get('tableName', '')}（数据集: {t.get('datasetName', '')}"
                     f"{'，' + str(t.get('description')) if t.get('description') else ''}）")
        for c in t.get("columns", []) or []:
            parts = [f"  - {c.get('columnName')} ({c.get('dataType', '')})"]
            if c.get("comment"):
                parts.append(f"-- {c['comment']}")
            if c.get("annotation"):
                parts.append(f"[{c['annotation']}]")
            if c.get("businessMeaning"):
                parts.append(f"[{c['businessMeaning']}]")
            lines.append(" ".join(parts))
        km = t.get("keyMappings")
        if km:
            lines.append(f"  连接键: {km}")
    return "\n".join(lines) or "（无目录数据）"


@evaluation_router.post("/indicator-spec/suggest")
async def indicator_spec_suggest(request: IndicatorSpecSuggestRequest):
    """LLM 辅助配置：根据公式 + 语义目录建议绑定（候选，需人工确认 + dry-run）。"""
    from agents.tools import fetch_database_catalog

    formula = (request.formula or "").strip()
    if not formula:
        return {"success": False, "message": "缺少公式"}
    terms = _extract_formula_terms(formula)
    if not terms:
        return {"success": False, "message": "未能从公式中解析出计算项"}

    catalog = fetch_database_catalog(request.database_id)
    catalog_text = _catalog_to_text(catalog)
    current = request.current_spec or {}

    system_prompt = (
        "你是数据库指标配置助手。给定指标公式中的计算项（term）和数据库语义目录，"
        "为每个 term 建议绑定。只返回严格 JSON，不要其他文字：\n"
        '{"sourceTables": [{"alias": "a", "tableName": "物理表名"}...],\n'
        ' "keyMappings": [{"left": "a.列", "right": "b.列"}...],\n'
        ' "bindings": [{"term": "公式词", "kind": "agg", "agg": "COUNT|SUM|AVG|MIN|MAX",\n'
        '   "table": "别名", "column": "物理列名"}...],\n'
        ' "dimensions": [{"alias": "d", "table": "别名", "column": "物理列名"}...],\n'
        ' "parameters": [{"name": "参数名", "term": "公式词", "type": "filter",\n'
        '   "target": {"table": "别名", "column": "物理列名"}}...],\n'
        ' "notes": ["一句话说明每个绑定依据"]}\n'
        "规则：\n"
        "1. 表名/列名必须严格来自上方语义目录；\n"
        "2. 找不到对应列的 term 不要强行绑定，notes 里说明；\n"
        "3. 跨表时给出 keyMappings；\n"
        "4. agg 只允许 COUNT/SUM/AVG/MIN/MAX；\n"
        "5. 若某 term 表示过滤条件（如某物品），放入 parameters.target。"
    )
    user_message = (
        f"指标名称：{request.indicator_name or '未知'}\n"
        f"公式：{formula}\n"
        f"计算项：{', '.join(terms)}\n\n"
        f"当前已有规格（可为空）：\n{json.dumps(current, ensure_ascii=False)[:1000]}\n\n"
        f"数据库语义目录：\n{catalog_text[:6000]}"
    )

    try:
        response = await async_llm_call(system_prompt, user_message)
    except Exception as e:
        logger.warning(f"LLM 绑定建议失败: {e}")
        return {"success": False, "message": f"LLM 调用失败: {str(e)[:120]}"}

    import re as _re
    m = _re.search(r"\{.*\}", response, _re.DOTALL)
    if not m:
        return {"success": False, "message": "LLM 响应未包含 JSON"}
    try:
        suggested = json.loads(m.group())
    except json.JSONDecodeError as e:
        return {"success": False, "message": f"JSON 解析失败: {e}"}

    suggested.setdefault("formula", formula)
    suggested.setdefault("terms", terms)
    suggested.setdefault("status", "pending")
    return {"success": True, "suggestedSpec": suggested, "terms": terms}


@evaluation_router.post("/indicator-query/stream")
async def indicator_query_stream(request: IndicatorQueryRequest):
    """
    指标查询流式端点 — 由 indicator-service 在用户确认查询后调用。

    复用评估分析的数据探索 → 表选择 → SQL 生成 → SQL 执行 → 分析管线，
    但不经过编排器意图识别。
    """
    from agents.indicator_query import run_indicator_query

    logger.info(f"指标查询流: 问题={request.question[:80]}, 数据库={request.database_id}, "
                f"指标数={len(request.indicator_defs)}, "
                f"选中指标数={len(request.selected_indicator_names) if request.selected_indicator_names else 0}")

    async def generate():
        try:
            async for event in run_indicator_query(
                question=request.question,
                database_id=request.database_id,
                database_name=request.database_name,
                indicator_defs=request.indicator_defs,
                analysis_plan=request.analysis_plan,
                llm_call_fn=async_llm_call,
                stream_llm_gen=async_gen_llm_stream,
                selected_indicator_names=request.selected_indicator_names,
            ):
                yield json.dumps(event, ensure_ascii=False, default=str) + "\n"
        except Exception as e:
            logger.error(f"指标查询流错误: {e}", exc_info=True)
            yield json.dumps({
                "type": "error",
                "message": f"查询异常: {str(e)[:500]}",
            }, ensure_ascii=False) + "\n"

    return StreamingResponse(
        generate(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


class IndicatorSpecImportRequest(BaseModel):
    knowledge_id: str = ""
    content: str = ""
    database_id: str = ""


@evaluation_router.post("/indicator-spec/import-from-knowledge")
async def indicator_spec_import_from_knowledge(request: IndicatorSpecImportRequest):
    """知识库指标一键导入：解析文档中的「指标名 = 公式」候选，逐条生成待确认规格。"""
    from agents.indicator_spec_assist import (
        fetch_knowledge_content,
        parse_knowledge_candidates,
        suggest_bindings,
    )

    content = (request.content or "").strip()
    if not content and request.knowledge_id:
        content = fetch_knowledge_content(request.knowledge_id)
    if not content:
        return {"success": False,
                "message": "未能获取知识库文档内容（文档可能尚未解析完成）"}
    candidates = parse_knowledge_candidates(content, source_title=request.knowledge_id)
    if not candidates:
        return {"success": False,
                "message": "文档中未解析出「指标名 = 公式」形式的候选指标",
                "contentPreview": content[:500]}

    results = []
    for cand in candidates:
        res = await suggest_bindings(
            indicator_name=cand["name"],
            formula=cand["formula"],
            database_id=request.database_id,
        )
        results.append({
            "name": cand["name"],
            "formula": cand["formula"],
            "terms": res.get("terms", []),
            "suggestedSpec": res.get("suggestedSpec"),
            "suggestError": None if res.get("success") else res.get("message", ""),
        })
    return {"success": True, "count": len(results), "candidates": results}


class IndicatorSpecRuntimeBindRequest(BaseModel):
    indicator_name: str = ""
    formula: str = ""
    database_id: str = ""
    question: str = ""
    current_spec: Optional[dict] = None


@evaluation_router.post("/indicator-spec/runtime-bind")
async def indicator_spec_runtime_bind(request: IndicatorSpecRuntimeBindRequest):
    """运行期即时绑定：LLM 只建议 term→列 绑定，代码编译 SQL 并对来源表 dry-run。

    三道校验（列存在 / 类型 / dry-run）全部通过后才允许保存为待确认规格；
    前端人工确认后再回写，杜绝模型直接产出整条 SQL。
    """
    from agents.indicator_spec_assist import compile_and_probe_spec, suggest_bindings
    from agents.tools import fetch_database_config

    if not request.database_id:
        return {"success": False, "message": "缺少 database_id"}
    res = await suggest_bindings(
        indicator_name=request.indicator_name,
        formula=request.formula,
        database_id=request.database_id,
        current_spec=request.current_spec,
    )
    if not res.get("success"):
        return res
    spec = res["suggestedSpec"]
    db_cfg = fetch_database_config(request.database_id)
    probe = compile_and_probe_spec(
        spec, request.database_id, db_type=db_cfg.get("type", ""))
    return {
        "success": True,
        "suggestedSpec": spec,
        "terms": res.get("terms", []),
        "plan": {
            "ok": probe["ok"],
            "sql": probe["sql"],
            "errors": probe["errors"],
            "gaps": probe["gaps"],
        },
        "dryRun": {
            "ok": all(c["ok"] for c in probe["checks"]),
            "checks": probe["checks"],
        },
        "message": (None if probe["ok"]
                    else "存在编译缺口或 dry-run 未通过，请修正绑定后再确认"),
    }


@evaluation_router.get("/data-sources")
async def get_data_sources():
    """获取所有数据源（数据库配置列表）"""
    try:
        databases = await asyncio.to_thread(fetch_all_databases)
        def _map_status(db):
            raw = db.get("status", "")
            error = db.get("errorMsg")
            if error:
                return "error"
            if raw in ("已连接", "connected", "active"):
                return "available"
            return "unavailable"

        return {
            "success": True,
            "databases": databases,
            "dataSources": [
                {
                    "id": db.get("id", ""),
                    "name": db.get("name", ""),
                    "type": db.get("type", ""),
                    "host": db.get("host", ""),
                    "port": db.get("port", ""),
                    "dbName": db.get("database", db.get("dbName", "")),
                    "status": _map_status(db),
                }
                for db in databases
            ]
        }
    except Exception as e:
        logger.error(f"加载数据源失败: {e}")
        return {"success": False, "message": str(e), "databases": [], "dataSources": []}


@evaluation_router.get("/data-sources/{database_id}/datasets")
async def get_data_source_datasets(database_id: str):
    """返回经服务端验证的数据集选项，供自定义 Skill 编辑器使用。"""
    from agents.tools import fetch_skill_datasets_for_database

    try:
        datasets = await asyncio.to_thread(
            fetch_skill_datasets_for_database, database_id, True, False
        )
    except Exception as exc:
        logger.error("加载自定义 Skill 编辑器的数据集失败: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {
        "success": True,
        "datasets": [
            {
                "id": str(dataset.get("id", "")),
                "name": str(dataset.get("name", "")),
                "tableName": str(dataset.get("tableName", "")),
                "description": str(dataset.get("description", "")),
            }
            for dataset in datasets
            if dataset.get("id") and dataset.get("tableName")
        ],
    }


@evaluation_router.get("/history")
async def get_history():
    """获取历史记录列表（从 MySQL 读取）"""
    resp = _cs_list("evaluation")
    if not resp.get("success"):
        return {"success": True, "history": []}
    items = resp.get("items", [])
    history = []
    for item in items:
        # 过滤掉没有标题的空会话（点击新建但未发消息）
        title = item.get("title", "") or ""
        if not title.strip():
            continue
        if len(title) > 20:
            title = title[:20] + '...'
        ct = item.get("createTime", "") or item.get("updateTime", "")
        if "T" in ct:
            ct = ct.replace("T", " ")[:19]
        history.append({
            "id": item.get("sessionId", ""),
            "title": title,
            "time": ct,
            "skill_id": item.get("skillId", ""),
        })
    return {"success": True, "history": history}


@evaluation_router.post("/session/new")
async def create_new_session():
    """创建一个新会话，返回新的 session_id"""
    new_id = uuid.uuid4().hex
    return {"success": True, "session_id": new_id}


@evaluation_router.get("/session/{session_id}")
async def get_session(session_id: str):
    """获取指定会话（从 MySQL 读取）"""
    resp = _cs_get(session_id)
    if resp.get("success") and resp.get("data"):
        data = resp["data"]
        msgs = data.get("messages", [])
        # 从消息中重建 turn 结构（每个 user+assistant 对为一轮）
        turns = []
        current_question = ""
        current_skill_id = ""
        current_result = {}
        current_steps = []
        for msg in msgs:
            if msg.get("role") == "user":
                current_question = msg.get("content", "")
            elif msg.get("role") == "assistant":
                final_answer = msg.get("content", "")
                skill_id = ""
                result = {}
                steps = []
                meta_str = msg.get("metadata", "")
                if meta_str:
                    try:
                        meta = json.loads(meta_str)
                        skill_id = meta.get("skillId", "")
                        result = meta.get("summary", {})
                        steps = meta.get("executionSteps", [])
                    except Exception:
                        pass
                turns.append({
                    "question": current_question,
                    "final_answer": final_answer,
                    "skill_id": skill_id,
                    "result": result,
                    "steps": steps,
                    "time": msg.get("createTime", ""),
                })
                current_question = ""
        session = {
            "session_id": session_id,
            "turns": turns,
        }
        return {"success": True, "session": session}
    return {"success": False, "message": "会话不存在"}


@evaluation_router.delete("/session/{session_id}")
async def delete_session(session_id: str):
    """删除指定会话"""
    existed = _delete_session_from_mysql(session_id)
    return {"success": True, "message": "已删除" if existed else "会话不存在"}
