"""受限全局 Agent 循环测试。

文件定位：qa-service 的单元测试，覆盖 P1 阶段新增的 agents/agent_loop.py。

作用：
    校验开关读取、规划解析、能力筛选、预算控制与失败降级触发条件，
    确保全局循环在开关关闭或无法收敛时不会破坏现有评估分析流程。
"""
import asyncio
import os
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents import agent_loop  # noqa: E402


async def _collect(agen):
    """把异步生成器收集为事件列表。"""
    return [event async for event in agen]


def _run(coro):
    """同步执行协程，避免依赖第三方异步测试插件。"""
    return asyncio.run(coro)


class SwitchTest(unittest.TestCase):
    """开关读取测试。"""

    def test_default_disabled(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_LOOP_ENABLED", None)
            self.assertFalse(agent_loop.agent_loop_enabled())

    def test_truthy_values(self):
        for value in ("1", "true", "YES", "on"):
            with patch.dict(os.environ, {"AGENT_LOOP_ENABLED": value}):
                self.assertTrue(agent_loop.agent_loop_enabled(), value)

    def test_falsy_values(self):
        for value in ("0", "false", "off", ""):
            with patch.dict(os.environ, {"AGENT_LOOP_ENABLED": value}):
                self.assertFalse(agent_loop.agent_loop_enabled(), value)


class PlanParseTest(unittest.TestCase):
    """规划解析测试。"""

    def test_parse_action_json(self):
        plan = agent_loop._parse_plan(
            '{"action":"data_query","input":{"question":"统计战损"},"reason":"需要查库"}')
        self.assertEqual("data_query", plan.action)
        self.assertEqual({"question": "统计战损"}, plan.inputs)
        self.assertEqual("需要查库", plan.reason)
        self.assertEqual("", plan.final_answer)

    def test_parse_fenced_json(self):
        plan = agent_loop._parse_plan(
            '```json\n{"action":"knowledge_qa","input":{"query":"什么是制空权"}}\n```')
        self.assertEqual("knowledge_qa", plan.action)
        self.assertEqual({"query": "什么是制空权"}, plan.inputs)

    def test_parse_json_with_surrounding_text(self):
        plan = agent_loop._parse_plan(
            '我先看一下：{"final_answer":"这是直接回答"} 以上。')
        self.assertEqual("这是直接回答", plan.final_answer)

    def test_parse_plain_text_as_final_answer(self):
        plan = agent_loop._parse_plan("这是一段无法结构化的普通回答")
        self.assertEqual("", plan.action)
        self.assertEqual("这是一段无法结构化的普通回答", plan.final_answer)

    def test_parse_empty(self):
        plan = agent_loop._parse_plan("")
        self.assertEqual("", plan.action)
        self.assertEqual("", plan.final_answer)


class CatalogTest(unittest.TestCase):
    """能力筛选测试。"""

    def test_knowledge_only_without_context(self):
        ctx = agent_loop._ToolContext(question="什么是制空权")
        names = [entry["name"] for entry in agent_loop._available_catalog(ctx)]
        self.assertEqual(["knowledge_qa"], names)

    def test_data_query_requires_database(self):
        ctx = agent_loop._ToolContext(question="统计战损", database_id="db-1")
        names = [entry["name"] for entry in agent_loop._available_catalog(ctx)]
        self.assertEqual(["knowledge_qa", "data_query"], names)

    def test_ontology_tools_require_ontology(self):
        ctx = agent_loop._ToolContext(question="为什么", ontology_id="ont-1")
        names = [entry["name"] for entry in agent_loop._available_catalog(ctx)]
        self.assertEqual(
            ["knowledge_qa", "ontology_trace", "ontology_attribution"], names)


class BudgetTest(unittest.TestCase):
    """预算读取测试。"""

    def test_default_budget(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENT_LOOP_MAX_TURNS", None)
            os.environ.pop("AGENT_LOOP_TIMEOUT", None)
            budget = agent_loop._read_budget()
        self.assertEqual(3, budget.max_turns)
        self.assertEqual(180.0, budget.timeout_seconds)

    def test_budget_clamped(self):
        with patch.dict(os.environ, {"AGENT_LOOP_MAX_TURNS": "99",
                                     "AGENT_LOOP_TIMEOUT": "5"}):
            budget = agent_loop._read_budget()
        self.assertEqual(5, budget.max_turns)
        self.assertEqual(30.0, budget.timeout_seconds)


class LoopTest(unittest.TestCase):
    """循环主流程测试。"""

    def test_immediate_final_answer(self):
        async def fake_llm(system_prompt, user_message):
            return '{"final_answer":"直接回答"}'

        events = _run(_collect(agent_loop.run_agent_loop("问题", fake_llm)))
        types = [event["type"] for event in events]
        self.assertEqual(["step", "step", "result"], types)
        self.assertEqual("直接回答", events[-1]["final_answer"])
        self.assertEqual("1.0", events[-1]["schemaVersion"])

    def test_tool_call_converges(self):
        async def fake_llm(system_prompt, user_message):
            return '{"action":"knowledge_qa","input":{"query":"问题"},"reason":"测试"}'

        async def fake_adapter(inputs, ctx):
            return agent_loop._ToolOutcome(
                summary="工具完成",
                final_answer="工具结论",
                result={"type": "general", "final_answer": "工具结论"},
            )

        with patch.dict(agent_loop._ADAPTERS, {"knowledge_qa": fake_adapter}, clear=True):
            events = _run(_collect(agent_loop.run_agent_loop("问题", fake_llm)))

        descriptions = [
            event["step"]["description"]
            for event in events if event["type"] == "step"
        ]
        self.assertIn("调用能力：知识问答", descriptions)
        self.assertEqual("工具结论", events[-1]["final_answer"])
        self.assertEqual(["knowledge_qa"], events[-1]["result"]["agentPlan"]["tools"])

    def test_adapter_failure_then_final(self):
        calls = {"count": 0}

        async def fake_llm(system_prompt, user_message):
            calls["count"] += 1
            if calls["count"] == 1:
                return '{"action":"knowledge_qa","input":{"query":"问题"}}'
            return '{"final_answer":"失败后兜底回答"}'

        async def broken_adapter(inputs, ctx):
            raise RuntimeError("模拟工具异常")

        with patch.dict(agent_loop._ADAPTERS, {"knowledge_qa": broken_adapter}, clear=True):
            events = _run(_collect(agent_loop.run_agent_loop("问题", fake_llm)))

        statuses = [
            event["step"]["status"]
            for event in events if event["type"] == "step"
        ]
        self.assertIn("error", statuses)
        self.assertEqual("失败后兜底回答", events[-1]["final_answer"])

    def test_duplicate_action_is_skipped(self):
        calls = {"count": 0}

        async def fake_llm(system_prompt, user_message):
            calls["count"] += 1
            if calls["count"] <= 2:
                return '{"action":"knowledge_qa","input":{"query":"问题"}}'
            return '{"final_answer":"最终结论"}'

        async def no_final_adapter(inputs, ctx):
            return agent_loop._ToolOutcome(summary="暂无结论")

        with patch.dict(agent_loop._ADAPTERS, {"knowledge_qa": no_final_adapter}, clear=True):
            events = _run(_collect(agent_loop.run_agent_loop("问题", fake_llm)))

        self.assertEqual("最终结论", events[-1]["final_answer"])

    def test_unauthorized_action_then_final(self):
        calls = {"count": 0}

        async def fake_llm(system_prompt, user_message):
            calls["count"] += 1
            if calls["count"] == 1:
                return '{"action":"mcp_call","input":{}}'
            return '{"final_answer":"改用直接回答"}'

        events = _run(_collect(agent_loop.run_agent_loop("问题", fake_llm)))
        self.assertEqual("改用直接回答", events[-1]["final_answer"])

    def test_budget_exhausted_raises(self):
        async def fake_llm(system_prompt, user_message):
            return '{"action":"knowledge_qa","input":{"query":"问题"}}'

        async def no_final_adapter(inputs, ctx):
            return agent_loop._ToolOutcome(summary="暂无结论")

        with patch.dict(agent_loop._ADAPTERS, {"knowledge_qa": no_final_adapter}, clear=True):
            with patch.dict(os.environ, {"AGENT_LOOP_MAX_TURNS": "1"}):
                with self.assertRaises(agent_loop.AgentLoopError):
                    _run(_collect(agent_loop.run_agent_loop("问题", fake_llm)))

    def test_no_available_capability_raises(self):
        """没有任何只读能力时直接失败，交由调用方降级。"""
        async def fake_llm(system_prompt, user_message):
            return '{"final_answer":"不会走到这里"}'

        with patch.object(agent_loop, "_LOOP_TOOL_NAMES", ()):
            with self.assertRaises(agent_loop.AgentLoopError):
                _run(_collect(agent_loop.run_agent_loop("问题", fake_llm)))


class FallbackTest(unittest.TestCase):
    """评估入口降级逻辑测试。"""

    @staticmethod
    def _request():
        """构造最小请求对象，避免依赖完整 Pydantic 模型。"""
        from types import SimpleNamespace

        return SimpleNamespace(
            query="统计红方战损",
            database_id="db-1",
            database_name="案例库",
            ontology_id="",
            dimensions={},
        )

    def test_fallback_to_react_when_loop_fails(self):
        try:
            import evaluation_api
        except Exception as exc:  # 缺少运行依赖时跳过，不影响其他用例
            self.skipTest(f"评估模块不可导入: {exc}")

        async def failing_loop(*args, **kwargs):
            raise agent_loop.AgentLoopError("模拟循环失败")
            yield  # pragma: no cover

        async def fake_react(**kwargs):
            yield {"type": "step",
                   "step": {"step": 1, "description": "标准分析"},
                   "session_id": kwargs["session_id"]}
            yield {"type": "result",
                   "session_id": kwargs["session_id"],
                   "result": {"final_answer": "降级结论"},
                   "final_answer": "降级结论"}

        with patch.object(evaluation_api, "run_agent_loop", failing_loop), \
                patch.object(evaluation_api, "run_react_workflow", fake_react):
            events = _run(_collect(evaluation_api._agent_loop_with_fallback(
                request=self._request(), session_id="s1", attachment_text="")))

        self.assertEqual(["step", "step", "result"], [item["type"] for item in events])
        self.assertEqual("agent-fallback", events[0]["step"]["step"])
        self.assertEqual("降级结论", events[-1]["final_answer"])

    def test_no_fallback_when_loop_succeeds(self):
        try:
            import evaluation_api
        except Exception as exc:
            self.skipTest(f"评估模块不可导入: {exc}")

        react_called = {"value": False}

        async def success_loop(*args, **kwargs):
            yield {"type": "result", "final_answer": "循环结论", "result": {}}

        async def fake_react(**kwargs):
            react_called["value"] = True
            yield {"type": "result", "final_answer": "不应执行"}

        with patch.object(evaluation_api, "run_agent_loop", success_loop), \
                patch.object(evaluation_api, "run_react_workflow", fake_react):
            events = _run(_collect(evaluation_api._agent_loop_with_fallback(
                request=self._request(), session_id="s1", attachment_text="")))

        self.assertFalse(react_called["value"])
        self.assertEqual("循环结论", events[-1]["final_answer"])


if __name__ == "__main__":
    unittest.main()
