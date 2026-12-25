"""文件定位：qa-service 测试文件，覆盖 topic_sql_validator 的比率口径静态校验。

作用：验证数量合计÷记录条数被拦截、计划量分母合法、计数型完成率合法、
      增长率等无界指标跳过、已声明口径跳过、分母缺少计划语义被拦截，
      整数除法写法被拦截且正确写法（100.0/CAST）放行，
      以及解析失败时 fail-open 不误伤。
"""
import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_sql_validator as validator  # noqa: E402
from topic_datasource import FieldSchema, SchemaIndex, TableSchema, TopicDataContext  # noqa: E402


class FakeCtx(TopicDataContext):
    """提供语义索引的最小数据源上下文（不实际执行 SQL）。"""

    def __init__(self, index):
        super().__init__("db_test", "演示数据源", "达梦", "dameng")
        self._index = index

    def index(self):
        return self._index


def _build_ctx(record_description: str = "毁伤记录表") -> FakeCtx:
    """构造通用的记录表/组织维度表/计划任务表结构，避免依赖具体业务表名。"""
    index = SchemaIndex("db_test", [
        TableSchema("ds_record", "记录表", "FACT_RECORD", description=record_description, fields=[
            FieldSchema("ORG_ID", data_type="VARCHAR", business_meaning="组织编号", role="id"),
            FieldSchema("TASK_ID", data_type="VARCHAR", business_meaning="任务编号", role="id"),
            FieldSchema("QUANTITY", data_type="INT", business_meaning="毁伤数量", role="measure"),
            FieldSchema("IS_VALID", data_type="INT", business_meaning="是否有效", role="dimension"),
        ]),
        TableSchema("ds_org", "组织维度表", "DIM_ORG", description="组织维度表（大类与名称）", fields=[
            FieldSchema("ORG_ID", data_type="VARCHAR", business_meaning="组织编号", role="id"),
            FieldSchema("ORG_CATEGORY", data_type="VARCHAR", business_meaning="组织大类", role="dimension"),
            FieldSchema("ORG_NAME", data_type="VARCHAR", business_meaning="组织名称", role="name"),
        ]),
        TableSchema("ds_plan", "计划任务表", "PLAN_TASK", description="来自数据库 演示数据源 的数据表 PLAN_TASK", fields=[
            FieldSchema("TASK_ID", data_type="VARCHAR", business_meaning="任务编号", role="id"),
            FieldSchema("ORG_ID", data_type="VARCHAR", business_meaning="组织编号", role="id"),
            FieldSchema("PLAN_TARGET_COUNT", data_type="INT", business_meaning="计划目标数量", role="measure"),
            FieldSchema("TASK_COUNT", data_type="INT", business_meaning="任务数量", role="measure"),
            FieldSchema("TASK_STATUS", data_type="VARCHAR", business_meaning="任务状态", role="status"),
        ]),
    ])
    return FakeCtx(index)


def _codes(result):
    return [i.get("code") for i in result.get("issues") or []]


class TopicMetricStaticTest(unittest.TestCase):
    def setUp(self):
        self.ctx = _build_ctx()
        self.question = "展示两类组织毁伤任务完成度横向柱形图，可按层级展开"

    def test_quantity_sum_over_count_is_flagged(self):
        """SUM(数量) / COUNT(*) 应命中 RATIO_UNIT_MISMATCH，并给出计划字段候选。"""
        sql = '''
        SELECT s.ORG_CATEGORY AS "组织类别",
               ROUND(SUM(CASE WHEN f.IS_VALID = 1 THEN f.QUANTITY ELSE 0 END) * 100.0
                     / NULLIF(COUNT(*), 0), 2) AS "任务完成度(%)"
        FROM FACT_RECORD f
        JOIN DIM_ORG s ON f.ORG_ID = s.ORG_ID
        WHERE f.IS_VALID = 1
        GROUP BY s.ORG_CATEGORY
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertIn("RATIO_UNIT_MISMATCH", _codes(result))
        issue = next(i for i in result["issues"] if i["code"] == "RATIO_UNIT_MISMATCH")
        self.assertIn("PLAN_TASK.PLAN_TARGET_COUNT", issue["message"])
        self.assertIn("COUNT", issue["message"])

    def test_plan_target_denominator_passes(self):
        """分母为计划/目标语义字段时应通过静态校验。"""
        sql = '''
        SELECT s.ORG_CATEGORY AS "组织类别",
               ROUND(SUM(CASE WHEN f.IS_VALID = 1 THEN f.QUANTITY ELSE 0 END) * 100.0
                     / NULLIF(SUM(k.PLAN_TARGET_COUNT), 0), 2) AS "任务完成度(%)"
        FROM FACT_RECORD f
        JOIN DIM_ORG s ON f.ORG_ID = s.ORG_ID
        JOIN PLAN_TASK k ON k.TASK_ID = f.TASK_ID
        WHERE f.IS_VALID = 1
        GROUP BY s.ORG_CATEGORY
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertEqual(result["issues"], [])

    def test_count_based_task_completion_passes(self):
        """按任务状态统计的完成数/总任务数属于计数比率，不应被误伤。"""
        sql = '''
        SELECT s.ORG_CATEGORY AS "组织类别",
               ROUND(COUNT(CASE WHEN k.TASK_STATUS = '已完成' THEN 1 ELSE 0 END) * 100.0
                     / NULLIF(COUNT(*), 0), 2) AS "任务完成度(%)"
        FROM PLAN_TASK k
        JOIN DIM_ORG s ON k.ORG_ID = s.ORG_ID
        GROUP BY s.ORG_CATEGORY
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertEqual(result["issues"], [])

    def test_unbounded_rate_is_skipped(self):
        """增长率等无界指标即使 SUM/COUNT 也不做比率口径拦截。"""
        sql = '''
        SELECT s.ORG_CATEGORY AS "组织类别",
               ROUND(SUM(f.QUANTITY) * 100.0 / NULLIF(COUNT(*), 0), 2) AS "增长率(%)"
        FROM FACT_RECORD f
        JOIN DIM_ORG s ON f.ORG_ID = s.ORG_ID
        WHERE f.IS_VALID = 1
        GROUP BY s.ORG_CATEGORY
        '''
        result = validator.validate_sql_against_schema(
            self.ctx, sql, question="展示两类组织毁伤任务增长率",
        )
        self.assertNotIn("RATIO_UNIT_MISMATCH", _codes(result))
        self.assertNotIn("RATIO_DENOMINATOR_UNBOUNDED", _codes(result))

    def test_declared_caliber_formula_is_skipped(self):
        """数据集描述已显式声明完成度公式时，静态校验放行。"""
        ctx = _build_ctx("毁伤记录表。统计口径：完成度=有效数量÷计划数量；必须过滤 IS_VALID = 1。")
        sql = '''
        SELECT s.ORG_CATEGORY AS "组织类别",
               ROUND(SUM(CASE WHEN f.IS_VALID = 1 THEN f.QUANTITY ELSE 0 END) * 100.0
                     / NULLIF(COUNT(*), 0), 2) AS "任务完成度(%)"
        FROM FACT_RECORD f
        JOIN DIM_ORG s ON f.ORG_ID = s.ORG_ID
        WHERE f.IS_VALID = 1
        GROUP BY s.ORG_CATEGORY
        '''
        result = validator.validate_sql_against_schema(ctx, sql, question=self.question)
        self.assertEqual(result["issues"], [])

    def test_completion_denominator_without_plan_semantics_is_flagged(self):
        """完成度分母为普通数量字段（非计划/目标/总量语义）应命中 RATIO_DENOMINATOR_UNBOUNDED。"""
        sql = '''
        SELECT s.ORG_CATEGORY AS "组织类别",
               ROUND(SUM(CASE WHEN f.IS_VALID = 1 THEN f.QUANTITY ELSE 0 END) * 100.0
                     / NULLIF(SUM(k.TASK_COUNT), 0), 2) AS "任务完成度(%)"
        FROM FACT_RECORD f
        JOIN DIM_ORG s ON f.ORG_ID = s.ORG_ID
        JOIN PLAN_TASK k ON k.TASK_ID = f.TASK_ID
        WHERE f.IS_VALID = 1
        GROUP BY s.ORG_CATEGORY
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertIn("RATIO_DENOMINATOR_UNBOUNDED", _codes(result))

    def test_parse_failure_fails_open(self):
        """SQL 无法解析时应返回 checked=False 且不产生拦截问题。"""
        result = validator.validate_sql_against_schema(
            self.ctx, "SELECT FROM WHERE ???", question=self.question,
        )
        self.assertFalse(result.get("checked"))
        self.assertEqual(result.get("issues"), [])


class TopicIntegerDivisionTest(unittest.TestCase):
    """规则 C：整数除法检测——整除写法会导致比率恒为 0，必须带修复反馈拦截。"""

    def setUp(self):
        self.ctx = _build_ctx()
        self.question = "展示各区域毁伤任务完成度，柱形图"

    def test_integer_division_percent_is_flagged(self):
        """分子/分母整除后再乘整数 100，应命中 RATIO_INTEGER_DIVISION。"""
        sql = '''
        SELECT r.ORG_NAME AS "区域",
               ROUND(SUM(f.QUANTITY) / NULLIF(SUM(k.PLAN_TARGET_COUNT), 0) * 100, 2) AS "完成度百分比"
        FROM FACT_RECORD f
        JOIN DIM_ORG r ON f.ORG_ID = r.ORG_ID
        JOIN PLAN_TASK k ON k.TASK_ID = f.TASK_ID
        GROUP BY r.ORG_NAME
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertIn("RATIO_INTEGER_DIVISION", _codes(result))
        issue = next(i for i in result["issues"] if i["code"] == "RATIO_INTEGER_DIVISION")
        self.assertIn("100.0", issue["message"])

    def test_derived_table_integer_division_is_flagged(self):
        """复现线上事故形态：先聚合派生表再整除，即使规则 A/B 因字段不可解析跳过也要拦截。"""
        sql = '''
        SELECT r.ORG_NAME AS "区域",
               ROUND(NVL(d.DONE_QTY, 0) / NULLIF(t.PLAN_QTY, 0) * 100, 2) AS "完成度百分比"
        FROM DIM_ORG r
        JOIN (
            SELECT ORG_ID, SUM(PLAN_TARGET_COUNT) AS PLAN_QTY
            FROM PLAN_TASK GROUP BY ORG_ID
        ) t ON t.ORG_ID = r.ORG_ID
        LEFT JOIN (
            SELECT ORG_ID, SUM(QUANTITY) AS DONE_QTY
            FROM FACT_RECORD WHERE IS_VALID = 1 GROUP BY ORG_ID
        ) d ON d.ORG_ID = r.ORG_ID
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertIn("RATIO_INTEGER_DIVISION", _codes(result))

    def test_decimal_multiplier_passes(self):
        """先乘 100.0（带小数点）再除的正确写法不应被拦截。"""
        sql = '''
        SELECT r.ORG_NAME AS "区域",
               ROUND(SUM(f.QUANTITY) * 100.0 / NULLIF(SUM(k.PLAN_TARGET_COUNT), 0), 2) AS "完成度百分比"
        FROM FACT_RECORD f
        JOIN DIM_ORG r ON f.ORG_ID = r.ORG_ID
        JOIN PLAN_TASK k ON k.TASK_ID = f.TASK_ID
        GROUP BY r.ORG_NAME
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertNotIn("RATIO_INTEGER_DIVISION", _codes(result))

    def test_decimal_cast_passes(self):
        """分子显式 CAST 为 DECIMAL 后再除的正确写法不应被拦截。"""
        sql = '''
        SELECT r.ORG_NAME AS "区域",
               ROUND(CAST(SUM(f.QUANTITY) AS DECIMAL(18, 4)) / NULLIF(SUM(k.PLAN_TARGET_COUNT), 0) * 100, 2) AS "完成度百分比"
        FROM FACT_RECORD f
        JOIN DIM_ORG r ON f.ORG_ID = r.ORG_ID
        JOIN PLAN_TASK k ON k.TASK_ID = f.TASK_ID
        GROUP BY r.ORG_NAME
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question=self.question)
        self.assertNotIn("RATIO_INTEGER_DIVISION", _codes(result))

    def test_non_percent_division_is_skipped(self):
        """非百分比语境且无整数倍率 100 的除法（如单位换算）不做整数除法拦截。"""
        sql = '''
        SELECT r.ORG_NAME AS "区域",
               SUM(f.QUANTITY) / 10 AS "毁伤数量(十位)"
        FROM FACT_RECORD f
        JOIN DIM_ORG r ON f.ORG_ID = r.ORG_ID
        GROUP BY r.ORG_NAME
        '''
        result = validator.validate_sql_against_schema(self.ctx, sql, question="展示各区域毁伤数量")
        self.assertNotIn("RATIO_INTEGER_DIVISION", _codes(result))


if __name__ == "__main__":
    unittest.main()
