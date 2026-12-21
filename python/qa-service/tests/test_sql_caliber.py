"""
文件定位：qa-service 测试文件，覆盖 agents/sql_caliber.py 的口径声明解析与 SQL 口径校验。
作用：
    验证数据集描述中的「统计口径」句子能被正确拆分与渲染，且「必须过滤」「禁止过滤」
    规则能拦截不合口径的聚合 SQL、放行合规 SQL 与未声明口径的数据集。
"""
from __future__ import annotations

import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents.sql_caliber import (  # noqa: E402
    parse_caliber_rules,
    render_caliber_block,
    split_description,
    validate_sql_caliber,
)

RECORD_DESC = (
    "毁伤记录表（毁伤明细事实，完成度分子来源）。"
    "统计口径：有效毁伤数量=SUM(CASE WHEN is_effective=1 THEN damage_quantity ELSE 0 END)；"
    "必须过滤 is_effective=1；禁止过滤 confirmed（仅战果核验状态，不参与完成度）；"
    "只输出唯一口径。"
)
TASK_DESC = (
    "毁伤任务表（计划分母来源）。"
    "统计口径：计划毁伤目标数=SUM(plan_target_count)，每个任务只计一次。"
)


class CaliberParseTest(unittest.TestCase):
    """口径声明解析与渲染测试。"""

    def test_split_description(self):
        clean, body = split_description(RECORD_DESC)
        self.assertIn("毁伤记录表", clean)
        self.assertNotIn("必须过滤", clean)
        self.assertIn("必须过滤 is_effective=1", body)

    def test_render_caliber_block(self):
        block = render_caliber_block(RECORD_DESC)
        self.assertTrue(block.startswith("\n口径: "))
        self.assertIn("禁止过滤 confirmed", block)
        self.assertEqual("", render_caliber_block("普通数据集描述"))

    def test_parse_rules(self):
        rules = parse_caliber_rules(RECORD_DESC)
        self.assertEqual([("is_effective", "1")], rules["required_filters"])
        self.assertEqual(["confirmed"], rules["forbidden_filters"])
        self.assertEqual([], parse_caliber_rules(TASK_DESC)["required_filters"])


class CaliberValidateTest(unittest.TestCase):
    """SQL 口径校验测试。"""

    def test_missing_required_filter_rejected(self):
        sql = "SELECT system_id, SUM(damage_quantity) AS qty FROM airpower_damage_record GROUP BY system_id"
        ok, msg = validate_sql_caliber(sql, [("airpower_damage_record", RECORD_DESC)])
        self.assertFalse(ok)
        self.assertIn("is_effective = 1", msg)

    def test_required_filter_accepted(self):
        sql = (
            "SELECT system_id, SUM(CASE WHEN is_effective = 1 THEN damage_quantity ELSE 0 END) AS qty "
            "FROM airpower_damage_record GROUP BY system_id"
        )
        ok, _ = validate_sql_caliber(sql, [("airpower_damage_record", RECORD_DESC)])
        self.assertTrue(ok)

    def test_required_filter_in_syntax_accepted(self):
        sql = "SELECT COUNT(*) FROM airpower_damage_record WHERE is_effective IN (1)"
        ok, _ = validate_sql_caliber(sql, [("airpower_damage_record", RECORD_DESC)])
        self.assertTrue(ok)

    def test_forbidden_filter_rejected(self):
        sql = (
            "SELECT COUNT(*) FROM airpower_damage_record "
            "WHERE confirmed = 1 AND is_effective = 1"
        )
        ok, msg = validate_sql_caliber(sql, [("airpower_damage_record", RECORD_DESC)])
        self.assertFalse(ok)
        self.assertIn("confirmed", msg)

    def test_plain_select_not_blocked(self):
        sql = "SELECT record_id, confirmed FROM airpower_damage_record"
        ok, _ = validate_sql_caliber(sql, [("airpower_damage_record", RECORD_DESC)])
        self.assertTrue(ok)

    def test_no_caliber_declaration_passes(self):
        sql = "SELECT system_id, SUM(damage_quantity) FROM airpower_damage_record GROUP BY system_id"
        ok, _ = validate_sql_caliber(sql, [("airpower_damage_record", "普通描述")])
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
