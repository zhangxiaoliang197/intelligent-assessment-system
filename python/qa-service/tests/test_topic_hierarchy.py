"""文件定位：qa-service 测试文件，覆盖专题定制层级展开结果契约的解析与校验。

作用：验证父子两层结果识别、辅助列隐藏、非法结构拒绝以及不支持模板降级，确保代码不硬编码业务表字段。
"""
import os
import sys
import unittest

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_hierarchy as th  # noqa: E402


def _hierarchy_rows():
    """构造合法的父子两层结果：社会体无子级，军事体有两个子级。"""
    return [
        {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, th.EXPAND_LEVEL_COLUMN: 0},
        {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, th.EXPAND_LEVEL_COLUMN: 0},
        {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, th.EXPAND_LEVEL_COLUMN: 1},
        {"体系类型": "军事体", "体系子类": "军事类型2", "完成度百分比": 66.06, th.EXPAND_LEVEL_COLUMN: 1},
    ]


class TopicHierarchyTest(unittest.TestCase):
    def test_parse_valid_hierarchy_rows(self):
        """合法父子行：识别父子列、隐藏辅助列并提供父级推断行。"""
        rows = _hierarchy_rows()
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNotNone(hierarchy, error)
        self.assertEqual(hierarchy["parentField"], "体系类型")
        self.assertEqual(hierarchy["childField"], "体系子类")
        self.assertEqual(hierarchy["displayColumns"], ["体系类型", "完成度百分比"])
        self.assertTrue(hierarchy["config"]["enabled"])
        self.assertEqual(len(hierarchy["parentRows"]), 2)
        self.assertEqual(len(hierarchy["allRows"]), 4)
        infer_rows = th.prepare_inference_rows(hierarchy, rows)
        self.assertEqual(list(infer_rows[0].keys()), ["体系类型", "完成度百分比"])
        self.assertEqual([r["体系类型"] for r in infer_rows], ["社会体", "军事体"])

    def test_uppercase_level_column_is_normalized(self):
        """达梦/Oracle 将未加引号的层级别名转大写时，应兼容识别并统一规范为小写。"""
        rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, "__EXPAND_LEVEL": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__EXPAND_LEVEL": 1},
        ]
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNotNone(hierarchy, error)
        self.assertEqual(hierarchy["levelField"], th.EXPAND_LEVEL_COLUMN)
        self.assertEqual(hierarchy["config"]["levelField"], th.EXPAND_LEVEL_COLUMN)
        for row in hierarchy["allRows"]:
            self.assertIn(th.EXPAND_LEVEL_COLUMN, row)
            self.assertNotIn("__EXPAND_LEVEL", row)
        self.assertEqual(th.validate_hierarchy_rollup(hierarchy), [])
        # 应用层级结果时，输出行必须使用小写层级列，避免前端按 levelField 读取不到
        merged = th.apply_hierarchy_to_result({"rows": rows}, hierarchy, rows)
        self.assertTrue(all(th.EXPAND_LEVEL_COLUMN in r for r in merged["rows"]))
        self.assertTrue(all("__EXPAND_LEVEL" not in r for r in merged["rows"]))
        # 降级清理辅助列时也不区分大小写
        stripped = th.strip_expand_helpers(rows)
        self.assertTrue(all("__EXPAND_LEVEL" not in r for r in stripped))

    def test_parent_zero_with_positive_children_is_flagged(self):
        """父级行指标为 0、子级存在正值时，识别为父级未汇总下级数据。"""
        rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 0, th.EXPAND_LEVEL_COLUMN: 0},
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, th.EXPAND_LEVEL_COLUMN: 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, th.EXPAND_LEVEL_COLUMN: 1},
            {"体系类型": "军事体", "体系子类": "军事类型2", "完成度百分比": 66.06, th.EXPAND_LEVEL_COLUMN: 1},
        ]
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNotNone(hierarchy, error)
        issues = th.validate_hierarchy_rollup(hierarchy)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]["code"], "HIERARCHY_PARENT_NOT_ROLLED_UP")
        self.assertEqual(issues[0]["parentValue"], "军事体")
        self.assertEqual(issues[0]["column"], "完成度百分比")
        detail = th.describe_hierarchy_rollup_issues(issues)
        self.assertIn("军事体", detail)
        note = th.build_hierarchy_rollup_note(issues)
        self.assertIn("ROOT_ID", note)
        self.assertIn("0%", note)
        self.assertIn("NULL", note)

    def test_parent_rolled_up_passes(self):
        """父级已汇总下级数据（62.83）时不应报异常。"""
        rows = _hierarchy_rows()
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNotNone(hierarchy, error)
        self.assertEqual(th.validate_hierarchy_rollup(hierarchy), [])

    def test_unbounded_rate_column_not_flagged(self):
        """增长率等无界比率列允许父级为 0 而下级为正值，不做未汇总误判。"""
        rows = [
            {"体系类型": "军事体", "体系子类": None, "增长率": 0, th.EXPAND_LEVEL_COLUMN: 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "增长率": 12.5, th.EXPAND_LEVEL_COLUMN: 1},
        ]
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNotNone(hierarchy, error)
        self.assertEqual(th.validate_hierarchy_rollup(hierarchy), [])

    def test_missing_level_column_rejected(self):
        """缺少 __expand_level 列时必须拒绝并给出中文原因。"""
        rows = [{"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.1}]
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNone(hierarchy)
        self.assertIn(th.EXPAND_LEVEL_COLUMN, error)

    def test_only_parent_rows_rejected(self):
        """只有父级行、没有子级明细行时拒绝，避免生成空展开按钮。"""
        rows = [
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, th.EXPAND_LEVEL_COLUMN: 0},
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, th.EXPAND_LEVEL_COLUMN: 0},
        ]
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNone(hierarchy)
        self.assertIn("子级", error)

    def test_orphan_child_rejected(self):
        """子级行所属父级缺少汇总行时必须拒绝。"""
        rows = [
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, th.EXPAND_LEVEL_COLUMN: 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, th.EXPAND_LEVEL_COLUMN: 1},
        ]
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNone(hierarchy)
        self.assertIn("军事体", error)

    def test_apply_hierarchy_to_result_keeps_full_rows(self):
        """应用层级结果后保留完整父子行，展示列不包含子级列与层级辅助列。"""
        rows = _hierarchy_rows()
        hierarchy, error = th.parse_hierarchy_rows(rows)
        self.assertIsNotNone(hierarchy, error)
        base = {
            "rows": [{"体系类型": "社会体", "完成度百分比": 74.11}],
            "columns": ["体系类型", "完成度百分比"],
            "x_field": "体系类型",
            "row_count": 1,
        }
        merged = th.apply_hierarchy_to_result(base, hierarchy, rows)
        self.assertEqual(len(merged["rows"]), 4)
        self.assertEqual(merged["columns"], ["体系类型", "完成度百分比"])
        self.assertTrue(merged["expandable"]["enabled"])
        self.assertEqual(merged["row_count"], 4)

    def test_coerce_unsupported_template(self):
        """不支持展开的模板自动降级为横向柱状图或表格并返回中文提示。"""
        template, hint = th.coerce_supported_template("line")
        self.assertEqual(template, "bar_h")
        self.assertIn("不支持层级展开", hint)
        same, same_hint = th.coerce_supported_template("bar_h")
        self.assertEqual(same, "bar_h")
        self.assertEqual(same_hint, "")


if __name__ == "__main__":
    unittest.main()
