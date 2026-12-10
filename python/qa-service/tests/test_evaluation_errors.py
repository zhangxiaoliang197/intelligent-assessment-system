"""统一错误分类的单元测试。

文件定位：qa-service 测试文件，覆盖 agents/errors.py 的 LLM 错误码映射与
前端错误事件契约。
作用：
    确保鉴权、限流、服务端错误、超时、连接失败能区分为不同错误码，
    并且错误事件包含前端渲染所需字段。
"""
from __future__ import annotations

import os
import socket
import sys
import unittest
import urllib.error

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents.errors import (  # noqa: E402
    ACTION_FIX_CONFIG,
    ACTION_RETRY,
    PLANNING_INVALID,
    PLANNING_TRANSPORT,
    classify_llm_exception,
    llm_error,
    planning_error,
)


class LlmErrorClassifyTest(unittest.TestCase):
    """LLM 异常到错误码的映射测试。"""

    def _http_error(self, code: int) -> urllib.error.HTTPError:
        return urllib.error.HTTPError(
            "https://example.invalid/v1/chat/completions",
            code,
            "error",
            {},
            None,
        )

    def test_auth_error(self):
        error = classify_llm_exception(self._http_error(401))
        self.assertEqual("LLM_AUTH_FAILED", error.code)
        self.assertEqual(ACTION_FIX_CONFIG, error.action)
        self.assertFalse(error.recoverable)

    def test_rate_limit(self):
        error = classify_llm_exception(self._http_error(429))
        self.assertEqual("LLM_RATE_LIMITED", error.code)
        self.assertEqual(ACTION_RETRY, error.action)

    def test_server_error(self):
        error = classify_llm_exception(self._http_error(502))
        self.assertEqual("LLM_SERVER_ERROR", error.code)
        self.assertTrue(error.recoverable)

    def test_timeout(self):
        error = classify_llm_exception(socket.timeout("timed out"))
        self.assertEqual("LLM_TIMEOUT", error.code)
        self.assertEqual(PLANNING_TRANSPORT, error.category)

    def test_unreachable(self):
        error = classify_llm_exception(
            urllib.error.URLError(ConnectionRefusedError("refused"))
        )
        self.assertEqual("LLM_UNREACHABLE", error.code)

    def test_not_configured(self):
        error = classify_llm_exception(RuntimeError("大模型 API Key 未配置"))
        self.assertEqual("LLM_NOT_CONFIGURED", error.code)

    def test_empty_response(self):
        error = classify_llm_exception(RuntimeError("大模型返回空内容"))
        self.assertEqual("LLM_EMPTY_RESPONSE", error.code)


class ErrorEventTest(unittest.TestCase):
    """错误事件契约测试。"""

    def test_llm_error_event_fields(self):
        error = llm_error(
            "LLM_TIMEOUT",
            detail="attempt=2",
            attempts=2,
            elapsed_ms=1200,
        )
        event = error.to_event("session-1")
        self.assertEqual("error", event["type"])
        self.assertEqual("LLM_TIMEOUT", event["code"])
        self.assertEqual("planning_transport", event["category"])
        self.assertTrue(event["recoverable"])
        self.assertEqual("retry", event["action"])
        self.assertEqual(2, event["attempts"])
        self.assertEqual("session-1", event["session_id"])
        self.assertTrue(event["traceId"])

    def test_planning_error_and_clarification(self):
        error = planning_error(
            "PLANNING_SCHEMA_INVALID",
            "计划校验失败",
            detail="s1 工具不在候选清单",
        )
        event = error.to_event("session-2")
        self.assertEqual(PLANNING_INVALID, event["category"])
        self.assertIn("PLANNING_SCHEMA_INVALID", event["code"])


if __name__ == "__main__":
    unittest.main()
