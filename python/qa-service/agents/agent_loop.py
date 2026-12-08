"""受限全局 Agent 循环。

文件定位：qa-service 的 agents 层调度模块，位于评估分析快速通道之后。

作用：
    在「本体指标」「Skill 编排」都未命中时，按预算从工具注册表中挑选只读能力，
    执行「规划 → 调用 → 观察」循环并输出统一事件。
    循环本身不做写操作、不直接拼接 SQL，所有能力都复用既有实现；
    开关关闭或循环失败时由调用方降级到现有 ReAct 工作流，保证行为可回退。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Callable

from agents.event_protocol import result_event, step_event
from agents.tool_registry import get_tool

logger = logging.getLogger("evaluation.agent_loop")

# 开关与预算配置项
_ENV_FLAG = "AGENT_LOOP_ENABLED"
_ENV_MAX_TURNS = "AGENT_LOOP_MAX_TURNS"
_ENV_TIMEOUT = "AGENT_LOOP_TIMEOUT"

_TRUTHY = {"1", "true", "yes", "on"}

# 本阶段允许全局循环直接调度的能力（本体指标已在快速通道执行过，不重复）
_LOOP_TOOL_NAMES = ("knowledge_qa", "data_query", "ontology_trace", "ontology_attribution")


class AgentLoopError(RuntimeError):
    """全局循环无法收敛或执行失败，调用方应降级到标准工作流。"""


def agent_loop_enabled() -> bool:
    """读取全局循环开关，默认关闭。"""
    return os.getenv(_ENV_FLAG, "false").strip().lower() in _TRUTHY


@dataclass
class _ToolContext:
    """工具执行上下文，避免每个适配器都重复传递长参数列表。"""

    question: str
    session_id: str = ""
    database_id: str = ""
    database_name: str = ""
    attachment_text: str = ""
    ontology_id: str = ""
    dimensions: dict[str, str] = field(default_factory=dict)
    llm_call_fn: Callable[..., Any] | None = None


@dataclass
class _ToolOutcome:
    """一次能力执行的结果。

    final_answer 非空表示可以直接收敛为最终结论；否则只作为观察继续循环。
    """

    summary: str
    final_answer: str = ""
    result: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _Plan:
    """一轮规划的解析结果。"""

    action: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    final_answer: str = ""


@dataclass(frozen=True)
class _LoopBudget:
    """循环硬预算，防止弱模型或异常场景无限消耗。"""

    max_turns: int = 3
    timeout_seconds: float = 180.0
    llm_timeout: float = 60.0
    tool_timeout: float = 150.0


# ─── 能力适配器：只做参数适配，内部逻辑完全复用现有实现 ───────────────

async def _tool_knowledge(inputs: dict[str, Any], ctx: _ToolContext) -> _ToolOutcome:
    """知识问答：复用统一问答的知识库检索 + 大模型回答。"""
    query = str(inputs.get("query") or ctx.question).strip()
    top_k = _safe_int(inputs.get("topK"), default=5, low=1, high=10)

    from unified_api import _rag_qa

    references, answer = await _rag_qa(query, top_k)
    answer = (answer or "").strip()
    result = {
        "type": "general",
        "final_answer": answer,
        "analysis": answer,
        "intent": "知识问答",
        "query_type": "general_analysis",
        "need_conclusion": True,
        "references": references,
    }
    return _ToolOutcome(summary=(answer or "知识库未返回内容")[:800],
                        final_answer=answer, result=result)


async def _tool_data_query(inputs: dict[str, Any], ctx: _ToolContext) -> _ToolOutcome:
    """数据查询：委托既有 ReAct 工作流，保留已验证的探索与 SQL 管线。"""
    if not ctx.database_id:
        raise AgentLoopError("未选择数据源，无法执行数据查询")

    from agents.react_workflow import run_react_workflow

    question = str(inputs.get("question") or ctx.question).strip()
    final_answer = ""
    result: dict[str, Any] = {}

    async for event in run_react_workflow(
        question=question,
        llm_call_fn=ctx.llm_call_fn,
        session_id=ctx.session_id,
        database_id=ctx.database_id,
        database_name=ctx.database_name,
        attachment_text=ctx.attachment_text,
        ontology_id=ctx.ontology_id,
    ):
        event_type = event.get("type")
        if event_type == "error":
            raise AgentLoopError(str(event.get("message") or "数据查询失败"))
        if event_type == "result":
            result = dict(event.get("result") or {})
            final_answer = str(
                event.get("final_answer") or result.get("final_answer") or "")

    if not final_answer and not result:
        raise AgentLoopError("数据查询未返回结果")
    return _ToolOutcome(summary=(final_answer or "数据查询完成")[:800],
                        final_answer=final_answer, result=result)


async def _tool_ontology_trace(inputs: dict[str, Any], ctx: _ToolContext) -> _ToolOutcome:
    """数据溯源：复用本体语义能力的 trace 实现。"""
    if not ctx.ontology_id:
        raise AgentLoopError("未选择参考本体，无法执行数据溯源")

    from ontology_semantic import SemanticRequest, trace

    payload = await trace(_semantic_request(inputs, ctx))
    detail = payload.get("data") or {}
    steps = detail.get("steps") or []
    metric = detail.get("metric") or {}

    if steps:
        lines = [
            f"{item.get('level', '')}：{item.get('title', '')}"
            f"（{item.get('detail', '')}）"
            for item in steps[:6]
        ]
        answer = "数据溯源结果：\n" + "\n".join(lines)
    else:
        answer = f"已完成「{metric.get('name') or '指标'}」的数据溯源"

    result = {
        "type": "general",
        "final_answer": answer,
        "analysis": answer,
        "intent": "数据溯源",
        "query_type": "ontology_trace",
        "need_conclusion": True,
        "traceDetail": detail,
    }
    return _ToolOutcome(summary=answer[:800], final_answer=answer, result=result)


async def _tool_ontology_attribution(inputs: dict[str, Any], ctx: _ToolContext) -> _ToolOutcome:
    """归因分析：复用本体语义能力的 attribution 实现。"""
    if not ctx.ontology_id:
        raise AgentLoopError("未选择参考本体，无法执行归因分析")

    from ontology_semantic import SemanticRequest, attribution

    payload = await attribution(_semantic_request(inputs, ctx))
    detail = payload.get("data") or {}
    causes = detail.get("causes") or []

    if causes:
        lines = [
            f"{item.get('title', '')}：{item.get('detail', '')}"
            for item in causes[:5]
        ]
        answer = "归因分析结果：\n" + "\n".join(lines)
    else:
        answer = "已完成归因分析，未发现明显异常因素"

    result = {
        "type": "general",
        "final_answer": answer,
        "analysis": answer,
        "intent": "归因分析",
        "query_type": "ontology_attribution",
        "need_conclusion": True,
        "attributionDetail": detail,
    }
    return _ToolOutcome(summary=answer[:800], final_answer=answer, result=result)


# 能力名 → 适配器
_ADAPTERS: dict[str, Callable[[dict[str, Any], _ToolContext], Any]] = {
    "knowledge_qa": _tool_knowledge,
    "data_query": _tool_data_query,
    "ontology_trace": _tool_ontology_trace,
    "ontology_attribution": _tool_ontology_attribution,
}


# ─── 循环主流程 ───────────────────────────────────────────────

async def run_agent_loop(
    question: str,
    llm_call_fn: Callable[[str, str], Any],
    *,
    session_id: str = "",
    database_id: str = "",
    database_name: str = "",
    attachment_text: str = "",
    ontology_id: str = "",
    dimensions: dict[str, str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """执行受限全局循环。

    事件约定：
        - step：规划与能力调用进度；
        - result：最终结论；
        - 失败时抛出 AgentLoopError，由调用方降级处理。

    Args:
        question: 用户问题。
        llm_call_fn: 大模型调用函数，签名为 (system_prompt, user_message)。
        session_id: 会话 ID。
        database_id: 数据源 ID，为空时不可使用数据查询能力。
        database_name: 数据源名称。
        attachment_text: 附件文本。
        ontology_id: 参考本体 ID，为空时不可使用溯源与归因能力。
        dimensions: 用户确认过的维度口径。

    Yields:
        dict: 统一事件。
    """
    ctx = _ToolContext(
        question=question,
        session_id=session_id,
        database_id=database_id,
        database_name=database_name,
        attachment_text=attachment_text,
        ontology_id=ontology_id,
        dimensions=dict(dimensions or {}),
        llm_call_fn=llm_call_fn,
    )
    available = _available_catalog(ctx)
    if not available:
        raise AgentLoopError("当前上下文没有可用的只读能力")

    available_names = {entry["name"] for entry in available}
    budget = _read_budget()
    start_at = time.monotonic()
    conversation = ""
    used_tools: list[str] = []
    last_signature = ""
    turns = 0

    yield step_event(
        {
            "step": "agent-1",
            "description": "全局调度",
            "status": "in_progress",
            "detail": f"可用只读能力 {len(available)} 个，正在规划执行路径...",
            "progress": 0,
        },
        session_id=session_id,
    )

    while turns < budget.max_turns:
        if time.monotonic() - start_at > budget.timeout_seconds:
            raise AgentLoopError("全局调度超时，未能收敛")
        turns += 1

        raw = await _call_llm(
            llm_call_fn,
            _build_system_prompt(available),
            _build_user_message(question, conversation),
            timeout=budget.llm_timeout,
        )
        plan = _parse_plan(raw)

        if plan.final_answer:
            yield step_event(
                {
                    "step": "agent-final",
                    "description": "结果收敛",
                    "status": "completed",
                    "detail": f"共 {turns} 轮规划，未调用外部能力",
                    "progress": 100,
                },
                session_id=session_id,
            )
            yield result_event(
                _final_result(plan.final_answer, used_tools, turns),
                plan.final_answer,
                session_id=session_id,
            )
            return

        action = plan.action
        if not action:
            # 无法解析出结构化动作时，按最终答案处理，避免把过程文本当成工具名
            text = str(raw or "").strip()
            if text:
                yield result_event(
                    _final_result(text, used_tools, turns),
                    text,
                    session_id=session_id,
                )
                return
            raise AgentLoopError("规划结果为空")

        if action not in available_names or action not in _ADAPTERS:
            conversation += (
                f"\n[第{turns}轮错误] 能力「{action}」不可用，"
                f"可选：{', '.join(sorted(available_names))}"
            )
            continue

        signature = f"{action}:{json.dumps(plan.inputs, sort_keys=True, ensure_ascii=False)}"
        if signature == last_signature:
            conversation += "\n[提示] 检测到重复调用同一能力，请直接给出结论"
            continue
        last_signature = signature

        display_name = _display_name(action)
        yield step_event(
            {
                "step": f"agent-tool-{len(used_tools) + 1}",
                "description": f"调用能力：{display_name}",
                "status": "in_progress",
                "detail": plan.reason or "按规划调用只读能力",
                "progress": 20,
            },
            session_id=session_id,
        )

        try:
            outcome = await asyncio.wait_for(
                _execute_adapter(action, plan.inputs, ctx),
                timeout=budget.tool_timeout,
            )
        except AgentLoopError:
            raise
        except Exception as exc:
            logger.warning("能力 %s 执行失败：%s", action, exc)
            conversation += f"\n[第{turns}轮观察] 能力「{action}」执行失败：{str(exc)[:200]}"
            yield step_event(
                {
                    "step": f"agent-tool-{len(used_tools) + 1}",
                    "description": f"调用能力：{display_name}",
                    "status": "error",
                    "detail": f"执行失败：{str(exc)[:200]}",
                    "progress": 0,
                },
                session_id=session_id,
            )
            continue

        used_tools.append(action)
        yield step_event(
            {
                "step": f"agent-tool-{len(used_tools)}",
                "description": f"调用能力：{display_name}",
                "status": "completed",
                "detail": outcome.summary[:200],
                "progress": 100,
            },
            session_id=session_id,
        )

        if outcome.final_answer:
            result = outcome.result or _final_result(outcome.final_answer, used_tools, turns)
            result.setdefault("agentPlan", {"turns": turns, "tools": list(used_tools)})
            yield result_event(result, outcome.final_answer, session_id=session_id)
            return

        conversation += f"\n[第{turns}轮观察] {outcome.summary}"

    raise AgentLoopError("全局调度在预算内未收敛")


async def _execute_adapter(action: str, inputs: dict[str, Any], ctx: _ToolContext) -> _ToolOutcome:
    """执行能力适配器，兼容同步与异步实现。"""
    outcome = _ADAPTERS[action](inputs, ctx)
    if inspect.isawaitable(outcome):
        return await outcome
    return outcome


async def _call_llm(
    llm_call_fn: Callable[[str, str], Any],
    system_prompt: str,
    user_message: str,
    *,
    timeout: float,
) -> str:
    """调用大模型并统一超时与同步/异步差异。"""
    try:
        result = llm_call_fn(system_prompt, user_message)
        if inspect.isawaitable(result):
            result = await asyncio.wait_for(result, timeout=timeout)
        return str(result or "")
    except asyncio.TimeoutError as exc:
        raise AgentLoopError("规划调用超时") from exc
    except Exception as exc:
        raise AgentLoopError(f"规划调用失败：{str(exc)[:200]}") from exc


def _available_catalog(ctx: _ToolContext) -> list[dict[str, Any]]:
    """按当前上下文筛出可用的只读能力清单。"""
    names: list[str] = ["knowledge_qa"]
    if ctx.database_id:
        names.append("data_query")
    if ctx.ontology_id:
        names.extend(["ontology_trace", "ontology_attribution"])

    entries: list[dict[str, Any]] = []
    for name in names:
        spec = get_tool(name)
        if spec and spec.read_only and name in _LOOP_TOOL_NAMES:
            entries.append(spec.to_catalog_entry())
    # 注册表统一排序，保证提示词稳定、便于复现
    order = {name: index for index, name in enumerate(names)}
    entries.sort(key=lambda entry: order.get(entry["name"], 99))
    return entries


def _build_system_prompt(available: list[dict[str, Any]]) -> str:
    """构建调度提示词。"""
    catalog = json.dumps(available, ensure_ascii=False, indent=2)
    return (
        "你是评估分析系统的总调度器。请根据用户问题，从能力清单中选择一个最合适的能力，"
        "或者直接给出最终回答。\n"
        "要求：\n"
        "1. 只输出一个 JSON 对象，不要 Markdown、不要解释文字；\n"
        "2. 选择能力时输出 {\"action\":\"能力名\",\"input\":{...},\"reason\":\"选择理由\"}；\n"
        "3. 直接回答时输出 {\"final_answer\":\"回答内容\"}；\n"
        "4. input 必须符合该能力的 inputSchema，不得编造参数；\n"
        "5. 本体指标口径已在上一阶段尝试过且未命中，不要重复尝试；\n"
        "6. 问题涉及具体数据统计且存在 data_query 时，优先选 data_query；"
        "概念、定义、原理类问题才选 knowledge_qa；\n"
        "7. 追问结果如何计算时选 ontology_trace，追问原因时选 ontology_attribution；\n"
        "8. 没有合适能力时直接用 final_answer 说明原因，不要强行调用。\n\n"
        f"能力清单：\n{catalog}"
    )


def _build_user_message(question: str, conversation: str) -> str:
    """构建本轮用户消息，带上历史观察。"""
    if not conversation:
        return f"用户问题：{question}"
    return (
        f"用户问题：{question}\n\n"
        f"此前执行记录：\n{conversation.strip()}\n\n"
        "请根据以上观察，输出下一步 JSON。"
    )


def _parse_plan(raw: str) -> _Plan:
    """解析模型输出。

    兼容：纯 JSON、代码块包裹、前后夹杂解释文字；无法解析时把全文当作最终答案。
    """
    text = _strip_code_fence(str(raw or "").strip())
    if not text:
        return _Plan()

    payload: dict[str, Any] | None = None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            payload = parsed
    except json.JSONDecodeError:
        payload = _extract_json_object(text)

    if payload is None:
        return _Plan(final_answer=text)

    action = str(payload.get("action") or payload.get("tool") or payload.get("name") or "").strip()
    raw_inputs = payload.get("input") or payload.get("arguments") or payload.get("params") or {}
    inputs = raw_inputs if isinstance(raw_inputs, dict) else {}
    final_answer = str(
        payload.get("final_answer") or payload.get("answer") or payload.get("final") or "").strip()
    reason = str(payload.get("reason") or "").strip()
    return _Plan(action=action, inputs=inputs, reason=reason, final_answer=final_answer)


def _strip_code_fence(text: str) -> str:
    """去除 Markdown 代码块包裹。"""
    return re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text, flags=re.MULTILINE).strip()


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """从夹杂文字的响应中提取第一个 JSON 对象。"""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _final_result(final_answer: str, used_tools: list[str], turns: int) -> dict[str, Any]:
    """构造统一结果结构，兼容前端现有结果卡。"""
    return {
        # 复用 general 类型，让前端现有结果卡直接展示结论，无需改造模板
        "type": "general",
        "final_answer": final_answer,
        "analysis": final_answer,
        "intent": "全局调度",
        "query_type": "agent_loop",
        "need_conclusion": True,
        "agentPlan": {"turns": turns, "tools": list(used_tools)},
    }


def _semantic_request(inputs: dict[str, Any], ctx: _ToolContext):
    """构造本体语义请求对象（延迟导入，避免启动期加载重型依赖）。"""
    from ontology_semantic import SemanticRequest

    return SemanticRequest(
        ontologyId=ctx.ontology_id,
        question=str(inputs.get("question") or ctx.question),
        metricKey=str(inputs.get("metricKey") or ""),
        side=str(inputs.get("side") or "red"),
        profile=str(inputs.get("profile") or "v1.2"),
        dimensions=inputs.get("dimensions") or ctx.dimensions or {},
    )


def _display_name(action: str) -> str:
    """读取能力中文名，未登记时退回能力名。"""
    spec = get_tool(action)
    return spec.display_name if spec else action


def _safe_int(value: Any, *, default: int, low: int, high: int) -> int:
    """把任意输入收敛为区间内的整数，避免非法参数打断流程。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def _read_int_env(name: str, default: int, low: int, high: int) -> int:
    """读取整数环境变量并收敛到安全区间。"""
    return _safe_int(os.getenv(name), default=default, low=low, high=high)


def _read_budget() -> _LoopBudget:
    """读取循环预算。"""
    max_turns = _read_int_env(_ENV_MAX_TURNS, default=3, low=1, high=5)
    timeout = _read_int_env(_ENV_TIMEOUT, default=180, low=30, high=600)
    return _LoopBudget(
        max_turns=max_turns,
        timeout_seconds=float(timeout),
        llm_timeout=60.0,
        tool_timeout=float(min(150, timeout)),
    )
