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
