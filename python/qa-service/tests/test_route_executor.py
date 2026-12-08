"""路由执行器与结果组装的单元测试。

文件定位：qa-service 的测试文件，覆盖 agents/route_executor.py 与
agents/route_assembler.py 的纯逻辑部分。

作用：
    校验 observation 抽取、冲突检测、单工具结果保留、多工具冲突并列、
    参数绑定、MCP 参数校验与重试策略，避免组装层改写原始图表或合并冲突数值。
"""
import asyncio
import json
import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents.intent_router import RouteContext, RoutePlan, RouteStep  # noqa: E402
from agents.route_assembler import (  # noqa: E402
    assemble_route_result,
    detect_conflicts,
    extract_observations,
    extract_observations_with_llm,
)
from agents.route_executor import (  # noqa: E402
    RouteStepError,
    StepOutcome,
    _apply_bind,
    _data_query_failure_reason,
    _filter_mcp_arguments,
    _retryable_tool,
    _validate_mcp_arguments,
)


def _run(coro):
    """同步执行协程，避免依赖第三方异步测试插件。"""
    return asyncio.run(coro)


class ObservationTest(unittest.TestCase):
    """observation 抽取与冲突检测测试。"""

    def test_extract_metric_rows(self):
        outcome = StepOutcome(
            step_id="s1",
            tool="metric_query",
            result={
                "rawResults": [
                    {"指标": "战损交换比", "数值": 2.0, "单位": "倍"},
                    {"指标": "任务完成率", "数值": 88.5, "单位": "%"},
                ]
            },
        )
        observations = extract_observations(outcome)
        self.assertEqual(2, len(observations))
        self.assertEqual("战损交换比", observations[0]["metric"])
        self.assertEqual(2.0, observations[0]["value"])
        self.assertEqual("s1", observations[0]["sourceStep"])

    def test_extract_numeric_columns(self):
        outcome = StepOutcome(
            step_id="s2",
            tool="data_query",
            result={
                "rawResults": [
                    {"阵营": "红方", "战损数": 12, "完好率": "75%"},
                ]
            },
        )
        observations = extract_observations(outcome)
        metrics = {item["metric"] for item in observations}
        self.assertIn("完好率", metrics)
        value = next(item["value"] for item in observations if item["metric"] == "完好率")
        self.assertEqual(75.0, value)

    def test_detect_conflicts(self):
        observations = [
            {
                "metric": "战损交换比",
                "value": 2.0,
                "unit": "倍",
                "sourceStep": "s1",
                "sourceTool": "metric_query",
            },
            {
                "metric": "战损交换比（倍）",
                "value": 3.0,
                "unit": "倍",
                "sourceStep": "s2",
                "sourceTool": "data_query",
            },
        ]
        conflicts = detect_conflicts(observations)
        self.assertEqual(1, len(conflicts))
        self.assertEqual("战损交换比", conflicts[0]["metric"])
        self.assertEqual(2, len(conflicts[0]["values"]))

    def test_same_step_rows_are_not_conflict(self):
        observations = [
            {
                "metric": "出动架次",
                "value": 27.0,
                "unit": "",
                "sourceStep": "s3",
                "sourceTool": "data_query",
            },
            {
                "metric": "出动架次",
                "value": 38.0,
                "unit": "",
                "sourceStep": "s3",
                "sourceTool": "data_query",
            },
        ]
        self.assertEqual([], detect_conflicts(observations))

    def test_extract_with_llm(self):
        """非结构化结果允许模型补抽取，并保留抽取数值。"""

        async def fake_llm(system_prompt: str, user_message: str) -> str:
            return json.dumps(
                {"observations": [{"metric": "战损", "value": 7, "unit": "架"}]},
                ensure_ascii=False,
            )

        outcome = StepOutcome(
            step_id="s1",
            tool="knowledge_qa",
            summary="本次战损 7 架",
            result={"final_answer": "本次战损 7 架"},
        )
        observations = _run(extract_observations_with_llm(outcome, fake_llm))
        self.assertEqual(1, len(observations))
        self.assertEqual("战损", observations[0]["metric"])
        self.assertEqual(7.0, observations[0]["value"])


class AssembleTest(unittest.TestCase):
    """结果组装测试。"""

    def test_single_tool_keeps_chart(self):
        plan = RoutePlan(
            intent="data_stats",
            needs_tools=True,
            steps=[RouteStep(id="s1", tool="data_query")],
            confidence=0.9,
        )
        outcome = StepOutcome(
            step_id="s1",
            tool="data_query",
            status="completed",
            summary="战损 5 架",
            result={
                "type": "data_query",
                "final_answer": "战损 5 架",
                "chartConfig": {"vizType": "bar"},
            },
        )
        result = _run(
            assemble_route_result(
                RouteContext(question="统计战损"),
                plan,
                {"s1": outcome},
                [],
                [],
                _fake_llm,
            )
        )
        self.assertEqual({"vizType": "bar"}, result["chartConfig"])
        self.assertEqual("战损 5 架", result["final_answer"])
        self.assertEqual("data_query", result["routePlan"]["primaryTool"])

    def test_primary_step_from_plan_is_used(self):
        plan = RoutePlan(
            intent="data_stats",
            needs_tools=True,
            steps=[
                RouteStep(id="s1", tool="data_query"),
                RouteStep(id="s2", tool="data_query", depends_on=["s1"]),
            ],
            assembly={"mode": "merge", "primaryStep": "s2"},
        )
        count_outcome = StepOutcome(
            step_id="s1",
            tool="data_query",
            status="completed",
            summary="总数 1",
            result={
                "type": "data_query",
                "final_answer": "总数 1",
                "generatedSql": "SELECT COUNT(*) FROM airpower_case",
                "rawResults": [{"total": 1}],
            },
        )
        detail_outcome = StepOutcome(
            step_id="s2",
            tool="data_query",
            status="completed",
            summary="明细 2 行",
            result={
                "type": "data_query",
                "final_answer": "明细 2 行",
                "generatedSql": "SELECT * FROM airpower_case_daily LIMIT 2",
                "rawResults": [{"side": "red"}, {"side": "blue"}],
            },
        )
        result = _run(
            assemble_route_result(
                RouteContext(question="统计并分析"),
                plan,
                {"s1": count_outcome, "s2": detail_outcome},
                [],
                [],
                _fake_llm,
            )
        )
        self.assertIn("airpower_case_daily", result["generatedSql"])
        self.assertEqual(2, len(result["rawResults"]))

    def test_multi_tool_keeps_conflicting_values(self):
        plan = RoutePlan(
            intent="data_stats",
            needs_tools=True,
            steps=[
                RouteStep(id="s1", tool="metric_query"),
                RouteStep(id="s2", tool="data_query"),
            ],
            confidence=0.9,
        )
        metric_outcome = StepOutcome(
            step_id="s1",
            tool="metric_query",
            status="completed",
            summary="指标口径 2 倍",
            result={
                "type": "general",
                "final_answer": "指标口径 2 倍",
                "rawResults": [
                    {"指标": "战损交换比", "数值": 2.0, "单位": "倍"}
                ],
            },
        )
        data_outcome = StepOutcome(
            step_id="s2",
            tool="data_query",
            status="completed",
            summary="查库口径 3 倍",
            result={
                "type": "data_query",
                "final_answer": "查库口径 3 倍",
                "rawResults": [
                    {"指标": "战损交换比", "数值": 3.0, "单位": "倍"}
                ],
            },
        )
        observations = extract_observations(metric_outcome) + extract_observations(
            data_outcome
        )
        conflicts = detect_conflicts(observations)
        result = _run(
            assemble_route_result(
                RouteContext(question="统计战损交换比"),
                plan,
                {"s1": metric_outcome, "s2": data_outcome},
                observations,
                conflicts,
                _fake_llm,
            )
        )
        answer = result["final_answer"]
        self.assertIn("综合结论", answer)
        self.assertIn("2.0", answer)
        self.assertIn("3.0", answer)
        self.assertEqual(1, len(result["routePlan"]["conflicts"]))


class DataQueryFailureTest(unittest.TestCase):
    """SQL 生成失败与正常 0 行的区分测试。"""

    def test_sql_not_generated_is_failure(self):
        reason = _data_query_failure_reason(
            {
                "query_type": "data_query",
                "generatedSql": "",
                "totalRows": 0,
                "executionError": "缺少 GROUP BY 子句",
            }
        )
        self.assertIn("GROUP BY", reason)

    def test_generated_sql_with_zero_rows_is_not_failure(self):
        reason = _data_query_failure_reason(
            {
                "query_type": "data_query",
                "generatedSql": "SELECT COUNT(*) FROM airpower_case",
                "totalRows": 0,
            }
        )
        self.assertEqual("", reason)

    def test_knowledge_route_is_not_failure(self):
        reason = _data_query_failure_reason(
            {
                "query_type": "general_analysis",
                "generatedSql": "",
                "totalRows": 0,
            }
        )
        self.assertEqual("", reason)


class HarnessTest(unittest.TestCase):
    """Harness 自检误报修复测试。"""

    def test_content_keyword_is_warning_not_error(self):
        from evaluation_api import _harness_self_check

        checks = _harness_self_check(
            [
                {
                    "step": "route-step-s1",
                    "description": "执行能力：知识问答",
                    "status": "completed",
                    "detail": "知识库未命中，无法给出引用，已使用通用知识回答。",
                }
            ],
            {"final_answer": "通用知识回答"},
        )
        step_check = next(item for item in checks if item["step"] == "route-step-s1-harness")
        self.assertEqual("completed", step_check["status"])
        self.assertTrue(step_check["warning"])

    def test_real_error_still_fails(self):
        from evaluation_api import _harness_self_check

        checks = _harness_self_check(
            [
                {
                    "step": "99",
                    "description": "SQL生成",
                    "status": "error",
                    "detail": "SQL 生成失败",
                }
            ],
            {"final_answer": "错误说明"},
        )
        step_check = next(item for item in checks if item["step"] == "99-harness")
        self.assertEqual("error", step_check["status"])
        self.assertFalse(step_check["warning"])


class ExecutorHelperTest(unittest.TestCase):
    """执行器辅助逻辑测试。"""

    def test_apply_bind_summary(self):
        outcomes = {
            "s1": StepOutcome(
                step_id="s1",
                tool="data_query",
                status="completed",
                summary="上游结论",
                result={"rawResults": []},
            )
        }
        bound = _apply_bind(
            {"query": "原始问题"},
            {"context": "s1.summary"},
            outcomes,
        )
        self.assertEqual("上游结论", bound["context"])
        self.assertEqual("原始问题", bound["query"])

    def test_apply_bind_missing_step(self):
        with self.assertRaises(ValueError):
            _apply_bind({}, {"context": "s9.summary"}, {})

    def test_mcp_not_retryable(self):
        self.assertFalse(_retryable_tool("mcp_call"))
        self.assertTrue(_retryable_tool("knowledge_qa"))
        self.assertTrue(_retryable_tool("data_query"))

    def test_mcp_required_arguments(self):
        tool = {"inputSchema": json.dumps({"required": ["city"]})}
        with self.assertRaises(RouteStepError) as context:
            _validate_mcp_arguments(tool, {})
        self.assertFalse(context.exception.retryable)
        _validate_mcp_arguments(tool, {"city": "北京"})

    def test_mcp_placeholder_arguments_rejected(self):
        tool = {
            "inputSchema": json.dumps(
                {
                    "required": ["equipmentNames", "timeRanges"],
                    "properties": {
                        "equipmentNames": {"type": "array"},
                        "timeRanges": {"type": "array"},
                    },
                }
            )
        }
        with self.assertRaises(RouteStepError):
            _validate_mcp_arguments(
                tool,
                {
                    "equipmentNames": ["{{s1.summary}}"],
                    "timeRanges": [{"startTime": "{{a}}", "stopTime": "{{b}}"}],
                },
            )

    def test_mcp_unknown_arguments_are_filtered(self):
        tool = {
            "inputSchema": json.dumps(
                {
                    "properties": {
                        "equipmentNames": {"type": "array"},
                        "timeRanges": {"type": "array"},
                    }
                }
            )
        }
        filtered = _filter_mcp_arguments(
            tool,
            {
                "equipmentNames": ["J-20"],
                "timeRanges": [],
                "sides": ["红方"],
                "equipmentTypes": ["J-20"],
            },
        )
        self.assertEqual({"equipmentNames", "timeRanges"}, set(filtered))


async def _fake_llm(system_prompt: str, user_message: str) -> str:
    """测试用大模型：固定返回综合结论。"""
    return "综合结论：请结合两条路径的口径判断。"


if __name__ == "__main__":
    unittest.main()
