"""结果变换能力的单元测试。

文件定位：qa-service 测试文件，覆盖 agents/result_transform.py 的规则解析、
DSL 校验和基于上一轮结果的变换执行。
作用：
    保证“用柱状图展示以上数据”“只看红方”“按机型汇总”等指导性问题
    不重新查库，且列不存在时能明确报错。
"""
from __future__ import annotations

import asyncio
import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents.errors import EvaluationError  # noqa: E402
from agents.result_transform import (  # noqa: E402
    parse_transform_rules,
    run_result_transform,
    validate_transform_spec,
)
from agents.session_context import PreviousResult  # noqa: E402


def _rows() -> list[dict]:
    """构造一份典型的上一轮结果。"""
    return [
        {"机型": "歼击机", "阵营": "红方", "出动架次": 12, "成功率": 88.5},
        {"机型": "轰炸机", "阵营": "红方", "出动架次": 5, "成功率": 76.0},
        {"机型": "歼击机", "阵营": "蓝方", "出动架次": 9, "成功率": 81.2},
        {"机型": "预警机", "阵营": "蓝方", "出动架次": 3, "成功率": 92.0},
    ]


def _previous() -> PreviousResult:
    """构造上一轮结果对象。"""
    return PreviousResult(
        result={
            "type": "data_query",
            "rawResults": _rows(),
            "totalRows": 4,
            "chartConfig": {"vizType": "table"},
        },
        question="统计红蓝双方各机型出动架次",
        message_id="msg-1",
    )


class TransformRuleTest(unittest.TestCase):
    """规则解析测试。"""

    def test_chart_rule(self):
        spec = parse_transform_rules("用柱状图展示以上数据", _rows(), list(_rows()[0].keys()))
        self.assertIsNotNone(spec)
        chart = next(op for op in spec["ops"] if op["op"] == "set_chart")
        self.assertEqual("bar", chart["vizType"])
        self.assertEqual("机型", chart["xAxis"])
        self.assertIn("出动架次", chart["yAxis"])

    def test_radar_chart_rule(self):
        """"用雷达图"指令解析为 radar 类型，数值列作维度。"""
        spec = parse_transform_rules("用雷达图展示以上数据", _rows(), list(_rows()[0].keys()))
        self.assertIsNotNone(spec)
        chart = next(op for op in spec["ops"] if op["op"] == "set_chart")
        self.assertEqual("radar", chart["vizType"])
        self.assertEqual("机型", chart["xAxis"])
        self.assertIn("出动架次", chart["yAxis"])
        self.assertIn("成功率", chart["yAxis"])

    def test_chart_rule_prefers_completion_rate_and_name_axis(self):
        """问题提到完成度时优先选择率类列，分类轴优先中文名称列而非编号列。"""
        rows = [
            {"region_id": "REG_01", "region_name": "第一作战区", "task_count": 12,
             "plan_target_total": 128, "completion_rate": 68.75},
            {"region_id": "REG_02", "region_name": "第二作战区", "task_count": 10,
             "plan_target_total": 118, "completion_rate": 63.56},
        ]
        spec = parse_transform_rules(
            "把上面的区域完成度结果改成柱状图，纵轴显示完成度百分比", rows, list(rows[0].keys())
        )
        self.assertIsNotNone(spec)
        chart = next(op for op in spec["ops"] if op["op"] == "set_chart")
        self.assertEqual("region_name", chart["xAxis"])
        self.assertEqual(["completion_rate"], chart["yAxis"])

    def test_filter_rule(self):
        spec = parse_transform_rules("只看红方", _rows(), list(_rows()[0].keys()))
        self.assertIsNotNone(spec)
        flt = next(op for op in spec["ops"] if op["op"] == "filter")
        self.assertEqual("阵营", flt["column"])
        self.assertEqual(["红方"], flt["values"])

    def test_limit_rule(self):
        spec = parse_transform_rules("前 2 条", _rows(), list(_rows()[0].keys()))
        self.assertIsNotNone(spec)
        limit = next(op for op in spec["ops"] if op["op"] == "limit")
        self.assertEqual(2, limit["n"])

    def test_group_rule(self):
        spec = parse_transform_rules("按机型统计出动架次", _rows(), list(_rows()[0].keys()))
        self.assertIsNotNone(spec)
        group = next(op for op in spec["ops"] if op["op"] == "group_by")
        self.assertEqual(["机型"], group["keys"])
        self.assertEqual("出动架次", group["metrics"][0]["column"])


class TransformValidateTest(unittest.TestCase):
    """DSL 校验测试。"""

    def test_unknown_column_rejected(self):
        errors = validate_transform_spec(
            {"ops": [{"op": "set_chart", "vizType": "bar", "xAxis": "不存在"}]},
            ["机型", "出动架次"],
        )
        self.assertTrue(any("xAxis" in error for error in errors))

    def test_unknown_op_rejected(self):
        errors = validate_transform_spec({"ops": [{"op": "run_sql"}]}, ["机型"])
        self.assertTrue(any("不支持" in error for error in errors))


class TransformRunTest(unittest.TestCase):
    """变换执行测试。"""

    def test_chart_transform_keeps_rows(self):
        result = asyncio.run(
            run_result_transform("用柱状图展示以上数据", _previous(), None)
        )
        self.assertEqual("data_query", result["type"])
        self.assertEqual(4, len(result["rawResults"]))
        self.assertEqual("bar", result["chartConfig"]["vizType"])
        self.assertTrue(result["need_conclusion"])
        self.assertEqual("msg-1", result["transformOf"])

    def test_radar_chart_transform(self):
        """雷达图结果变换：类型写入 chartConfig 且通过校验。"""
        result = asyncio.run(
            run_result_transform("用雷达图展示以上数据", _previous(), None)
        )
        self.assertEqual("radar", result["chartConfig"]["vizType"])
        self.assertTrue(result["need_chart"])
        self.assertEqual(4, len(result["rawResults"]))

    def test_filter_transform(self):
        result = asyncio.run(
            run_result_transform("只看红方", _previous(), None)
        )
        self.assertEqual(2, len(result["rawResults"]))
        self.assertTrue(all(row["阵营"] == "红方" for row in result["rawResults"]))

    def test_group_transform(self):
        result = asyncio.run(
            run_result_transform("按机型统计出动架次", _previous(), None)
        )
        self.assertEqual(3, len(result["rawResults"]))
        by_type = {row["机型"]: row["出动架次"] for row in result["rawResults"]}
        self.assertEqual(21, by_type["歼击机"])
        self.assertEqual(5, by_type["轰炸机"])
        self.assertEqual(3, by_type["预警机"])

    def test_invalid_dsl_raises(self):
        async def fake_llm(system_prompt: str, user_message: str) -> str:
            return '{"ops":[{"op":"set_chart","vizType":"bar","xAxis":"省份"}]}'

        with self.assertRaises(EvaluationError):
            asyncio.run(
                run_result_transform("按省份展示一下", _previous(), fake_llm)
            )

    def test_no_rows_raises(self):
        previous = PreviousResult(result={"type": "data_query", "rawResults": []})
        with self.assertRaises(EvaluationError):
            asyncio.run(run_result_transform("用柱状图展示以上数据", previous, None))


if __name__ == "__main__":
    unittest.main()
