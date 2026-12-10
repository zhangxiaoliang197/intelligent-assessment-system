"""路由计划执行器。

文件定位：qa-service 的 agents 层新增模块，承接 intent_router 生成的计划。

作用：
    1. 按依赖顺序执行一个或多个能力，转发子工作流的 step 事件；
    2. 对失败步骤做有限重试：只读能力最多一次，MCP 不自动重试；
    3. 汇总 observation、检测数值冲突并调用组装器生成最终结果；
    4. 执行失败时抛出 RouteExecutionError，由入口返回明确错误，不回退整条链路。

说明：
    v1 按计划顺序执行，parallel_groups 只作为计划审计信息，暂不并发。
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
from typing import Any, AsyncGenerator

from agents.errors import (
    ACTION_RETRY,
    EvaluationError,
    EXECUTION_RETRYABLE,
)
from agents.event_protocol import result_event, step_event
from agents.intent_router import (
    RouteContext,
    RoutePlan,
    RouteStep,
    RouteClarificationRequired,
    RouterPlanningError,
    build_candidates,
    max_retries,
    overall_timeout,
    plan_route,
)
from agents.route_assembler import (
    RouteAssemblyError,
    assemble_route_result,
    build_direct_answer_messages,
    build_direct_result,
    detect_conflicts,
    extract_observations,
    extract_observations_with_llm,
    generate_direct_answer,
)
from agents.tool_registry import get_tool

logger = logging.getLogger("evaluation.route_executor")

# 允许自动重试的只读能力；MCP 具有外部副作用，固定不重试
_READ_ONLY_TOOLS = {
    "knowledge_qa",
    "direct_answer",
    "metric_query",
    "data_query",
    "combat_effectiveness",
    "air_superiority",
    "result_transform",
    "skill_run",
    "ontology_trace",
    "ontology_attribution",
}

_MAX_LLM_EXTRACTIONS = 2


class RouteExecutionError(EvaluationError):
    """路由执行失败，携带步骤信息和已完成步骤，入口直接展示。"""

    def __init__(
        self,
        message: str,
        *,
        step_id: str = "",
        tool: str = "",
        reason: str = "",
        retries: int = 0,
        completed: list[str] | None = None,
        partial_result: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="ROUTE_EXECUTION_FAILED",
            message=message,
            category=EXECUTION_RETRYABLE,
            recoverable=True,
            action=ACTION_RETRY,
            hint="请查看已完成步骤和失败原因后重试。",
            detail=reason,
            attempts=retries,
            completed_steps=completed or [],
            partial_result=partial_result,
        )
        self.step_id = step_id
        self.tool = tool
        self.reason = reason
        self.retries = retries
        self.completed = completed or []

    def describe(self) -> str:
        """生成面向用户的错误描述，带上已完成步骤。"""
        text = str(self)
        if self.completed:
            text += "；已完成：" + "；".join(self.completed[:5])
        return text


class RouteStepError(RuntimeError):
    """单个步骤失败，携带是否允许重试。"""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class StepOutcome:
    """一步执行结果。"""

    step_id: str
    tool: str
    status: str = "completed"  # completed / empty / failed
    summary: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    retries: int = 0
    duration_ms: int = 0


@dataclass
class _OutcomeWrapper:
    """适配器内部使用的完成信号，不直接下发给前端。"""

    outcome: StepOutcome


async def run_evaluation_router(
    ctx: RouteContext,
    llm_call_fn,
) -> AsyncGenerator[dict[str, Any], None]:
    """执行一次完整的意图识别、规划与能力执行。

    Args:
        ctx: 路由上下文。
        llm_call_fn: 大模型调用函数，签名为 (system_prompt, user_message)。

    Yields:
        dict: 与评估分析流式入口兼容的 step / result 事件。

    Raises:
        RouterPlanningError: 规划失败，入口可回退既有链路。
        RouteExecutionError: 执行失败，入口应返回明确错误。
    """
    ctx.llm_call_fn = llm_call_fn

    yield step_event(
        {
            "step": "route-plan",
            "description": "意图识别与任务规划",
            "status": "in_progress",
            "detail": "正在分析问题并发现可用能力...",
            "progress": 0,
        },
        session_id=ctx.session_id,
    )

    try:
        candidates = await build_candidates(ctx)
        plan = await plan_route(ctx, candidates, llm_call_fn)
    except RouteClarificationRequired as exc:
        yield step_event(
            {
                "step": "route-plan",
                "description": "意图识别与任务规划",
                "status": "completed",
                "detail": "已匹配 MCP 工具，需要补充参数",
                "progress": 100,
            },
            session_id=ctx.session_id,
        )
        result = _clarification_result(ctx, exc)
        _attach_schema_context(result, ctx)
        yield result_event(
            result,
            str(result.get("final_answer") or ""),
            session_id=ctx.session_id,
        )
        return
    except RouterPlanningError as exc:
        yield step_event(
            {
                "step": "route-plan",
                "description": "意图识别与任务规划",
                "status": "error",
                "detail": f"规划失败：{str(exc)[:200]}",
                "progress": 0,
            },
            session_id=ctx.session_id,
        )
        raise
    except Exception as exc:
        yield step_event(
            {
                "step": "route-plan",
                "description": "意图识别与任务规划",
                "status": "error",
                "detail": f"规划异常：{str(exc)[:200]}",
                "progress": 0,
            },
            session_id=ctx.session_id,
        )
        raise RouterPlanningError(f"路由规划异常：{str(exc)[:200]}") from exc

    tool_names = "、".join(_tool_label(step.tool) for step in plan.steps)
    plan_detail = (
        f"意图：{plan.intent}；计划：{tool_names or '直接回答'}；"
        f"置信度：{plan.confidence:.2f}"
    )
    yield step_event(
        {
            "step": "route-plan",
            "description": "意图识别与任务规划",
            "status": "completed",
            "detail": plan_detail,
            "thinking": json.dumps(
                plan.to_public_dict(), ensure_ascii=False, default=str
            ),
            "progress": 100,
        },
        session_id=ctx.session_id,
    )

    if not plan.needs_tools:
        # 第二段：路由阶段只负责判定与概述，完整回答单独生成。
        # 路由输出被约束为纯 JSON，换行与 Markdown 会被压缩成一整段，
        # 因此必须再调用一次不带 JSON 约束的大模型来组织排版。
        yield step_event(
            {
                "step": "route-answer",
                "description": "生成说明性回答",
                "status": "in_progress",
                "detail": "正在按结构化格式整理回答...",
                "progress": 20,
            },
            session_id=ctx.session_id,
        )
        draft = plan.final_answer.strip()
        answer = ""
        try:
            answer = await generate_direct_answer(ctx, plan, ctx.llm_call_fn)
        except Exception as exc:
            logger.warning("说明性回答二次生成失败，回退路由草稿：%s", _error_text(exc))
        generated = bool(answer)
        if not answer:
            answer = draft or "本次未能生成回答，请重试。"
        plan.final_answer = answer
        yield step_event(
            {
                "step": "route-answer",
                "description": "生成说明性回答",
                "status": "completed",
                "detail": (
                    "回答已按结构化格式生成"
                    if generated
                    else "回答生成失败，已返回路由概述"
                ),
                "progress": 100,
            },
            session_id=ctx.session_id,
        )
        result = build_direct_result(ctx, plan)
        _attach_schema_context(result, ctx)
        yield result_event(
            result,
            answer,
            session_id=ctx.session_id,
        )
        return

    deadline = time.monotonic() + _budget_seconds(ctx)
    outcomes: dict[str, StepOutcome] = {}
    last_error: RouteExecutionError | None = None

    for step in plan.steps:
        if time.monotonic() >= deadline:
            last_error = RouteExecutionError(
                "路由整体执行超时",
                completed=_completed_labels(outcomes),
            )
            if _completed_labels(outcomes):
                break
            raise last_error

        yield step_event(
            {
                "step": f"route-step-{step.id}",
                "description": f"执行能力：{_tool_label(step.tool)}",
                "status": "in_progress",
                "detail": step.purpose or "按路由计划执行",
                "progress": 10,
            },
            session_id=ctx.session_id,
        )

        dependency_error = _dependency_error(step, outcomes)
        if dependency_error:
            outcomes[step.id] = StepOutcome(
                step_id=step.id,
                tool=step.tool,
                status="failed",
                error=dependency_error,
            )
            yield step_event(
                {
                    "step": f"route-step-{step.id}",
                    "description": f"执行能力：{_tool_label(step.tool)}",
                    "status": "error",
                    "detail": dependency_error,
                    "progress": 0,
                },
                session_id=ctx.session_id,
            )
            last_error = RouteExecutionError(
                f"步骤 {step.id}（{_tool_label(step.tool)}）无法执行：{dependency_error}",
                step_id=step.id,
                tool=step.tool,
                reason=dependency_error,
                completed=_completed_labels(outcomes),
            )
            if _completed_labels(outcomes):
                break
            raise last_error

        try:
            bound_input = _apply_bind(step.input, step.bind, outcomes)
        except Exception as exc:
            reason = str(exc)[:300]
            yield step_event(
                {
                    "step": f"route-step-{step.id}",
                    "description": f"执行能力：{_tool_label(step.tool)}",
                    "status": "error",
                    "detail": f"参数绑定失败：{reason}",
                    "progress": 0,
                },
                session_id=ctx.session_id,
            )
            last_error = RouteExecutionError(
                f"步骤 {step.id}（{_tool_label(step.tool)}）参数绑定失败：{reason}",
                step_id=step.id,
                tool=step.tool,
                reason=reason,
                completed=_completed_labels(outcomes),
            )
            if _completed_labels(outcomes):
                break
            raise last_error from exc

        outcome: StepOutcome | None = None
        try:
            async for item in _execute_step(step, bound_input, ctx, outcomes, deadline):
                if isinstance(item, _OutcomeWrapper):
                    outcome = item.outcome
                    continue
                yield item
        except RouteExecutionError as exc:
            if not exc.completed:
                exc.completed = _completed_labels(outcomes)
            if exc.step_id:
                yield step_event(
                    {
                        "step": f"route-step-{exc.step_id}",
                        "description": f"执行能力：{_tool_label(exc.tool)}",
                        "status": "error",
                        "detail": (exc.reason or str(exc))[:200],
                        "progress": 0,
                    },
                    session_id=ctx.session_id,
                )
            last_error = exc
            if _completed_labels(outcomes):
                break
            raise

        if outcome is None:
            last_error = RouteExecutionError(
                f"步骤 {step.id}（{_tool_label(step.tool)}）未返回结果",
                step_id=step.id,
                tool=step.tool,
                completed=_completed_labels(outcomes),
            )
            if _completed_labels(outcomes):
                break
            raise last_error

        outcomes[step.id] = outcome
        if outcome.status == "completed":
            yield step_event(
                {
                    "step": f"route-step-{step.id}",
                    "description": f"执行能力：{_tool_label(step.tool)}",
                    "status": "completed",
                    "detail": (outcome.summary or "执行完成")[:200],
                    "progress": 100,
                },
                session_id=ctx.session_id,
            )
        else:
            yield step_event(
                {
                    "step": f"route-step-{step.id}",
                    "description": f"执行能力：{_tool_label(step.tool)}",
                    "status": "completed",
                    "detail": outcome.summary or "未命中可计算数据",
                    "progress": 100,
                },
                session_id=ctx.session_id,
            )

    completed = [
        outcome for outcome in outcomes.values() if outcome.status == "completed"
    ]
    if not completed:
        if last_error:
            raise last_error
        raise RouteExecutionError(
            "所有能力均未产生可用结果",
            completed=_completed_labels(outcomes),
        )

    if time.monotonic() >= deadline:
        last_error = last_error or RouteExecutionError(
            "路由整体执行超时",
            completed=_completed_labels(outcomes),
        )
    observations = await _collect_observations(completed, llm_call_fn)
    conflicts = detect_conflicts(observations)

    if time.monotonic() >= deadline:
        last_error = last_error or RouteExecutionError(
            "路由整体执行超时",
            completed=_completed_labels(outcomes),
        )

    yield step_event(
        {
            "step": "route-assemble",
            "description": "结果组装",
            "status": "in_progress",
            "detail": f"汇总 {len(completed)} 个能力结果，检测到 {len(conflicts)} 处数值冲突...",
            "progress": 30,
        },
        session_id=ctx.session_id,
    )

    try:
        result = await assemble_route_result(
            ctx,
            plan,
            outcomes,
            observations,
            conflicts,
            llm_call_fn,
        )
    except RouteAssemblyError as exc:
        yield step_event(
            {
                "step": "route-assemble",
                "description": "结果组装",
                "status": "error",
                "detail": f"组装失败：{str(exc)[:200]}",
                "progress": 0,
            },
            session_id=ctx.session_id,
        )
        raise RouteExecutionError(
            f"结果组装失败：{exc}",
            completed=_completed_labels(outcomes),
        ) from exc
    except Exception as exc:
        yield step_event(
            {
                "step": "route-assemble",
                "description": "结果组装",
                "status": "error",
                "detail": f"组装异常：{str(exc)[:200]}",
                "progress": 0,
            },
            session_id=ctx.session_id,
        )
        raise RouteExecutionError(
            f"结果组装异常：{str(exc)[:200]}",
            completed=_completed_labels(outcomes),
        ) from exc

    yield step_event(
        {
            "step": "route-assemble",
            "description": "结果组装",
            "status": "completed",
            "detail": "结果组装完成",
            "progress": 100,
        },
        session_id=ctx.session_id,
    )
    if last_error:
        result["partial"] = True
        result["failedStep"] = last_error.step_id
        result["failedTool"] = _tool_label(last_error.tool) if last_error.tool else ""
        result["failedReason"] = (last_error.reason or str(last_error))[:300]
        result["completedSteps"] = _completed_labels(outcomes)
        if not result.get("final_answer"):
            result["final_answer"] = (
                "已完成部分分析，但有步骤失败："
                + str(result["failedReason"])
            )
    _attach_schema_context(result, ctx)
    yield result_event(
        result,
        str(result.get("final_answer") or ""),
        session_id=ctx.session_id,
    )


async def _execute_step(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
    deadline: float,
) -> AsyncGenerator[Any, None]:
    """执行单步，按能力类型决定是否重试。"""
    adapter = _ADAPTERS.get(step.tool)
    if adapter is None:
        raise RouteExecutionError(
            f"未实现的能力：{step.tool}",
            step_id=step.id,
            tool=step.tool,
        )

    retry_limit = max_retries() if _retryable_tool(step.tool) else 0
    for attempt in range(retry_limit + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RouteExecutionError(
                "路由整体执行超时",
                step_id=step.id,
                tool=step.tool,
            )
        timeout = min(_step_timeout(step.tool), remaining)

        try:
            async for event in _stream_adapter(
                adapter, step, inputs, ctx, outcomes, timeout
            ):
                if isinstance(event, _OutcomeWrapper):
                    event.outcome.retries = attempt
                    yield event
                    return
                yield event
            raise RouteStepError(
                "能力未返回结果",
                retryable=_retryable_tool(step.tool),
            )
        except asyncio.CancelledError:
            raise
        except RouteExecutionError:
            raise
        except Exception as exc:
            retryable = bool(getattr(exc, "retryable", _retryable_tool(step.tool)))
            if not retryable or attempt >= retry_limit:
                reason = _error_text(exc)
                raise RouteExecutionError(
                    f"步骤 {step.id}（{_tool_label(step.tool)}）执行失败：{reason}",
                    step_id=step.id,
                    tool=step.tool,
                    reason=reason,
                    retries=attempt,
                ) from exc
            yield step_event(
                {
                    "step": f"route-step-{step.id}",
                    "description": f"重试：{_tool_label(step.tool)}",
                    "status": "in_progress",
                    "detail": f"第 {attempt + 1} 次执行失败，准备重试：{_error_text(exc)[:120]}",
                    "progress": 10,
                },
                session_id=ctx.session_id,
            )


async def _stream_adapter(
    adapter,
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
    timeout: float,
) -> AsyncGenerator[Any, None]:
    """带单步超时的适配器事件泵。"""
    queue: asyncio.Queue = asyncio.Queue()

    async def pump() -> None:
        try:
            async for event in adapter(step, inputs, ctx, outcomes):
                await queue.put(("event", event))
            await queue.put(("done", None))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 交给消费端决定是否重试
            await queue.put(("error", exc))

    task = asyncio.create_task(pump())
    deadline = time.monotonic() + timeout
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError("能力执行超时")
            kind, payload = await asyncio.wait_for(queue.get(), remaining)
            if kind == "event":
                yield payload
            elif kind == "error":
                raise payload
            else:
                return
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# ── 能力适配器 ────────────────────────────────────────────────────

async def _adapter_knowledge(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """知识库问答适配器。"""
    from unified_api import _rag_qa

    query = _query_with_context(inputs, ctx.question)
    top_k = _safe_int(inputs.get("topK"), default=5, low=1, high=10)
    references, answer = await _rag_qa(query, top_k)
    answer = (answer or "").strip()
    result = {
        "type": "general",
        "final_answer": answer,
        "analysis": answer,
        "intent": "知识问答",
        "query_type": "knowledge_qa",
        "need_conclusion": True,
        "references": references,
    }
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=answer or "知识库未返回内容",
            result=result,
        )
    )


async def _adapter_direct_answer(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """说明性回答适配器。

    只依据数据源语义摘要生成结构化说明，不生成也不执行 SQL；
    与“直接回答”分支共用同一套提示词，保证排版一致。
    """
    question = str(inputs.get("question") or ctx.question).strip()
    system_prompt, user_message = build_direct_answer_messages(ctx, question)
    llm_call_fn = ctx.llm_call_fn
    if llm_call_fn is None:
        raise RouteStepError("未配置大模型调用函数，无法生成说明性回答", retryable=False)

    result = llm_call_fn(system_prompt, user_message)
    if inspect.isawaitable(result):
        result = await result
    answer = str(result or "").strip()
    if not answer:
        raise RouteStepError("说明性回答为空", retryable=True)

    payload = {
        "type": "general",
        "final_answer": answer,
        "analysis": answer,
        "intent": "说明性回答",
        "query_type": "route_direct",
        "need_conclusion": True,
    }
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=answer,
            result=payload,
        )
    )


async def _adapter_metric(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """本体指标适配器。"""
    from evaluation_metric_query import try_answer_metric_question

    question = str(inputs.get("question") or ctx.question).strip()
    metric_keys = inputs.get("metricKeys") or inputs.get("metric_keys")
    if not isinstance(metric_keys, list) or not metric_keys:
        metric_keys = ctx.metric_keys

    payload = await asyncio.to_thread(
        try_answer_metric_question,
        question,
        ctx.ontology_id,
        "v1.2",
        metric_keys,
        ctx.dimensions,
    )
    if not payload:
        yield _OutcomeWrapper(
            StepOutcome(
                step_id=step.id,
                tool=step.tool,
                status="empty",
                summary="未命中可计算的本体指标",
            )
        )
        return

    result = dict(payload.get("result") or {})
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=str(result.get("final_answer") or "指标计算完成"),
            result=result,
        )
    )


async def _run_react_route(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    *,
    route_hint: str,
    label: str,
) -> AsyncGenerator[Any, None]:
    """执行 ReAct 子工作流，跳过内层 orchestrator，只做指定能力。"""
    from agents.react_workflow import run_react_workflow

    question = str(inputs.get("question") or ctx.question).strip()
    captured: dict[str, Any] = {}

    async for event in run_react_workflow(
        question=question,
        llm_call_fn=ctx.llm_call_fn,
        session_id=ctx.session_id,
        database_id=ctx.database_id,
        database_name=ctx.database_name,
        attachment_text=ctx.attachment_text,
        ontology_id=ctx.ontology_id,
        route_hint=route_hint,
        skip_orchestrator=True,
    ):
        event_type = event.get("type")
        if event_type == "step":
            yield event
        elif event_type == "result":
            captured = event
        elif event_type == "error":
            raise RouteStepError(
                str(event.get("message") or f"{label}失败"),
                retryable=True,
            )

    if not captured:
        yield _OutcomeWrapper(
            StepOutcome(
                step_id=step.id,
                tool=step.tool,
                status="empty",
                summary=f"{label}未返回结果",
            )
        )
        return

    result = dict(captured.get("result") or {})
    final_answer = str(
        captured.get("final_answer") or result.get("final_answer") or ""
    )

    # 图表补全：下游工作流拿到的是改写后的 SQL 式问题（"柱状图"等字样常被丢掉），
    # 这里用路由上下文的原始提问判断，必要时按用户要求生成 chartConfig。
    try:
        from agents.chart_intent import ensure_chart_fields, explicit_viz_type, wants_chart

        rows = result.get("rawResults") or []
        if wants_chart(ctx.question) and len(rows) >= 2:
            viz_type = explicit_viz_type(ctx.question) or "bar"
            current = result.get("chartConfig") or {}
            if current.get("vizType") != viz_type:
                result["chartConfig"] = ensure_chart_fields(current, rows, viz_type)
                result["need_chart"] = True
                logger.info("按用户要求补图表: viz=%s rows=%d q=%r",
                            viz_type, len(rows), ctx.question[:40])
    except Exception as exc:
        logger.warning("图表补全失败: %s", exc)

    # SQL 生成失败时 ReAct 仍可能产出“0 行”结论，必须在这里拦截，
    # 否则会把“查询未执行”误报成“数据库没有数据”。
    failure_reason = _data_query_failure_reason(result)
    if failure_reason:
        raise RouteStepError(
            f"{label}未生成有效 SQL，查询未执行：{failure_reason[:200]}",
            retryable=True,
        )

    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=final_answer or f"{label}完成",
            result=result,
        )
    )


async def _adapter_data_query(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """通用数据查询适配器，按数据探索路径执行。"""
    async for event in _run_react_route(
        step, inputs, ctx, route_hint="data_query", label="数据查询"
    ):
        yield event


async def _adapter_combat_effectiveness(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """作战效能分析适配器，直接进入 combat worker。"""
    async for event in _run_react_route(
        step, inputs, ctx, route_hint="combat_effectiveness", label="作战效能分析"
    ):
        yield event


async def _adapter_air_superiority(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """制空权分析适配器，直接进入 air worker。"""
    async for event in _run_react_route(
        step, inputs, ctx, route_hint="air_superiority", label="制空权分析"
    ):
        yield event


async def _adapter_result_transform(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """结果变换适配器，只操作上一轮结果，不重新查库。"""
    from agents.result_transform import run_result_transform

    previous = ctx.previous_result
    if not previous:
        raise RouteStepError("没有可操作的上一轮结果", retryable=False)
    question = str(inputs.get("question") or ctx.question).strip()
    try:
        result = await run_result_transform(question, previous, ctx.llm_call_fn)
    except EvaluationError as exc:
        raise RouteStepError(exc.message, retryable=False) from exc
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=str(result.get("final_answer") or "已基于上一轮结果完成变换"),
            result=result,
        )
    )


async def _adapter_skill(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """Skill 编排适配器，消费 Skill 工作流事件。"""
    from agents.skill_runner import run_skill_workflow

    skill_id = str(inputs.get("skillId") or "").strip()
    skill = (ctx.cache.get("skill_candidates") or {}).get(skill_id)
    if not skill:
        raise RouteStepError(
            f"Skill 不在当前候选清单：{skill_id}",
            retryable=False,
        )

    question = str(inputs.get("question") or ctx.question).strip()
    captured: dict[str, Any] = {}

    async for event in run_skill_workflow(
        question=question,
        llm_call_fn=ctx.llm_call_fn,
        session_id=ctx.session_id,
        database_id=ctx.database_id,
        database_name=ctx.database_name,
        skill=skill,
        attachment_text=ctx.attachment_text,
        actor_id=ctx.actor_id,
        timeout_seconds=ctx.timeout_seconds,
        ontology_id=ctx.ontology_id,
    ):
        event_type = event.get("type")
        if event_type == "step":
            yield event
        elif event_type == "result":
            captured = event
        elif event_type == "error":
            raise RouteStepError(
                str(event.get("message") or "Skill 执行失败"),
                retryable=True,
            )

    if not captured:
        yield _OutcomeWrapper(
            StepOutcome(
                step_id=step.id,
                tool=step.tool,
                status="empty",
                summary="Skill 未返回结果",
            )
        )
        return

    result = dict(captured.get("result") or {})
    final_answer = str(
        captured.get("final_answer") or result.get("final_answer") or ""
    )
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=final_answer or "Skill 执行完成",
            result=result,
        )
    )


async def _adapter_ontology_trace(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """本体数据溯源适配器。"""
    from ontology_semantic import SemanticRequest, trace

    request = _semantic_request(inputs, ctx)
    payload = await trace(request)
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
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=answer,
            result=result,
        )
    )


async def _adapter_ontology_attribution(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """本体归因分析适配器。"""
    from ontology_semantic import SemanticRequest, attribution

    request = _semantic_request(inputs, ctx)
    payload = await attribution(request)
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
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=answer,
            result=result,
        )
    )


async def _adapter_mcp(
    step: RouteStep,
    inputs: dict[str, Any],
    ctx: RouteContext,
    outcomes: dict[str, StepOutcome],
) -> AsyncGenerator[Any, None]:
    """外部 MCP 工具适配器。"""
    from mcp_client import call_mcp_tool, list_mcp_tools, match_mcp_tool

    tools = ctx.cache.get("mcp_tools")
    if not isinstance(tools, list) or not tools:
        tools = await asyncio.to_thread(list_mcp_tools)
    if not tools:
        raise RouteStepError("没有可用的 MCP 工具", retryable=False)

    tool_id = str(inputs.get("toolId") or inputs.get("tool_id") or "").strip()
    tool = next(
        (item for item in tools if str(item.get("name") or "") == tool_id),
        None,
    )
    if tool is None:
        query = str(inputs.get("query") or ctx.question).strip()
        tool = await match_mcp_tool(query, tools, ctx.llm_call_fn)
    if not tool:
        raise RouteStepError("未匹配到合适的 MCP 工具", retryable=False)

    arguments = inputs.get("arguments")
    if not isinstance(arguments, dict):
        arguments = {}
    # 先按 inputSchema 补全必填项并归一化枚举，再过滤/校验，避免工具收不到合法参数
    arguments = _complete_mcp_arguments(ctx.question, tool, arguments)
    arguments = _filter_mcp_arguments(tool, arguments)
    _validate_mcp_arguments(tool, arguments)
    logger.info(
        "MCP 调用准备: tool=%s args=%s",
        tool.get("name", ""),
        json.dumps(arguments, ensure_ascii=False)[:300],
    )

    payload = await asyncio.to_thread(call_mcp_tool, tool, arguments)
    if not payload.get("success"):
        raise RouteStepError(
            str(payload.get("error") or "MCP 调用失败"),
            retryable=False,
        )

    text = str(payload.get("text") or "").strip()
    answer = text or "MCP 工具调用完成"
    result = {
        "type": "general",
        "final_answer": answer,
        "analysis": answer,
        "intent": "外部工具",
        "query_type": "mcp_call",
        "need_conclusion": True,
        "mcpResult": payload.get("structured"),
        "mcpText": text,
        "mcpTool": tool.get("name", ""),
        "mcpDescription": tool.get("description", ""),
    }
    yield _OutcomeWrapper(
        StepOutcome(
            step_id=step.id,
            tool=step.tool,
            status="completed",
            summary=answer,
            result=result,
        )
    )


_ADAPTERS = {
    "knowledge_qa": _adapter_knowledge,
    "direct_answer": _adapter_direct_answer,
    "metric_query": _adapter_metric,
    "data_query": _adapter_data_query,
    "combat_effectiveness": _adapter_combat_effectiveness,
    "air_superiority": _adapter_air_superiority,
    "result_transform": _adapter_result_transform,
    "skill_run": _adapter_skill,
    "ontology_trace": _adapter_ontology_trace,
    "ontology_attribution": _adapter_ontology_attribution,
    "mcp_call": _adapter_mcp,
}


# ── 辅助函数 ──────────────────────────────────────────────────────

async def _collect_observations(
    completed: list[StepOutcome],
    llm_call_fn,
) -> list[dict[str, Any]]:
    """汇总 observation；无法归一化时最多做两次模型补抽取。"""
    observations: list[dict[str, Any]] = []
    extraction_count = 0
    multi_step = len(completed) > 1

    for outcome in completed:
        items = extract_observations(outcome)
        if (
            not items
            and multi_step
            and extraction_count < _MAX_LLM_EXTRACTIONS
        ):
            items = await extract_observations_with_llm(outcome, llm_call_fn)
            extraction_count += 1
        observations.extend(items)

    return observations


def _dependency_error(
    step: RouteStep,
    outcomes: dict[str, StepOutcome],
) -> str:
    """检查依赖是否可用，返回错误描述。"""
    for dependency in step.depends_on:
        outcome = outcomes.get(dependency)
        if outcome is None:
            return f"依赖步骤 {dependency} 尚未执行"
        if outcome.status != "completed":
            return f"依赖步骤 {dependency} 未成功完成"
    return ""


def _apply_bind(
    inputs: dict[str, Any],
    bind: dict[str, str],
    outcomes: dict[str, StepOutcome],
) -> dict[str, Any]:
    """把上游结果摘要绑定到当前步骤参数。"""
    merged = dict(inputs or {})
    for key, path in (bind or {}).items():
        if not isinstance(path, str) or "." not in path:
            raise ValueError(f"bind 路径非法：{key}={path}")
        source_id, _, field = path.partition(".")
        outcome = outcomes.get(source_id)
        if outcome is None:
            raise ValueError(f"bind 引用了未执行的步骤：{source_id}")
        if field == "summary":
            value: Any = outcome.summary
        elif field.startswith("result."):
            value = _deep_get(outcome.result, field[len("result."):])
        else:
            raise ValueError(f"bind 字段不支持：{field}")
        if value is None or value == "":
            raise ValueError(f"bind 未取到值：{path}")
        if isinstance(value, str):
            value = value[:4000]
        merged[str(key)] = value
    return merged


def _deep_get(payload: Any, path: str) -> Any:
    """按点号路径读取字典字段。"""
    current = payload
    for part in path.split("."):
        if not part:
            continue
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _semantic_request(inputs: dict[str, Any], ctx: RouteContext):
    """构造本体语义请求。"""
    from ontology_semantic import SemanticRequest

    return SemanticRequest(
        ontologyId=ctx.ontology_id,
        question=str(inputs.get("question") or ctx.question),
        metricKey=str(inputs.get("metricKey") or ""),
        side=str(inputs.get("side") or "red"),
        profile=str(inputs.get("profile") or "v1.2"),
        dimensions=inputs.get("dimensions") or ctx.dimensions or {},
    )


def _mcp_schema(tool: dict[str, Any]) -> dict[str, Any]:
    """解析 MCP inputSchema。"""
    schema = tool.get("inputSchema")
    if isinstance(schema, str):
        try:
            schema = json.loads(schema)
        except json.JSONDecodeError:
            return {}
    return schema if isinstance(schema, dict) else {}


def _filter_mcp_arguments(
    tool: dict[str, Any],
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """只保留 inputSchema 声明的参数，避免模型自造字段导致 400。"""
    properties = _mcp_schema(tool).get("properties")
    if not isinstance(properties, dict) or not properties:
        return arguments
    return {
        str(key): value for key, value in arguments.items()
        if str(key) in properties
    }


def _argument_present(value: Any) -> bool:
    """递归判断参数值是否真实可用，过滤 {{...}} 占位符。"""
    if value is None:
        return False
    if isinstance(value, str):
        text = value.strip()
        return bool(text) and "{{" not in text and "}}" not in text
    if isinstance(value, list):
        return bool(value) and all(_argument_present(item) for item in value)
    if isinstance(value, dict):
        return bool(value) and all(_argument_present(item) for item in value.values())
    return True


def _enum_of(prop: Any) -> list[str]:
    """取参数的枚举取值（兼容数组项的 enum）。"""
    if not isinstance(prop, dict):
        return []
    enum = prop.get("enum")
    if isinstance(enum, list):
        return [str(item) for item in enum]
    items = prop.get("items")
    if isinstance(items, dict) and isinstance(items.get("enum"), list):
        return [str(item) for item in items["enum"]]
    return []


def _first_date(question: str) -> str:
    """从问题里抽取日期（支持 2026-07-16 / 2026/7/16 / 2026年7月16日）。"""
    match = re.search(r"(20\d{2})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})", question)
    if not match:
        return ""
    return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"


def _enum_from_description(prop: Any) -> list[str]:
    """部分工具的枚举只写在描述里（"枚举：南部方向 / 中部方向 / 北部方向"），从描述解析。"""
    if not isinstance(prop, dict):
        return []
    text = str(prop.get("description") or "")
    match = re.search(r"枚举[：:]\s*([^。；;\n]+)", text)
    if not match:
        return []
    parts = re.split(r"[/、,，|]", match.group(1))
    return [item.strip() for item in parts if item.strip()]


_EQUIPMENT_WORDS = ("歼击机", "战斗机", "轰炸机", "无人机", "预警机", "运输机", "直升机", "侦察机", "加油机")

# 部分工具的参数没有在 schema/描述里声明枚举，按字段名给领域默认值
_MCP_PARAM_DEFAULTS: dict[str, Any] = {
    "areaNames": ["南部方向"],
    "equipmentTypes": ["歼击机"],
    "equipmentNames": ["歼击机01"],
    "sides": ["红方"],
}


def _pick_equipment_types(question: str) -> list[str]:
    return [word for word in _EQUIPMENT_WORDS if word in question][:3]


def _complete_mcp_arguments(
    question: str,
    tool: dict[str, Any],
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """按 inputSchema 补全并归一化 MCP 参数。

    路由规划出的参数常见两类问题：必填项没给、给的值不在枚举内（如"南部" vs "南部方向"），
    后者会让工具返回业务 400。这里统一补默认值并把枚举值纠正到合法取值。
    """
    schema = _mcp_schema(tool)
    required = schema.get("required") or []
    properties = schema.get("properties") or {}
    if not isinstance(required, list) or not isinstance(properties, dict):
        return arguments

    completed = dict(arguments or {})

    for raw_name in required:
        name = str(raw_name)
        prop = properties.get(name) or {}
        enum = _enum_of(prop)
        current = completed.get(name)

        if _argument_present(current):
            # 已有值：把非法枚举纠正到合法取值
            if enum:
                if isinstance(current, list):
                    fixed = [str(item) for item in current if str(item) in enum]
                    completed[name] = fixed or [enum[0]]
                elif str(current) not in enum:
                    completed[name] = enum[0]
            continue

        if enum:
            # 只填问题里真实出现的枚举值；没有命中就交给用户澄清，不猜第一个
            picked = next((value for value in enum if value in question), "")
            if picked:
                completed[name] = [picked] if isinstance(prop.get("items"), dict) else picked
            continue

        if name == "timeRanges":
            # 问题里没有日期就不自动补默认档期，避免静默使用错误时间窗
            date = _first_date(question)
            if date:
                completed[name] = [{"startTime": f"{date} 08:00:00", "stopTime": f"{date} 20:00:00"}]
            continue

        if name == "equipmentTypes":
            types = _pick_equipment_types(question)
            if types:
                completed[name] = types
            continue

        if name == "equipmentNames":
            types = _pick_equipment_types(question)
            if types:
                completed[name] = [f"{types[0]}01"]
            continue

        # 数组型字符串参数：只使用问题里出现的描述枚举或默认值，不凭空补
        if str(prop.get("type") or "") == "array":
            desc_enum = _enum_from_description(prop)
            if desc_enum:
                picked = next((value for value in desc_enum if value in question), "")
                if picked:
                    completed[name] = [picked]
                continue
            defaults = _MCP_PARAM_DEFAULTS.get(name)
            if defaults:
                matched = [value for value in defaults if value in question]
                if matched:
                    completed[name] = matched
                continue

        if str(prop.get("type") or "") == "string":
            if name in ("query", "question"):
                completed[name] = question[:60]
            elif name in ("side", "camp") and any(word in question for word in ("红方", "蓝方")):
                completed[name] = "红方" if "红方" in question else "蓝方"

    return completed


def _validate_mcp_arguments(tool: dict[str, Any], arguments: dict[str, Any]) -> None:
    """按 inputSchema 做必填参数校验，并拒绝未解析占位符。"""
    schema = _mcp_schema(tool)
    required = schema.get("required")
    if not isinstance(required, list):
        return
    missing = [
        str(name)
        for name in required
        if not _argument_present(arguments.get(str(name)))
    ]
    if missing:
        raise RouteStepError(
            "MCP 工具缺少必填参数或参数含未解析占位符：" + "、".join(missing),
            retryable=False,
        )


def _data_query_failure_reason(result: dict[str, Any]) -> str:
    """判断数据查询结果是否是“SQL 未生成”的技术失败。

    只有明确是 data_query 路径、没有生成 SQL、且没有任何结果行时才判定失败；
    SQL 已生成但返回 0 行属于正常的空结果，不应拦截。
    """
    if str(result.get("query_type") or "") != "data_query":
        return ""
    generated_sql = str(result.get("generatedSql") or "").strip()
    try:
        total_rows = int(result.get("totalRows") or 0)
    except (TypeError, ValueError):
        total_rows = 0
    if generated_sql or total_rows > 0:
        return ""
    detail = str(result.get("executionError") or "SQL 未生成").strip()
    return detail or "SQL 未生成"


def _step_timeout(tool: str) -> float:
    """读取单步超时，默认 120 秒。"""
    spec = get_tool(tool)
    if spec and spec.timeout_seconds:
        return float(max(5, min(int(spec.timeout_seconds), 900)))
    return 120.0


def _budget_seconds(ctx: RouteContext) -> float:
    """计算本次路由预算：请求显式超时优先，且不超过路由上限。"""
    upper = float(overall_timeout())
    if not ctx.timeout_seconds:
        return upper
    try:
        requested = float(ctx.timeout_seconds)
    except (TypeError, ValueError):
        return upper
    return max(30.0, min(requested, upper))


def _retryable_tool(tool: str) -> bool:
    """判断能力是否允许自动重试。"""
    return tool in _READ_ONLY_TOOLS


_EXTRA_TOOL_LABELS = {
    "result_transform": "结果变换",
    "combat_effectiveness": "作战效能分析",
    "air_superiority": "制空权分析",
    "direct_answer": "说明性回答",
}


def _tool_label(tool: str) -> str:
    """读取能力中文名。"""
    spec = get_tool(tool)
    if spec:
        return spec.display_name
    return _EXTRA_TOOL_LABELS.get(tool, tool)


def _clarification_result(ctx: RouteContext, exc: RouteClarificationRequired) -> dict[str, Any]:
    """构造 MCP 参数补充结果。"""
    tool = exc.tool or {}
    tool_name = str(tool.get("name") or "")
    labels = "、".join(
        str(item.get("label") or item.get("name")) for item in exc.fields
    )
    answer = f"调用「{tool_name}」还需要补充参数：{labels}。请填写后继续。"
    return {
        "type": "clarification",
        "final_answer": answer,
        "analysis": answer,
        "intent": "补充 MCP 工具参数",
        "query_type": "route_clarification",
        "need_conclusion": True,
        "clarification": {
            "kind": "mcp_arguments",
            "toolId": tool_name,
            "toolDescription": str(tool.get("description") or "")[:200],
            "fields": exc.fields,
            "originalQuestion": ctx.question,
            "plan": exc.plan.to_public_dict(),
        },
        "routePlan": {
            "intent": "补充 MCP 工具参数",
            "confidence": exc.plan.confidence,
            "reason": f"问题匹配 MCP 工具 {tool_name}，但缺少必填参数",
            "needsTools": False,
            "primaryTool": "",
            "steps": [],
            "conflicts": [],
            "directAnswerWithNumbers": False,
            "executedSkillId": "",
        },
    }


def _attach_schema_context(result: dict[str, Any], ctx: RouteContext) -> None:
    """把本次路由使用的语义摘要信息写入 routePlan，便于审计。"""
    brief = ctx.cache.get("schema_brief")
    if not brief or not hasattr(brief, "to_public_dict"):
        return
    route_plan = result.get("routePlan")
    if not isinstance(route_plan, dict):
        return
    try:
        route_plan["schemaContext"] = brief.to_public_dict()
    except Exception as exc:
        logger.warning("写入 schemaContext 失败：%s", exc)


def _completed_labels(outcomes: dict[str, StepOutcome]) -> list[str]:
    """生成已完成步骤摘要。"""
    labels: list[str] = []
    for outcome in outcomes.values():
        if outcome.status == "completed":
            labels.append(f"{outcome.step_id} {_tool_label(outcome.tool)}")
    return labels


def _error_text(exc: Exception) -> str:
    """收敛异常文本，避免错误事件过长。"""
    return str(exc).strip()[:300] or exc.__class__.__name__


def _safe_int(value: Any, *, default: int, low: int, high: int) -> int:
    """把任意输入收敛为区间内整数。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, parsed))


def _query_with_context(inputs: dict[str, Any], default_query: str) -> str:
    """把上游摘要拼入知识问答问题，保证链式结果真的被使用。"""
    query = str(inputs.get("query") or default_query).strip()
    context = str(inputs.get("context") or "").strip()
    if not context:
        return query
    return (
        f"{query}\n\n已有分析结果（仅供参考，不得改写其中的数值）：\n"
        f"{context[:4000]}"
    )
