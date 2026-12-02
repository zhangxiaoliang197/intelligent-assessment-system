"""P3 值样式扩展测试：状态/阵营规范值可超出内置集合，由 valueStyles 注解提供视觉。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.dimension_graph import TableSpec
from agent.field_resolver import FieldResolver


def _resolver(value_styles, columns):
    spec = TableSpec(table="t", dataset_id="ds_x")
    spec.semantic = {"valueStyles": value_styles} if value_styles else {}
    for name, semantic in columns.items():
        spec.columns[name] = {"type": "varchar", "meaning": "", "pk": False, "semantic": semantic}
    return FieldResolver(spec, list(columns), "t")


class ValueStylesTest(unittest.TestCase):

    def test_status_key_accepts_annotation_style(self):
        r = _resolver({"status": {"signed": {"color": "#16a34a", "badge": "#16a34a"}}},
                      {"status": {"role": "status", "values": {"已签收": "signed"}}})
        self.assertEqual(r.status_key("status", "已签收"), "signed")
        self.assertEqual(r.value_styles()["status"]["signed"]["color"], "#16a34a")

    def test_status_unknown_without_style(self):
        r = _resolver(None, {"status": {"role": "status", "values": {"已签收": "signed"}}})
        self.assertEqual(r.status_key("status", "已签收"), "")

    def test_faction_color_from_style(self):
        r = _resolver({"faction": {"platform_a": {"color": "#1d4ed8"}}},
                      {"faction": {"role": "dimension", "values": {"平台方": "platform_a"}}})
        faction, color = r.faction_of({"faction": "平台方"}, column="faction")
        self.assertEqual(faction, "platform_a")
        self.assertEqual(color, "#1d4ed8")

    def test_faction_fallback_without_style(self):
        r = _resolver(None, {"faction": {"role": "dimension", "values": {"平台方": "platform_a"}}})
        faction, color = r.faction_of({"faction": "平台方"}, column="faction")
        self.assertEqual(faction, "platform_a")
        # 无 valueStyles 时回落既有调色板取色（与历史一致，非空）
        self.assertTrue(color)


if __name__ == "__main__":
    unittest.main()
