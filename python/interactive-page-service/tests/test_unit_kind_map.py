"""第 6 批（P09）：mock 表名映射外置测试。

定位：验证"演示兼容映射"从代码搬到可替换的 JSON 文件后，默认零回归、
      文件缺失/非法只告警并退化为空映射。
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import field_resolver
from agent.field_resolver import FieldResolver


class UnitKindMapTest(unittest.TestCase):
    """映射文件加载与环境变量覆盖。"""

    def setUp(self):
        os.environ.pop("IPAGE_UNIT_KIND_MAP", None)
        field_resolver.reload_unit_kind_map()

    def tearDown(self):
        os.environ.pop("IPAGE_UNIT_KIND_MAP", None)
        field_resolver.reload_unit_kind_map()

    def test_default_file_keeps_legacy_mapping(self):
        self.assertEqual(FieldResolver(None, ["id"], "mock_enemy_threat").unit_kind(), "threat")
        self.assertEqual(FieldResolver(None, ["id"], "mock_aircraft").unit_kind(), "base")
        self.assertEqual(FieldResolver(None, ["id"], "orders").unit_kind(), "")

    def test_env_inline_json_override(self):
        os.environ["IPAGE_UNIT_KIND_MAP"] = json.dumps({"orders": "other"})
        field_resolver.reload_unit_kind_map()
        self.assertEqual(FieldResolver(None, ["id"], "orders").unit_kind(), "other")
        # 覆盖后旧映射不再生效，确认读的是覆盖值
        self.assertEqual(FieldResolver(None, ["id"], "mock_aircraft").unit_kind(), "")

    def test_env_file_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "map.json")
            with open(path, "w", encoding="utf-8") as fp:
                json.dump({"flights": "aircraft"}, fp)
            os.environ["IPAGE_UNIT_KIND_MAP"] = path
            field_resolver.reload_unit_kind_map()
            self.assertEqual(FieldResolver(None, ["id"], "flights").unit_kind(), "aircraft")

    def test_missing_file_degrades_to_empty(self):
        os.environ["IPAGE_UNIT_KIND_MAP"] = os.path.join(
            tempfile.gettempdir(), "no_such_unit_kind_map_9527.json")
        field_resolver.reload_unit_kind_map()
        self.assertEqual(field_resolver.unit_kind_map(), {})
        self.assertEqual(FieldResolver(None, ["id"], "mock_aircraft").unit_kind(), "")

    def test_invalid_json_degrades_to_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write("{not json")
            os.environ["IPAGE_UNIT_KIND_MAP"] = path
            field_resolver.reload_unit_kind_map()
            self.assertEqual(field_resolver.unit_kind_map(), {})


if __name__ == "__main__":
    unittest.main()
