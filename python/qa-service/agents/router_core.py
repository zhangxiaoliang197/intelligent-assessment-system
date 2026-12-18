"""通用意图路由内核（评估分析与专题定制共用）。

文件定位：qa-service agents 层的公共路由基础设施。
作用：
    1. 定义路由候选能力、路由上下文、路由步骤、路由计划等通用数据结构；
    2. 提供大模型 JSON 规划调用的通用重试、代码块清理与 JSON 解析工具；
    3. 供评估分析 agents/intent_router.py 与专题定制 topic_intent_router.py 共同复用，
       避免两套路由实现重复维护。

说明：
    本模块只承载通用结构与调用工具，不包含评估分析或专题定制各自的候选能力目录、
    提示词规则和计划校验逻辑，这些由各自的领域模块注入。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from agents.errors import (
    ACTION_RETRY,
    EvaluationError,
    PLANNING_INVALID,
    PLANNING_TRANSPORT,
    classify_llm_exception,
    planning_error,
)


class RouterPlanningError(EvaluationError):
    """路由规划失败，携带具体错误码由入口直接展示。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "PLANNING_SCHEMA_INVALID",
        category: str = PLANNING_INVALID,
        detail: str = "",
        attempts: int = 0,
        elapsed_ms: int = 0,
    ):
        super().__init__(
            code=code,
            message=message,
            category=category,
            recoverable=True,
            action=ACTION_RETRY,
            hint="请根据提示补充信息后重试。",
            detail=detail,
            attempts=attempts,
            elapsed_ms=elapsed_ms,
        )


@dataclass
class RouteContext:
    """一次路由请求的上下文（进程内使用，不直接序列化给前端）。"""

    question: str
    session_id: str = ""
    database_id: str = ""
    database_name: str = ""
    attachment_text: str = ""
    ontology_id: str = ""
    dimensions: dict[str, str] = field(default_factory=dict)
    metric_keys: list[str] = field(default_factory=list)
    actor: Any = None
    actor_id: str = ""
    timeout_seconds: int | None = None
    llm_call_fn: Callable[..., Any] | None = None
    cache: dict[str, Any] = field(default_factory=dict)
    clarification: dict[str, Any] = field(default_factory=dict)

    # 上一轮结果（供结果变换/专题板块修订使用；None 表示没有可操作结果）
    previous_result: Any = None
    previous_question: str = ""
    has_previous_result: bool = False

    # 多轮对话记忆（由 evaluation_memory / topic_memory 分别注入；空字符串表示无历史）
    history_text: str = ""
    memory_artifacts: str = ""
    memory_summary: str = ""
    budget_info: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Candidate:
    """一个当前上下文可用的能力候选。"""

    name: str
    display_name: str
    description: str
    scenario: str
    input_schema: dict[str, Any]
    hint: dict[str, Any] = field(default_factory=dict)

    def to_prompt_dict(self) -> dict[str, Any]:
        """转为给大模型挑选用的精简结构。"""
        payload: dict[str, Any] = {
            "name": self.name,
            "displayName": self.display_name,
            "description": self.description,
            "scenario": self.scenario,
            "inputSchema": self.input_schema,
        }
        if self.hint:
            payload["hint"] = self.hint
        return payload


@dataclass
class RouteStep:
    """计划中的一个执行步骤。"""

    id: str
    tool: str
    input: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    bind: dict[str, str] = field(default_factory=dict)
    purpose: str = ""


@dataclass
class RoutePlan:
    """一次路由规划的结果。"""

    intent: str = "unknown"
    needs_tools: bool = True
    reason: str = ""
    confidence: float = 0.7
    steps: list[RouteStep] = field(default_factory=list)
    parallel_groups: list[list[str]] = field(default_factory=list)
    assembly: dict[str, Any] = field(default_factory=dict)
    final_answer: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        """转为可写入 step.thinking 与 routePlan 的公开结构。"""
        payload: dict[str, Any] = {
            "intent": self.intent,
            "needsTools": self.needs_tools,
            "confidence": self.confidence,
            "reason": self.reason,
            "steps": [
                {
                    "id": step.id,
                    "tool": step.tool,
                    "input": step.input,
                    "dependsOn": list(step.depends_on),
                    "bind": dict(step.bind),
                    "purpose": step.purpose,
                }
                for step in self.steps
            ],
            "parallelGroups": [list(group) for group in self.parallel_groups],
            "assembly": dict(self.assembly),
        }
        if not self.needs_tools:
            payload["finalAnswer"] = self.final_answer
        return payload


def strip_code_fences(text: str) -> str:
    """去除大模型输出中的 Markdown 代码块标记。"""
    raw = str(text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)
    return raw.strip()


def extract_json_object(text: str) -> dict[str, Any] | None:
    """从大模型返回文本中提取第一个 JSON 对象，失败返回 None。"""
    raw = strip_code_fences(text)
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None


def call_llm_with_retry(
    llm_call_fn: Callable[..., Any],
    system_prompt: str,
    user_message: str,
    *,
    retries: int = 1,
    backoff: float = 0.0,
    timeout: float = 60.0,
) -> str:
    """同步调用规划大模型并在传输错误时重试。

    说明：评估分析与专题定制的生成端点运行在同步线程中，这里提供同步版本；
    若传入的 llm_call_fn 返回协程，则在事件循环中执行或用 asyncio.run 兜底。
    """
    last_error: Exception | None = None
    for attempt in range(max(0, retries) + 1):
        started = time.monotonic()
        try:
            result = llm_call_fn(system_prompt, user_message)
            if inspect.isawaitable(result):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
                if loop and loop.is_running():
                    import concurrent.futures
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        result = pool.submit(asyncio.run, result).result(timeout=timeout)
                else:
                    result = asyncio.run(result)
            return str(result or "").strip()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            err = classify_llm_exception(exc)
            if attempt >= retries or (err and err.category != PLANNING_TRANSPORT):
                break
            if backoff > 0:
                time.sleep(backoff * (attempt + 1))
        finally:
            _ = time.monotonic() - started
    if isinstance(last_error, EvaluationError):
        raise last_error
    if last_error is not None:
        raise planning_error(
            "PLANNING_TRANSPORT_ERROR",
            f"调用规划大模型失败：{str(last_error)[:200]}",
            detail=str(last_error)[:300],
        )
    raise planning_error("PLANNING_SCHEMA_INVALID", "规划调用未返回结果")
