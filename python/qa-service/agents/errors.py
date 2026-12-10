"""评估分析统一错误分类与流式错误事件。

文件定位：qa-service agents 层的公共错误协议模块，被评估入口、意图路由、执行器共用。
作用：
    1. 定义可恢复性、错误类别、前端动作和统一错误事件结构；
    2. 把大模型调用异常翻译成具体错误码，避免统一包装成“LLM 调用失败”；
    3. 供路由层、执行器层和入口层共享，保证同一类失败输出一致。
说明：
    本模块不负责渲染，也不直接写日志；调用方拿到 EvaluationError 后按需记录和下发。
"""
from __future__ import annotations

import socket
import ssl
import urllib.error
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

# ── 错误类别 ──────────────────────────────────────────────────────
INPUT_REQUIRED = "input_required"
PLANNING_TRANSPORT = "planning_transport"
PLANNING_INVALID = "planning_invalid"
CAPABILITY_UNAVAILABLE = "capability_unavailable"
EXECUTION_RETRYABLE = "execution_retryable"
DATA_EMPTY = "data_empty"
QUALITY_GATE = "quality_gate"
INTERNAL = "internal"

# 前端动作：重试 / 补充信息 / 去配置 / 展示部分结果 / 无操作
ACTION_RETRY = "retry"
ACTION_CLARIFY = "clarify"
ACTION_FIX_CONFIG = "fix_config"
ACTION_PARTIAL = "partial"
ACTION_NONE = "none"

# LLM 错误码对应的默认文案与动作
_LLM_ERROR_TEXT: dict[str, tuple[str, str, bool]] = {
    "LLM_NOT_CONFIGURED": (
        "未配置可用的大模型。请在「基础管理 → 大模型配置」中新增并激活模型。",
        ACTION_FIX_CONFIG,
        False,
    ),
    "LLM_AUTH_FAILED": (
        "大模型鉴权失败。请检查 API Key 是否正确、是否具备该模型权限。",
        ACTION_FIX_CONFIG,
        False,
    ),
    "LLM_RATE_LIMITED": (
        "大模型调用频率受限。请稍后重试，或检查账号配额。",
        ACTION_RETRY,
        True,
    ),
    "LLM_SERVER_ERROR": (
        "大模型服务异常。请稍后重试；若持续失败请联系管理员。",
        ACTION_RETRY,
        True,
    ),
    "LLM_UNREACHABLE": (
        "无法连接大模型服务。请检查内网网络、代理设置或模型服务地址。",
        ACTION_RETRY,
        True,
    ),
    "LLM_TIMEOUT": (
        "大模型响应超时。请稍后重试，或切换响应更快的模型。",
        ACTION_RETRY,
        True,
    ),
    "LLM_TLS_INVALID": (
        "大模型 HTTPS 证书校验失败。请检查 CA 证书配置，或确认内网明文 HTTP 开关是否正确。",
        ACTION_FIX_CONFIG,
        False,
    ),
    "LLM_EMPTY_RESPONSE": (
        "大模型返回空内容。可能是 maxTokens 不足或推理中断，请增大 maxTokens 或更换模型。",
        ACTION_RETRY,
        True,
    ),
    "LLM_INVALID_OUTPUT": (
        "大模型返回的计划格式不正确，已尝试自动修复。请重试或更换模型。",
        ACTION_RETRY,
        True,
    ),
    "PLANNING_SCHEMA_INVALID": (
        "执行计划未通过校验。请根据提示补充信息或重试。",
        ACTION_RETRY,
        True,
    ),
    "ROUTE_EXECUTION_FAILED": (
        "评估执行失败。请查看已完成步骤和失败原因后重试。",
        ACTION_RETRY,
        True,
    ),
    "TRANSFORM_INVALID": (
        "无法根据上一轮结果完成该操作。请换一种说法，或补充要使用的列名。",
        ACTION_CLARIFY,
        True,
    ),
    "ATTACHMENT_UNREADABLE": (
        "附件读取失败。请确认文件格式和大小后重新上传。",
        ACTION_CLARIFY,
        False,
    ),
    "BUDGET_EXHAUSTED": (
        "本次分析已超过时间预算。请缩小问题范围后重试。",
        ACTION_RETRY,
        True,
    ),
}


@dataclass
class EvaluationError(Exception):
    """可下发给前端的结构化评估错误。

    Attributes:
        code: 机器可读错误码，例如 LLM_TIMEOUT。
        message: 面向用户的中文提示。
        category: 错误类别，前端据此选择展示方式。
        recoverable: 是否值得重试。
        action: 建议动作，retry / clarify / fix_config / partial / none。
        hint: 可执行的下一步建议。
        detail: 技术细节，只进日志或“展开详情”。
        http_status: 上游 HTTP 状态码（如有）。
        attempts: 已尝试次数。
        elapsed_ms: 已耗时毫秒。
        completed_steps: 失败前已完成的步骤摘要。
        partial_result: 可展示的部分结果。
        clarification: 结构化澄清信息。
        degraded: 是否发生了显式降级。
        trace_id: 本次请求的诊断追踪号。
        session_id: 会话 ID。
    """

    code: str
    message: str
    category: str = INTERNAL
    recoverable: bool = False
    action: str = ACTION_NONE
    hint: str = ""
    detail: str = ""
    http_status: Optional[int] = None
    attempts: int = 0
    elapsed_ms: int = 0
    completed_steps: list[str] = field(default_factory=list)
    partial_result: Optional[dict[str, Any]] = None
    clarification: Optional[dict[str, Any]] = None
    degraded: bool = False
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    session_id: str = ""

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    def to_event(self, session_id: str = "") -> dict[str, Any]:
        """转换为前端可直接消费的错误事件。"""
        event: dict[str, Any] = {
            "type": "error",
            "code": self.code,
            "category": self.category,
            "recoverable": self.recoverable,
            "action": self.action,
            "message": self.message,
            "hint": self.hint,
            "detail": self.detail,
            "attempts": self.attempts,
            "elapsedMs": self.elapsed_ms,
            "completedSteps": list(self.completed_steps),
            "traceId": self.trace_id,
            "session_id": session_id or self.session_id,
        }
        if self.http_status is not None:
            event["httpStatus"] = self.http_status
        if self.partial_result is not None:
            event["partialResult"] = self.partial_result
            event["partial"] = True
        if self.clarification is not None:
            event["clarification"] = self.clarification
        if self.degraded:
            event["degraded"] = True
        return event


def llm_error(
    code: str,
    *,
    message: str = "",
    detail: str = "",
    http_status: Optional[int] = None,
    attempts: int = 0,
    elapsed_ms: int = 0,
) -> EvaluationError:
    """构造大模型相关错误。

    Args:
        code: LLM 错误码。
        message: 覆盖默认用户提示；为空时使用标准文案。
        detail: 技术细节。
        http_status: 上游 HTTP 状态码。
        attempts: 已尝试次数。
        elapsed_ms: 已耗时毫秒。

    Returns:
        可直接下发或抛出的 EvaluationError。
    """
    default_message, action, recoverable = _LLM_ERROR_TEXT.get(
        code,
        ("大模型调用失败。请稍后重试或联系管理员。", ACTION_RETRY, True),
    )
    return EvaluationError(
        code=code,
        message=message or default_message,
        category=PLANNING_TRANSPORT,
        recoverable=recoverable,
        action=action,
        hint=default_message if message else "",
        detail=detail,
        http_status=http_status,
        attempts=attempts,
        elapsed_ms=elapsed_ms,
    )


def planning_error(
    code: str,
    message: str,
    *,
    detail: str = "",
    attempts: int = 0,
    elapsed_ms: int = 0,
) -> EvaluationError:
    """构造规划结构错误（模型可用，但计划不合法）。"""
    default_message, action, recoverable = _LLM_ERROR_TEXT.get(
        code,
        ("执行计划未通过校验，请重试或补充信息。", ACTION_RETRY, True),
    )
    return EvaluationError(
        code=code,
        message=message or default_message,
        category=PLANNING_INVALID,
        recoverable=recoverable,
        action=action,
        hint=default_message if message else "",
        detail=detail,
        attempts=attempts,
        elapsed_ms=elapsed_ms,
    )


def clarify_error(
    code: str,
    message: str,
    *,
    clarification: dict[str, Any],
    hint: str = "",
    detail: str = "",
) -> EvaluationError:
    """构造需要用户补充信息的错误。"""
    return EvaluationError(
        code=code,
        message=message,
        category=INPUT_REQUIRED,
        recoverable=False,
        action=ACTION_CLARIFY,
        hint=hint,
        detail=detail,
        clarification=clarification,
    )


def classify_llm_exception(
    exc: Exception,
    *,
    attempts: int = 0,
    elapsed_ms: int = 0,
) -> EvaluationError:
    """把 LLM 调用异常翻译成具体错误码。

    只做分类，不重试；重试策略由调用方控制。

    Args:
        exc: 原始异常。
        attempts: 已尝试次数。
        elapsed_ms: 已耗时毫秒。

    Returns:
        EvaluationError。
    """
    if isinstance(exc, EvaluationError):
        return exc

    text = str(exc) or exc.__class__.__name__
    detail = text[:500]

    if isinstance(exc, urllib.error.HTTPError):
        status = int(getattr(exc, "code", 0) or 0)
        if status in (401, 403):
            return llm_error(
                "LLM_AUTH_FAILED",
                message=f"大模型鉴权失败（HTTP {status}）。请检查 API Key 是否正确、是否具备该模型权限。",
                detail=detail,
                http_status=status,
                attempts=attempts,
                elapsed_ms=elapsed_ms,
            )
        if status == 429:
            return llm_error(
                "LLM_RATE_LIMITED",
                message="大模型调用频率受限（HTTP 429）。请稍后重试或检查账号配额。",
                detail=detail,
                http_status=status,
                attempts=attempts,
                elapsed_ms=elapsed_ms,
            )
        if status >= 500:
            return llm_error(
                "LLM_SERVER_ERROR",
                message=f"大模型服务异常（HTTP {status}）。请稍后重试；持续失败请联系管理员。",
                detail=detail,
                http_status=status,
                attempts=attempts,
                elapsed_ms=elapsed_ms,
            )
        return llm_error(
            "LLM_CALL_FAILED",
            message=f"大模型调用失败（HTTP {status}）。请检查模型配置后重试。",
            detail=detail,
            http_status=status,
            attempts=attempts,
            elapsed_ms=elapsed_ms,
        )

    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", exc)
        reason_text = str(reason)
        if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in reason_text.lower():
            return llm_error(
                "LLM_TIMEOUT",
                message="大模型响应超时。请稍后重试，或切换响应更快的模型。",
                detail=detail,
                attempts=attempts,
                elapsed_ms=elapsed_ms,
            )
        return llm_error(
            "LLM_UNREACHABLE",
            message="无法连接大模型服务。请检查内网网络、代理设置或模型服务地址。",
            detail=detail,
            attempts=attempts,
            elapsed_ms=elapsed_ms,
        )

    if isinstance(exc, ssl.SSLError):
        return llm_error("LLM_TLS_INVALID", detail=detail, attempts=attempts, elapsed_ms=elapsed_ms)

    if isinstance(exc, (socket.timeout, TimeoutError)) or "timed out" in text.lower():
        return llm_error(
            "LLM_TIMEOUT",
            message="大模型响应超时。请稍后重试，或切换响应更快的模型。",
            detail=detail,
            attempts=attempts,
            elapsed_ms=elapsed_ms,
        )

    lowered = text.lower()
    if "api key" in lowered or "未配置" in text:
        return llm_error("LLM_NOT_CONFIGURED", detail=detail, attempts=attempts, elapsed_ms=elapsed_ms)
    if "空内容" in text or "empty" in lowered:
        return llm_error("LLM_EMPTY_RESPONSE", detail=detail, attempts=attempts, elapsed_ms=elapsed_ms)
    if "证书" in text or "certificate" in lowered:
        return llm_error("LLM_TLS_INVALID", detail=detail, attempts=attempts, elapsed_ms=elapsed_ms)

    return llm_error(
        "LLM_CALL_FAILED",
        message="大模型调用失败。请稍后重试或联系管理员。",
        detail=detail,
        attempts=attempts,
        elapsed_ms=elapsed_ms,
    )
