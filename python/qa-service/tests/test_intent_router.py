"""意图识别与路由规划的单元测试。

文件定位：qa-service 的测试文件，覆盖 agents/intent_router.py 的纯逻辑部分。

作用：
    校验开关、计划解析、白名单校验、依赖环检测与直答规则，
    确保规划失败能够被入口识别并回退，而不是把非法计划交给执行器。
"""
import os
import sys
import asyncio
import json
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents.intent_router import (  # noqa: E402
    Candidate,
    RouteClarificationRequired,
    RouteContext,
    RoutePlan,
    RouteStep,
    RouterPlanningError,
    _apply_mcp_strong_match,
    _check_mcp_arguments,
    _parse_plan,
    _resume_plan_from_clarification,
    _validate_plan,
    _enrich_data_query_plan,
    _expand_compound_data_plan,
    build_candidates,
    contains_numeric,
    plan_route,
    router_enabled,
)
import agents.intent_router as intent_router  # noqa: E402
from types import SimpleNamespace  # noqa: E402


def _candidates(*names: str) -> list[Candidate]:
    """构造测试用能力候选。"""
    return [
        Candidate(
            name=name,
            display_name=name,
            description=name,
            scenario=name,
            input_schema={"type": "object", "properties": {}},
        )
        for name in names
    ]


class SwitchTest(unittest.TestCase):
    """开关读取测试。"""

    def test_default_enabled(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EVALUATION_ROUTER_ENABLED", None)
            self.assertTrue(router_enabled())

    def test_explicit_disabled(self):
        for value in ("0", "false", "off", ""):
            with patch.dict(os.environ, {"EVALUATION_ROUTER_ENABLED": value}):
                self.assertFalse(router_enabled(), value)


class PlanParseTest(unittest.TestCase):
    """计划解析测试。"""

    def test_plain_text_is_direct_answer(self):
        plan = _parse_plan("这是一个不需要工具的直接回答")
        self.assertFalse(plan.needs_tools)
        self.assertEqual("这是一个不需要工具的直接回答", plan.final_answer)

    def test_direct_answer_json(self):
        plan = _parse_plan(
            '{"intent":"chitchat","needs_tools":false,"final_answer":"你好，我可以帮你评估数据。"}'
        )
        self.assertFalse(plan.needs_tools)
        self.assertEqual("你好，我可以帮你评估数据。", plan.final_answer)

    def test_tool_plan_json(self):
        plan = _parse_plan(
            '{"intent":"data_stats","needs_tools":true,"confidence":0.8,'
            '"steps":[{"id":"s1","tool":"data_query","input":{"question":"统计战损"},'
            '"depends_on":[],"bind":{},"purpose":"查库"}]}'
        )
        self.assertTrue(plan.needs_tools)
        self.assertEqual(1, len(plan.steps))
        self.assertEqual("data_query", plan.steps[0].tool)
        self.assertEqual("统计战损", plan.steps[0].input["question"])
        self.assertAlmostEqual(0.8, plan.confidence)

    def test_fenced_json(self):
        plan = _parse_plan(
            '```json\n{"needs_tools":true,"steps":[{"id":"s1","tool":"knowledge_qa"}]}\n```'
        )
        self.assertTrue(plan.needs_tools)
        self.assertEqual("knowledge_qa", plan.steps[0].tool)

    def test_empty_plan_raises(self):
        with self.assertRaises(RouterPlanningError):
            _parse_plan("   ")


class PlanValidateTest(unittest.TestCase):
    """计划校验测试。"""

    def setUp(self):
        self.ctx = RouteContext(question="统计战损")
        self.candidates = _candidates("knowledge_qa", "data_query")

    def test_direct_answer_requires_content(self):
        errors = _validate_plan(
            RoutePlan(needs_tools=False, final_answer=""), self.candidates, self.ctx
        )
        self.assertTrue(any("final_answer" in error for error in errors))

    def test_unknown_tool_rejected(self):
        plan = RoutePlan(
            needs_tools=True,
            steps=[RouteStep(id="s1", tool="mcp_call")],
        )
        errors = _validate_plan(plan, self.candidates, self.ctx)
        self.assertTrue(any("不在候选清单" in error for error in errors))

    def test_missing_step_rejected(self):
        errors = _validate_plan(
            RoutePlan(needs_tools=True, steps=[]), self.candidates, self.ctx
        )
        self.assertTrue(any("steps 为空" in error for error in errors))

    def test_dependency_cycle_rejected(self):
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(id="s1", tool="knowledge_qa", depends_on=["s2"]),
                RouteStep(id="s2", tool="knowledge_qa", depends_on=["s1"]),
            ],
        )
        errors = _validate_plan(plan, self.candidates, self.ctx)
        self.assertTrue(any("循环" in error for error in errors))

    def test_bind_path_rejected(self):
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(id="s1", tool="knowledge_qa"),
                RouteStep(
                    id="s2",
                    tool="knowledge_qa",
                    depends_on=["s1"],
                    bind={"context": "s1.unknown"},
                ),
            ],
        )
        errors = _validate_plan(plan, self.candidates, self.ctx)
        self.assertTrue(any("bind" in error for error in errors))

    def test_skill_requires_candidate_skill(self):
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(
                    id="s1",
                    tool="skill_run",
                    input={"skillId": "skill-x", "question": "评估"},
                )
            ],
        )
        errors = _validate_plan(
            plan, _candidates("knowledge_qa", "skill_run"), self.ctx
        )
        self.assertTrue(any("不在候选清单" in error for error in errors))


class BuildCandidatesTest(unittest.TestCase):
    """候选能力发现测试。"""

    def test_sync_and_async_candidates_are_merged(self):
        """同步候选不能直接传给 asyncio.gather，否则会把 dict 当哈希键。"""

        async def fake_ontology(ctx):
            return []

        async def fake_skills(ctx):
            return []

        async def fake_mcp(ctx):
            return []

        async def fake_schema(ctx):
            return []

        with patch.multiple(
            intent_router,
            _candidate_ontology_and_metric=fake_ontology,
            _candidate_skills=fake_skills,
            _candidate_mcp=fake_mcp,
            _load_schema_context=fake_schema,
        ):
            candidates = asyncio.run(
                build_candidates(
                    RouteContext(question="你好", database_id="db_1")
                )
            )

        names = [candidate.name for candidate in candidates]
        self.assertIn("knowledge_qa", names)
        self.assertIn("data_query", names)


class CompoundDataPlanTest(unittest.TestCase):
    """复合数据问题拆分测试。"""

    def test_count_and_first_detail_are_split(self):
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(
                    id="s1",
                    tool="data_query",
                    input={"question": "统计红蓝双方对抗总次数，并分析第一次对抗"},
                )
            ],
        )
        expanded = _expand_compound_data_plan(
            plan,
            _candidates("data_query"),
            RouteContext(question="统计红蓝双方对抗总次数，并分析第一次对抗"),
        )
        self.assertEqual(2, len(expanded.steps))
        self.assertEqual("s1", expanded.steps[0].id)
        self.assertEqual("s2", expanded.steps[1].id)
        self.assertEqual(["s1"], expanded.steps[1].depends_on)
        self.assertIn("只统计总次数", expanded.steps[0].input["question"])
        self.assertIn("只查询第一次", expanded.steps[1].input["question"])

    def test_plain_count_is_not_split(self):
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(
                    id="s1",
                    tool="data_query",
                    input={"question": "统计案例总数"},
                )
            ],
        )
        expanded = _expand_compound_data_plan(
            plan,
            _candidates("data_query"),
            RouteContext(question="统计案例总数"),
        )
        self.assertEqual(1, len(expanded.steps))


class McpRoutingTest(unittest.TestCase):
    """MCP 强匹配、参数缺失与参数恢复测试。"""

    def _tool(self):
        return {
            "name": "killchain_events",
            "description": "杀伤链时间详情。查询装备杀伤链事件明细。",
            "scenario": "还原某台装备在指定时间段内的杀伤链过程。",
            "category": "装备",
            "inputSchema": json.dumps(
                {
                    "type": "object",
                    "properties": {
                        "equipmentNames": {"type": "array", "items": {"type": "string"}},
                        "timeRanges": {"type": "array", "items": {"type": "object"}},
                    },
                    "required": ["equipmentNames", "timeRanges"],
                },
                ensure_ascii=False,
            ),
        }

    def test_candidate_mcp_strong_match(self):
        ctx = RouteContext(question="分析装备杀伤链")
        with patch("mcp_client.list_mcp_tools", return_value=[self._tool()]):
            candidates = asyncio.run(intent_router._candidate_mcp(ctx))
        self.assertEqual("mcp_call", candidates[0].name)
        self.assertEqual("killchain_events", candidates[0].hint["recommendedToolId"])
        self.assertEqual(
            "killchain_events",
            ctx.cache["mcp_strong_match"]["toolId"],
        )

    def test_strong_match_overrides_data_query(self):
        ctx = RouteContext(question="分析装备杀伤链")
        ctx.cache["mcp_strong_match"] = {"toolId": "killchain_events"}
        plan = RoutePlan(
            needs_tools=True,
            steps=[RouteStep(id="s1", tool="data_query")],
        )
        result = _apply_mcp_strong_match(plan, ctx)
        self.assertEqual(1, len(result.steps))
        self.assertEqual("mcp_call", result.steps[0].tool)
        self.assertEqual("killchain_events", result.steps[0].input["toolId"])

    def test_missing_arguments_raise_clarification(self):
        ctx = RouteContext(question="分析装备杀伤链")
        ctx.cache["mcp_tools"] = [self._tool()]
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(
                    id="s1",
                    tool="mcp_call",
                    input={"query": "分析装备杀伤链", "toolId": "killchain_events"},
                )
            ],
        )
        with self.assertRaises(RouteClarificationRequired) as context:
            _check_mcp_arguments(plan, ctx)
        labels = [item["label"] for item in context.exception.fields]
        self.assertIn("装备名称", labels)
        self.assertIn("时间范围", labels)

    def test_placeholder_arguments_raise_clarification(self):
        ctx = RouteContext(question="分析装备杀伤链")
        ctx.cache["mcp_tools"] = [self._tool()]
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(
                    id="s1",
                    tool="mcp_call",
                    input={
                        "query": "分析装备杀伤链",
                        "toolId": "killchain_events",
                        "arguments": {
                            "equipmentNames": ["{{s1.summary.equipment}}"],
                            "timeRanges": [
                                {"startTime": "{{s1.summary.time_start}}", "stopTime": "{{s1.summary.time_end}}"}
                            ],
                            "sides": ["红方", "蓝方"],
                        },
                    },
                )
            ],
        )
        with self.assertRaises(RouteClarificationRequired) as context:
            _check_mcp_arguments(plan, ctx)
        labels = [item["label"] for item in context.exception.fields]
        self.assertIn("装备名称", labels)
        self.assertIn("时间范围", labels)
        # 自造字段 sides 应被过滤掉
        self.assertNotIn("sides", plan.steps[0].input["arguments"])

    def test_resume_plan_fills_arguments(self):
        original = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(
                    id="s1",
                    tool="mcp_call",
                    input={"query": "分析装备杀伤链", "toolId": "killchain_events"},
                )
            ],
        )
        ctx = RouteContext(
            question="分析装备杀伤链",
            clarification={
                "toolId": "killchain_events",
                "arguments": {
                    "equipmentNames": ["J-20"],
                    "timeRanges": [
                        {"startTime": "2026-11-18 00:00:00", "stopTime": "2026-11-22 23:59:59"}
                    ],
                },
                "plan": original.to_public_dict(),
            },
        )
        resumed = _resume_plan_from_clarification(ctx)
        arguments = resumed.steps[0].input["arguments"]
        self.assertEqual(["J-20"], arguments["equipmentNames"])
        self.assertEqual(1, len(arguments["timeRanges"]))


class AnalysisHintTest(unittest.TestCase):
    """注解分析提示注入测试。"""

    def test_hint_is_added_to_analysis_step_only(self):
        ctx = RouteContext(question="统计对抗次数并分析第一次对抗")
        ctx.cache["schema_brief"] = SimpleNamespace(
            analysis_hint="优先使用 airpower_case_daily；按 side 分组；汇总 sorties、losses"
        )
        plan = RoutePlan(
            needs_tools=True,
            steps=[
                RouteStep(
                    id="s1",
                    tool="data_query",
                    input={"question": "统计对抗总次数"},
                    purpose="统计总次数",
                ),
                RouteStep(
                    id="s2",
                    tool="data_query",
                    input={"question": "分析第一次红蓝对抗"},
                    purpose="分析第一次对抗",
                ),
            ],
        )
        enriched = _enrich_data_query_plan(plan, ctx)
        self.assertNotIn("数据源语义提示", enriched.steps[0].input["question"])
        self.assertIn("数据源语义提示", enriched.steps[1].input["question"])
        self.assertIn("airpower_case_daily", enriched.steps[1].input["question"])


class PlanRouteTest(unittest.TestCase):
    """端到端规划流程测试（使用假模型）。"""

    def test_plan_route_direct_answer(self):
        async def fake_llm(system_prompt: str, user_message: str) -> str:
            return '{"intent":"chitchat","needs_tools":false,"final_answer":"你好"}'

        plan = asyncio.run(
            plan_route(
                RouteContext(question="你好"),
                _candidates("knowledge_qa"),
                fake_llm,
            )
        )
        self.assertFalse(plan.needs_tools)
        self.assertEqual("你好", plan.final_answer)

    def test_plan_route_repairs_unknown_tool(self):
        calls = {"count": 0}

        async def fake_llm(system_prompt: str, user_message: str) -> str:
            calls["count"] += 1
            if calls["count"] == 1:
                return (
                    '{"needs_tools":true,"steps":['
                    '{"id":"s1","tool":"not_exists","input":{}}]}'
                )
            return (
                '{"needs_tools":true,"steps":['
                '{"id":"s1","tool":"knowledge_qa","input":{"query":"什么是制空权"}}]}'
            )

        plan = asyncio.run(
            plan_route(
                RouteContext(question="什么是制空权"),
                _candidates("knowledge_qa"),
                fake_llm,
            )
        )
        self.assertEqual(2, calls["count"])
        self.assertEqual("knowledge_qa", plan.steps[0].tool)


class NumericTest(unittest.TestCase):
    """直答含数值识别测试。"""

    def test_contains_numeric(self):
        self.assertTrue(contains_numeric("战损 5 架"))
        self.assertFalse(contains_numeric("没有具体数字的回答"))
        self.assertFalse(contains_numeric("1. 知识问答\n2. 数据查询\n3. 原因分析"))


if __name__ == "__main__":
    unittest.main()
