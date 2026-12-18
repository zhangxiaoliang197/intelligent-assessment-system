"""评估分析多轮对话记忆管理模块。

文件定位：qa-service agents 层，评估分析（evaluation_api）专用记忆模块，与专题定制记忆完全隔离。
作用：
    1. 读取最近对话历史、结构化产物摘要与压缩总结；
    2. 按模型上下文窗口与 token 预算分档裁剪记忆，供路由与结论生成注入；
    3. 每轮结束后提取评估产物，写入 ass_chat_context(context_type="artifact")；
    4. 超过预算阈值时异步调用大模型把旧轮次产物压缩为 summary，并裁剪 artifact；
    5. 内置 token 估算、上下文窗口解析、预算分配与压缩触发判断，不依赖其他业务记忆模块。
存储约定：
    - 对话消息：ass_chat_message（经 chat_client 读取）
    - 产物摘要：ass_chat_context(context_type="artifact")，JSON 数组 [{round, items: [...]}]
    - 压缩总结：ass_chat_context(context_type="summary")
说明：
    失败一律静默降级为空记忆或跳过压缩，不阻断主流程；所有内容按 session_id 隔离。
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

import chat_client

logger = logging.getLogger("evaluation.memory")

# 产物展示/裁剪优先级：追问“这个指标”“刚才的 SQL”最常见，优先保留
_MEMORY_PRIORITY_ORDER = [
    "metric", "data_query", "knowledge_qa", "chart",
    "geo", "skill", "mcp", "ontology_trace", "ontology_attribution",
]

# model 名 → context_window 映射（显式配置缺失时的兜底）
_MODEL_WINDOW_MAP: list[tuple[str, int]] = [
    ("gpt-4o", 128000),
    ("gpt-4-turbo", 128000),
    ("gpt-4", 8192),
    ("gpt-3.5", 16384),
    ("glm-4", 128000),
    ("glm-4.5", 128000),
    ("glm-5", 128000),
    ("deepseek-v3", 65536),
    ("deepseek-chat", 16384),
    ("deepseek-reasoner", 16384),
    ("qwen-long", 32768),
    ("qwen2.5", 32768),
    ("qwen-omni", 32768),
    ("qwen", 8192),
    ("claude-3-opus", 200000),
    ("claude-3.5-sonnet", 200000),
    ("claude-3-sonnet", 200000),
    ("claude-3-haiku", 200000),
    ("claude", 100000),
    ("llama-3.1-405b", 128000),
    ("llama-3.1", 128000),
    ("llama-3", 8192),
    ("mistral-large", 32768),
    ("mistral-medium", 32768),
    ("gemma-2", 8192),
    ("gemma", 8192),
]
DEFAULT_CONTEXT_WINDOW = 16384


@dataclass
class BudgetAllocation:
    """一次评估请求的 token 预算分配结果。"""

    context_window: int
    system_tokens: int
    query_tokens: int
    response_reserve: int
    remaining_for_memory: int


@dataclass
class MemoryBundle:
    """一次评估请求可用的多轮记忆内容（已按预算裁剪）。"""

    summary: str = ""
    history: str = ""
    artifacts: str = ""
    budget_info: dict[str, Any] = field(default_factory=dict)


def _load_llm_config() -> dict[str, Any] | None:
    """读取管理后台活跃大模型配置，失败返回 None。"""
    try:
        from main import load_llm_config  # 延迟导入，避免循环依赖
        cfg = load_llm_config() or {}
        return cfg if isinstance(cfg, dict) else None
    except Exception:
        return None


def estimate_tokens(text: str) -> int:
    """字符启发式估算 token 数：中文约 1.5 token/字，其余约 4 字符/token。"""
    if not text:
        return 0
    chinese_count = 0
    other_count = 0
    for char in text:
        cp = ord(char)
        if (0x4E00 <= cp <= 0x9FFF
                or 0x3400 <= cp <= 0x4DBF
                or 0x20000 <= cp <= 0x2A6DF
                or 0x2A700 <= cp <= 0x2B73F
                or 0x2B740 <= cp <= 0x2B81F
                or 0x2B820 <= cp <= 0x2CEAF
                or 0xF900 <= cp <= 0xFAFF):
            chinese_count += 1
        else:
            other_count += 1
    raw = int(chinese_count * 1.5 + other_count / 4)
    return int(raw * 1.10) + 10


def guess_context_window(model_name: str) -> int:
    """根据模型名猜测上下文窗口，无法命中时返回默认值。"""
    if not model_name:
        return DEFAULT_CONTEXT_WINDOW
    lower = model_name.lower()
    for key, window in _MODEL_WINDOW_MAP:
        if key in lower:
            return window
    return DEFAULT_CONTEXT_WINDOW


def load_context_window_from_config(llm_config: Optional[dict] = None) -> int:
    """读取上下文窗口：显式配置优先，其次按模型名猜测，最后使用默认值。"""
    if llm_config and llm_config.get("contextWindow"):
        try:
            val = int(llm_config["contextWindow"])
            if val >= 512:
                return val
        except (ValueError, TypeError):
            pass
    if llm_config:
        return guess_context_window(llm_config.get("model", ""))
    return DEFAULT_CONTEXT_WINDOW


def allocate_budget(context_window: int, system_prompt: str, query: str) -> BudgetAllocation:
    """按上下文窗口分配系统提示、当前问题、输出预留与记忆可用预算。"""
    system_tokens = estimate_tokens(system_prompt)
    query_tokens = estimate_tokens(query)
    response_reserve = max(int(context_window / 3), 1024)
    remaining = context_window - system_tokens - query_tokens - response_reserve
    if remaining < 512:
        logger.warning(
            "token 预算紧张：window=%s, system=%s, query=%s, reserve=%s, remaining=%s",
            context_window, system_tokens, query_tokens, response_reserve, remaining,
        )
    return BudgetAllocation(
        context_window=context_window,
        system_tokens=system_tokens,
        query_tokens=query_tokens,
        response_reserve=response_reserve,
        remaining_for_memory=max(remaining, 0),
    )


def should_trigger_memory_compact(
    artifact_tokens: int,
    summary_tokens: int,
    history_rounds: int,
    context_window: int,
    response_reserve: int,
    system_prompt_tokens: int,
) -> bool:
    """判断是否触发记忆异步压缩：轮次 ≥3 且已用与预估总 token 达到 80% 阈值。"""
    if history_rounds < 3:
        return False
    future_guaranteed = system_prompt_tokens + 300 + min(history_rounds * 400, 2000)
    used_plus_future = artifact_tokens + summary_tokens + future_guaranteed
    threshold = int((context_window - response_reserve) * 0.80)
    return used_plus_future >= threshold


def load_history_dialogue(session_id: str, max_rounds: int = 8) -> str:
    """从 MySQL 读取最近 N 轮 user/assistant 消息，拼成 LLM 可读的历史文本。"""
    if not session_id:
        return ""
    try:
        resp = chat_client.get_messages(session_id, limit=max_rounds * 2)
        if not resp.get("success"):
            return ""
    except Exception as exc:
        logger.warning("加载历史对话失败: %s", exc)
        return ""
    msgs = resp.get("data") or []
    if not msgs:
        return ""
    lines: list[str] = []
    for message in msgs:
        role = message.get("role", "")
        content = (message.get("content") or "")[:500]
        if role == "user":
            lines.append(f"用户：{content}")
        elif role == "assistant":
            lines.append(f"助手：{content}")
    return "\n".join(lines)


def _format_artifact_item(art: dict[str, Any]) -> str:
    """把单条评估产物摘要格式化为中文文本。"""
    art_type = art.get("type", "other")
    if art_type == "metric":
        line = (
            f"指标[{art.get('name', '')}] = {art.get('value', '')}"
            f"{(' ' + art['unit']) if art.get('unit') else ''}"
        )
        if art.get("definition"):
            line += f" 口径：{art['definition']}"
        return line
    if art_type == "data_query":
        line = f"数据查询 SQL: {art.get('sql', '')}"
        if art.get("columns"):
            line += f"\n  列: {', '.join(str(c) for c in art['columns'])}"
        if art.get("rows_sample"):
            line += f"\n  样本: {art['rows_sample'][:5]}"
        line += f"\n  总行数: {art.get('rowCount', 0)}"
        return line
    if art_type == "chart":
        line = f"图表 标题: {art.get('title', '')}  类型: {art.get('kind', '')}"
        if art.get("xAxis"):
            line += f"  X轴: {art['xAxis']}"
        if art.get("yAxis"):
            line += f"  Y轴: {art['yAxis']}"
        return line
    if art_type == "geo":
        return (
            f"地图 范围: bbox={art.get('bbox', [])}"
            f"  要素数: {art.get('featureCount', 0)}"
            f"  类型: {art.get('categories', [])}"
        )
    if art_type == "skill":
        return f"Skill 执行: {art.get('skillId', '')}"
    if art_type == "mcp":
        return f"MCP 工具[{art.get('tool', '')}] 结果摘要: {art.get('summary', '')}"
    if art_type in ("ontology_trace", "ontology_attribution"):
        label = "溯源" if art_type == "ontology_trace" else "归因"
        return f"本体{label}: {art.get('summary', '')}"
    return f"{art}"


def format_artifacts_for_prompt(artifacts_by_round: list[dict]) -> str:
    """把评估产物 JSON 渲染成按轮次分组的可读文本。"""
    if not artifacts_by_round:
        return ""
    sections: list[str] = []
    for round_block in artifacts_by_round:
        round_num = round_block.get("round", "?")
        items = round_block.get("items", [])
        if not items:
            continue
        section_lines = [f"── 第 {round_num} 轮产物 ──"]
        grouped: dict[str, list[dict]] = {}
        for art in items:
            grouped.setdefault(art.get("type", "other"), []).append(art)
        for priority_type in _MEMORY_PRIORITY_ORDER:
            for art in grouped.get(priority_type, []):
                section_lines.append(_format_artifact_item(art))
        for other_type, values in grouped.items():
            if other_type in _MEMORY_PRIORITY_ORDER:
                continue
            for art in values:
                section_lines.append(_format_artifact_item(art))
        sections.append("\n".join(section_lines))
    return "\n\n".join(sections)


def apply_budget(
    history_text: str,
    artifacts_text: str,
    summary_text: str,
    remaining_budget: int,
) -> tuple[str, str, str, dict]:
    """按剩余预算分档裁剪，返回裁剪后的 (summary, history, artifacts, debug_info)。"""
    used_summary = estimate_tokens(summary_text) if summary_text else 0
    used_history = estimate_tokens(history_text) if history_text else 0
    used_artifacts = estimate_tokens(artifacts_text) if artifacts_text else 0
    total_before = used_summary + used_history + used_artifacts
    debug_info: dict[str, Any] = {
        "budget_remaining": remaining_budget,
        "tokens_before": {
            "summary": used_summary,
            "history": used_history,
            "artifacts": used_artifacts,
            "total": total_before,
        },
        "trim_applied": False,
    }
    if total_before <= remaining_budget:
        debug_info["tier"] = 1
        return summary_text, history_text, artifacts_text, debug_info

    debug_info["trim_applied"] = True

    summary_budget = int(remaining_budget * 0.25)
    if used_summary > summary_budget and summary_text:
        keep_chars = max(int(summary_budget * 2.5), 100)
        summary_text = summary_text[:keep_chars] + "…（摘要截断）"
        used_summary = estimate_tokens(summary_text)

    history_budget = int(remaining_budget * 0.35) - used_summary
    if history_budget > 0 and used_history > history_budget and history_text:
        lines = history_text.split("\n")
        while len(lines) > 4 and estimate_tokens("\n".join(lines)) > history_budget:
            if len(lines) >= 4:
                lines = lines[2:]
            else:
                break
        history_text = "\n".join(lines)
        used_history = estimate_tokens(history_text)

    artifacts_budget = max(remaining_budget - used_summary - used_history, 0)
    if artifacts_budget > 0 and used_artifacts > artifacts_budget and artifacts_text:
        blocks = artifacts_text.split("\n── ")
        kept_blocks: list[str] = []
        for block in blocks:
            if any(key in block for key in ("指标", "数据查询")):
                kept_blocks.append("── " + block if not block.startswith("──") else block)
        artifacts_text = "\n\n".join(kept_blocks) if kept_blocks else ""
        used_artifacts = estimate_tokens(artifacts_text)

    total_after = used_summary + used_history + used_artifacts
    debug_info["tokens_after"] = {
        "summary": used_summary,
        "history": used_history,
        "artifacts": used_artifacts,
        "total": total_after,
    }
    debug_info["tier"] = 3 if total_after > remaining_budget else 2
    return summary_text, history_text, artifacts_text, debug_info


def prepare_memory(
    session_id: str,
    query: str,
    system_prompt_estimate: str = "",
    llm_config: dict[str, Any] | None = None,
) -> MemoryBundle:
    """读取预算与评估记忆并分档裁剪；任何失败都降级为空记忆。"""
    bundle = MemoryBundle()
    if not session_id:
        return bundle
    try:
        config = llm_config if llm_config is not None else _load_llm_config()
        context_window = load_context_window_from_config(config)
        alloc = allocate_budget(context_window, system_prompt_estimate or "SYSTEM", query)

        history_text = load_history_dialogue(session_id)

        summary_text = ""
        try:
            ctx_resp = chat_client.get_context(session_id, context_type="summary")
            if ctx_resp.get("success"):
                summary_text = (ctx_resp.get("data") or {}).get("content", "") or ""
        except Exception as exc:
            logger.debug("加载记忆 summary 失败（新会话无数据属正常）: %s", exc)

        artifacts_text = ""
        try:
            art_resp = chat_client.get_context(session_id, context_type="artifact")
            if art_resp.get("success"):
                raw = (art_resp.get("data") or {}).get("content", "") or ""
                if raw:
                    try:
                        rounds = json.loads(raw)
                        if isinstance(rounds, list):
                            artifacts_text = format_artifacts_for_prompt(rounds)
                    except json.JSONDecodeError:
                        logger.warning("记忆 artifact JSON 解析失败，跳过")
        except Exception as exc:
            logger.debug("加载记忆 artifact 失败（新会话无数据属正常）: %s", exc)

        if summary_text or history_text or artifacts_text:
            summary_text, history_text, artifacts_text, debug_info = apply_budget(
                history_text, artifacts_text, summary_text, alloc.remaining_for_memory
            )
            bundle.budget_info = {
                "contextWindow": context_window,
                "remainingForMemory": alloc.remaining_for_memory,
                "responseReserve": alloc.response_reserve,
                **debug_info,
            }
            logger.info(
                "评估记忆预算: window=%s, tier=%s, summary=%s, history=%s, artifacts=%s",
                context_window,
                debug_info.get("tier"),
                estimate_tokens(summary_text),
                estimate_tokens(history_text),
                estimate_tokens(artifacts_text),
            )
        else:
            bundle.budget_info = {
                "contextWindow": context_window,
                "remainingForMemory": alloc.remaining_for_memory,
                "responseReserve": alloc.response_reserve,
                "tier": 0,
            }
        bundle.summary = summary_text
        bundle.history = history_text
        bundle.artifacts = artifacts_text
    except Exception as exc:
        logger.warning("评估记忆准备失败，降级为无历史模式: %s", exc)
        bundle.budget_info = {"error": str(exc)[:200]}
    return bundle


def extract_artifacts(turn_result: dict) -> list[dict]:
    """从一轮评估结果中提取产物摘要。

    丢弃冗长的 rawResults 原始数据行（只留前 10 行样本 + 行数），
    保留对追问最有价值的字段：指标值、SQL、图表标题、地图范围。
    """
    artifacts: list[dict] = []
    result = turn_result or {}

    # 1. 指标计算结果
    for metric in (result.get("metricResults") or []):
        artifacts.append({
            "type": "metric",
            "name": metric.get("metricName", ""),
            "value": str(metric.get("value", ""))[:50],
            "unit": metric.get("unit", ""),
            "definition": (metric.get("definition") or metric.get("description") or "")[:200],
        })

    # 2. 数据查询：优先使用 stepResults，兼容旧结果只有 rawResults 的情况
    step_results = result.get("stepResults")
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
        rows = result.get("rawResults") or []
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            artifacts.append({
                "type": "data_query",
                "sql": str(result.get("generatedSql") or "")[:500],
                "columns": [
                    str(c) for c in (result.get("columns") or [])
                ][:12] or [str(key) for key in list(rows[0].keys())[:12]],
                "rows_sample": [
                    {k: str(v)[:30] for k, v in list(row.items())[:10]}
                    for row in rows[:10] if isinstance(row, dict)
                ],
                "rowCount": int(result.get("totalRows") or len(rows)),
            })

    # 3. 图表配置：chartConfig 可能是单个对象，也可能是列表
    charts = result.get("chartConfig")
    if isinstance(charts, dict):
        charts = [charts]
    if not isinstance(charts, list):
        charts = []
    for chart in charts:
        if not isinstance(chart, dict):
            continue
        artifacts.append({
            "type": "chart",
            "title": chart.get("title", ""),
            "kind": chart.get("kind", chart.get("type", "")),
            "xAxis": chart.get("xAxis", ""),
            "yAxis": chart.get("yAxis", ""),
        })

    # 4. 地图产物：范围 + 要素类型
    for geo in (result.get("geoArtifacts") or []):
        artifacts.append({
            "type": "geo",
            "bbox": geo.get("bbox", []),
            "featureCount": geo.get("featureCount", 0),
            "categories": geo.get("categories", [])[:4],
        })

    # 5. Skill / MCP / 本体溯源
    if result.get("executedSkillId"):
        artifacts.append({"type": "skill", "skillId": result["executedSkillId"]})
    for mcp in (result.get("mcpResults") or []):
        artifacts.append({
            "type": "mcp",
            "tool": mcp.get("tool", ""),
            "summary": (mcp.get("summary") or mcp.get("result") or "")[:300],
        })
    if result.get("ontology_trace"):
        artifacts.append({"type": "ontology_trace", "summary": str(result["ontology_trace"])[:300]})
    if result.get("ontology_attribution"):
        artifacts.append({"type": "ontology_attribution", "summary": str(result["ontology_attribution"])[:300]})

    return artifacts


def _read_artifact_rounds(session_id: str) -> list[dict]:
    """读取会话已写入的 artifact 轮次列表，失败返回空列表。"""
    try:
        resp = chat_client.get_context(session_id, context_type="artifact")
        if not resp.get("success"):
            return []
        raw = (resp.get("data") or {}).get("content", "") or ""
        if not raw:
            return []
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []


async def _summarize_artifacts(
    old_rounds: list[dict],
    llm_call_fn: Callable[[str, str], Awaitable[str]],
) -> str:
    """调用大模型把旧轮次产物压缩为自然语言总结。"""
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
    result = await llm_call_fn(system, user)
    return str(result or "").strip()[:1500]


async def compact_memory_async(
    session_id: str,
    llm_call_fn: Callable[[str, str], Awaitable[str]],
    keep_recent: int = 2,
) -> None:
    """异步压缩评估记忆：旧轮次产物生成 summary，artifact 只保留最近 N 轮。"""
    try:
        all_rounds = _read_artifact_rounds(session_id)
        if len(all_rounds) < 4:
            return
        old_rounds = all_rounds[:-keep_recent]
        recent_rounds = all_rounds[-keep_recent:]
        try:
            summary_text = await _summarize_artifacts(old_rounds, llm_call_fn)
        except Exception as exc:
            logger.warning("评估记忆压缩 LLM 调用失败，跳过: %s", exc)
            return
        if not summary_text:
            return
        chat_client.update_context(
            session_id,
            content=summary_text,
            context_type="summary",
            token_estimate=estimate_tokens(summary_text),
        )
        trimmed_json = json.dumps(recent_rounds, ensure_ascii=False)
        chat_client.update_context(
            session_id,
            content=trimmed_json,
            message_range=f"LATEST-{keep_recent}",
            context_type="artifact",
            token_estimate=estimate_tokens(trimmed_json),
        )
        logger.info(
            "评估记忆压缩完成: sid=%s, 保留轮次=%s, artifact_tokens=%s, summary_tokens=%s",
            session_id,
            keep_recent,
            estimate_tokens(trimmed_json),
            estimate_tokens(summary_text),
        )
    except Exception as exc:
        logger.warning("评估异步记忆压缩异常: %s", exc)


def save_turn_memory(
    session_id: str,
    artifacts: list[dict[str, Any]],
    seq_asst: int,
    *,
    llm_call_fn: Callable[[str, str], Awaitable[str]] | None = None,
) -> None:
    """每轮结束后写入评估产物，并按 token 预算决定是否触发异步压缩。"""
    if not session_id or not artifacts:
        return
    try:
        existing_rounds = _read_artifact_rounds(session_id)
        existing_rounds.append({"round": seq_asst, "items": artifacts})
        merged_json = json.dumps(existing_rounds, ensure_ascii=False)
        token_est = estimate_tokens(merged_json)
        chat_client.update_context(
            session_id,
            content=merged_json,
            context_type="artifact",
            message_range=f"1-{seq_asst}",
            token_estimate=token_est,
        )

        config = _load_llm_config()
        context_window = load_context_window_from_config(config)
        response_reserve = max(int(context_window / 3), 1024)
        summary_tokens = 0
        try:
            s_resp = chat_client.get_context(session_id, context_type="summary")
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
            logger.info(
                "评估记忆预算触发异步压缩: sid=%s, rounds=%s, artifact_tokens=%s",
                session_id,
                len(existing_rounds),
                token_est,
            )
            if llm_call_fn is not None:
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(compact_memory_async(session_id, llm_call_fn))
                except RuntimeError:
                    asyncio.run(compact_memory_async(session_id, llm_call_fn))
    except Exception as exc:
        logger.warning("保存本轮评估记忆失败（不影响主流程）: %s", exc)
