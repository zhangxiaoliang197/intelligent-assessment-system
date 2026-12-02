"""第 6 批（P18）：筛选维度元数据化测试。

定位：验证后端把"可筛选的归属/类别/状态列"随数据包下发，前端不再猜列名。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import bundle_meta, researcher
from agent.field_resolver import FieldResolver


class FilterColumnsTest(unittest.TestCase):
    """取数侧：只列结果集中真实存在的归属/类别/状态列。"""

    def test_detects_three_dimensions_by_chinese_columns(self):
        resolver = FieldResolver(None, ["归属", "分类", "状态", "数量"], "orders")
        self.assertEqual(researcher._filter_columns(resolver), {
            "faction": ["归属"], "category": ["分类"], "status": ["状态"],
        })

    def test_missing_columns_not_reported(self):
        # 注解声明了归属列，但结果集里没有 → 不得下发该维度
        self.assertEqual(researcher._filter_columns(FieldResolver(None, ["数量", "日期"], "t")), {})

    def test_empty_resolver_returns_empty(self):
        self.assertEqual(researcher._filter_columns(None), {})


class BundleFilterDimensionsTest(unittest.TestCase):
    """数据包侧：每类维度只保留一个，值去重、至少 2 个、最多 20 个。"""

    def _bundle(self):
        return {
            "datasets": [{
                "columns": ["归属", "分类", "唯一值"],
                "rows": [
                    {"归属": "A方", "分类": "已发货", "唯一值": "x"},
                    {"归属": "B方", "分类": "待发货", "唯一值": "x"},
                    {"归属": "A方", "分类": "已发货", "唯一值": "x"},
                ],
                "filterColumns": {
                    "faction": ["归属"], "category": ["分类"], "status": ["唯一值"],
                },
                "filterValueLabels": {"归属": {"A方": "甲方"}},
            }],
        }

    def test_apply_bundle_meta_collects_dimensions(self):
        bundle = bundle_meta.apply_bundle_meta(self._bundle())
        dims = {item["kind"]: item for item in bundle["filterDimensions"]}
        self.assertEqual(dims["faction"]["values"], ["A方", "B方"])
        self.assertEqual(dims["faction"]["labels"], ["甲方", "B方"])
        self.assertEqual(dims["category"]["values"], ["已发货", "待发货"])
        # 单一取值没有筛选意义：不下发
        self.assertNotIn("status", dims)

    def test_no_dimensions_removes_field(self):
        bundle = bundle_meta.apply_bundle_meta({"datasets": [{"rows": [], "columns": []}]})
        self.assertNotIn("filterDimensions", bundle)

    def test_values_capped_at_twenty(self):
        rows = [{"c": f"v{i}"} for i in range(30)]
        bundle = bundle_meta.apply_bundle_meta({"datasets": [{
            "columns": ["c"], "rows": rows, "filterColumns": {"category": ["c"]},
        }]})
        self.assertEqual(len(bundle["filterDimensions"][0]["values"]), 20)


if __name__ == "__main__":
    unittest.main()
