"""文件定位：qa-service 测试文件，覆盖 topic_metric_guard 的比率列识别与结果越界拦截。

作用：验证有界比率列识别、无界指标排除、0~100/非负校验、空值与非数值处理、
      候选分母字段发现以及中文修复反馈生成。
"""
import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_metric_guard as guard  # noqa: E402
from topic_datasource import FieldSchema, SchemaIndex, TableSchema, TopicDataContext  # noqa: E402


class FakeCtx(TopicDataContext):
    """仅提供语义索引的最小数据源上下文。"""

    def __init__(self, index=None):
        super().__init__("db_test", "测试库", "MySQL", "mysql")
        self._index = index or SchemaIndex("db_test", [])

    def index(self):
        return self._index


class TopicMetricGuardTest(unittest.TestCase):
    def test_bounded_ratio_column_detection(self):
        """完成度、占比、覆盖率等有界比率列应被识别。"""
        self.assertTrue(guard.is_bounded_ratio_column("任务完成度(%)", "展示各体系任务完成度"))
        self.assertTrue(guard.is_bounded_ratio_column("占比", "统计各区域销售占比"))
        self.assertTrue(guard.is_bounded_ratio_column("覆盖率(%)", ""))
        self.assertFalse(guard.is_bounded_ratio_column("销量", "统计各区域销量"))

    def test_unbounded_rate_columns_are_excluded(self):
        """增长率、利润率等无界指标不得被当成有界比率拦截。"""
        self.assertFalse(guard.is_bounded_ratio_column("增长率(%)", "展示各区增长率"))
        self.assertFalse(guard.is_bounded_ratio_column("毛利率(%)", "展示各产品毛利率"))
        self.assertFalse(guard.is_bounded_ratio_column("同比增速", "统计同比增速"))

    def test_result_over_upper_limit_is_flagged(self):
        """完成度超过 100% 应产生 RATIO_OUT_OF_RANGE 问题。"""
        rows = [
            {"体系类别": "军事体", "任务完成度(%)": 123.26},
            {"体系类别": "社会体", "任务完成度(%)": 113.70},
        ]
        result = guard.validate_result_ratios(
            rows, ["体系类别", "任务完成度(%)"], "展示两类体系毁伤任务完成度横向柱形图",
        )
        self.assertTrue(result["checked"])
        self.assertGreaterEqual(len(result["issues"]), 2)
        self.assertTrue(all(i["code"] == "RATIO_OUT_OF_RANGE" for i in result["issues"]))
        self.assertEqual(result["issues"][0]["column"], "任务完成度(%)")
        self.assertAlmostEqual(result["issues"][0]["value"], 123.26, places=2)

    def test_valid_percentages_and_decimal_ratio_pass(self):
        """0~100 的百分比与 0~1 的小数比例均应通过。"""
        rows = [{"体系": "军事体", "完成度": 62.83}, {"体系": "社会体", "完成度": 74.11}]
        result = guard.validate_result_ratios(rows, ["体系", "完成度"], "展示体系完成度")
        self.assertTrue(result["checked"])
        self.assertEqual(result["issues"], [])
        rows2 = [{"体系": "A", "占比": 0.35}, {"体系": "B", "占比": 0.65}]
        result2 = guard.validate_result_ratios(rows2, ["体系", "占比"], "展示体系占比")
        self.assertTrue(result2["checked"])
        self.assertEqual(result2["issues"], [])

    def test_negative_bounded_ratio_is_flagged(self):
        """占比/完成度出现负数应被拦截。"""
        rows = [{"区域": "东区", "占比": -5.0}]
        result = guard.validate_result_ratios(rows, ["区域", "占比"], "展示区域占比")
        self.assertTrue(result["checked"])
        self.assertEqual(len(result["issues"]), 1)
        self.assertEqual(result["issues"][0]["bound"], "min")

    def test_growth_rate_over_100_is_not_flagged(self):
        """增长率 150%、利润率 -3% 等无界指标即使越界也不拦截。"""
        growth = [{"区域": "东区", "增长率(%)": 150.0}, {"区域": "西区", "增长率(%)": -20.0}]
        self.assertFalse(guard.validate_result_ratios(growth, ["区域", "增长率(%)"], "展示各区增长率")["checked"])
        margin = [{"产品": "A", "毛利率(%)": -3.0}]
        self.assertFalse(guard.validate_result_ratios(margin, ["产品", "毛利率(%)"], "展示产品毛利率")["checked"])

    def test_percent_string_and_invalid_values_are_parsed(self):
        """字符串百分比可解析校验，空值与不可解析文本跳过。"""
        rows = [
            {"基地": "东湾", "完成度": "85.5%"},
            {"基地": "西湾", "完成度": "N/A"},
            {"基地": "南湾", "完成度": None},
        ]
        result = guard.validate_result_ratios(rows, ["基地", "完成度"], "展示基地完成度")
        self.assertTrue(result["checked"])
        self.assertEqual(result["issues"], [])
        bad_rows = [{"基地": "东湾", "完成度": "120%"}]
        result_bad = guard.validate_result_ratios(bad_rows, ["基地", "完成度"], "展示基地完成度")
        self.assertEqual(len(result_bad["issues"]), 1)

    def test_repair_note_contains_candidates(self):
        """修复反馈应包含越界描述、COUNT(*) 风险提示与候选分母字段。"""
        issues = [{
            "code": "RATIO_OUT_OF_RANGE", "column": "任务完成度(%)",
            "value": 123.26, "bound": "max", "limit": 100.0,
        }]
        note = guard.build_ratio_repair_note(issues, ["PLAN_TASK.PLAN_TARGET_COUNT(计划目标数量)"])
        self.assertIn("123.26", note)
        self.assertIn("COUNT(*)", note)
        self.assertIn("PLAN_TASK.PLAN_TARGET_COUNT", note)

    def test_plan_like_candidates_discovery(self):
        """候选分母字段按计划/目标语义动态发现，引用表优先且排除 ID 角色。"""
        index = SchemaIndex("db_test", [
            TableSchema("ds1", "记录表", "FACT_RECORD", fields=[
                FieldSchema("SYSTEM_ID", data_type="VARCHAR", business_meaning="体系编号", role="id"),
                FieldSchema("QUANTITY", data_type="INT", business_meaning="毁伤数量", role="measure"),
            ]),
            TableSchema("ds2", "任务表", "PLAN_TASK", fields=[
                FieldSchema("PLAN_TARGET_COUNT", data_type="INT", business_meaning="计划目标数量", role="measure"),
                FieldSchema("PLAN_ID", data_type="VARCHAR", business_meaning="计划编号", role="id"),
            ]),
        ])
        ctx = FakeCtx(index)
        candidates = guard.collect_plan_like_candidates(ctx, ["FACT_RECORD"])
        self.assertTrue(candidates)
        self.assertIn("PLAN_TASK.PLAN_TARGET_COUNT", candidates[0])
        self.assertFalse(any("PLAN_ID" in c for c in candidates))


if __name__ == "__main__":
    unittest.main()
