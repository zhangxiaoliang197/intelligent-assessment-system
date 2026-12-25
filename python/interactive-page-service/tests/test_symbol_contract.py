"""第 7 批（P20）：符号词表三方契约测试。

定位：保证 semantic-schema.json、Python semantic_vocab、page-kit SIT_SHAPES 的符号键集完全一致；
      任一处新增/删改漏改都会让测试直接失败，避免"注解保存成功、地图静默丢图"。
作用：仓库内缺少 Java 资源或前端 vendor 时自动跳过（仅部署单个服务的镜像）。
"""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import field_resolver, planner, semantic_vocab

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
_SCHEMA_PATH = os.path.join(
    _REPO_ROOT, "java", "admin-service", "src", "main", "resources", "semantic-schema.json")
_PAGE_KIT_PATH = os.path.join(
    _REPO_ROOT, "frontend", "public", "vendor", "page-kit.js")


def _page_kit_shape_keys() -> list:
    """从 page-kit.js 的 SIT_SHAPES 字面量中提取符号键（保持定义顺序）。"""
    with open(_PAGE_KIT_PATH, "r", encoding="utf-8") as handle:
        text = handle.read()
    start = text.find("var SIT_SHAPES = {")
    end = text.find("var EVENT_COLORS", start)
    if start < 0 or end < 0:
        raise AssertionError("未找到 page-kit.js 的 SIT_SHAPES 定义")
    block = text[start:end]
    return re.findall(r"^\s{4}([a-z][a-z0-9_]*):\s*['\"]", block, re.MULTILINE)


class SymbolContractTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(_SCHEMA_PATH):
            raise unittest.SkipTest("未找到 semantic-schema.json，跳过符号契约校验")
        with open(_SCHEMA_PATH, "r", encoding="utf-8") as handle:
            cls.schema = json.load(handle)

    def test_python_symbol_keys_match_schema(self):
        enum = self.schema["$defs"]["symbol"]["enum"]
        self.assertEqual(list(semantic_vocab.SYMBOL_KEYS), enum)

    def test_page_kit_symbol_keys_match_schema(self):
        if not os.path.isfile(_PAGE_KIT_PATH):
            self.skipTest("未找到 page-kit.js，跳过前端渲染键集校验")
        enum = self.schema["$defs"]["symbol"]["enum"]
        self.assertEqual(_page_kit_shape_keys(), enum)

    def test_every_symbol_has_meta(self):
        meta = self.schema["$defs"]["symbolMeta"]
        groups = meta["groups"]
        symbols = meta["symbols"]
        entity_kinds = set(self.schema["$defs"]["entityKind"]["enum"])
        for key in self.schema["$defs"]["symbol"]["enum"]:
            self.assertIn(key, symbols, f"符号 {key} 缺少 symbolMeta")
            item = symbols[key]
            self.assertIn(item["group"], groups, f"符号 {key} 的分组未登记")
            self.assertTrue(str(item.get("label") or "").strip(), f"符号 {key} 缺少中文名")
            for kind in item.get("entityKinds") or []:
                self.assertIn(kind, entity_kinds, f"符号 {key} 引用了未知实体大类 {kind}")

    def test_entity_kind_to_unit_covers_all_kinds(self):
        for kind in semantic_vocab.ENTITY_KINDS:
            self.assertIn(kind, field_resolver.ENTITY_KIND_TO_UNIT,
                          f"实体大类 {kind} 缺少 unitKind 映射")

    def test_event_kind_is_generic_not_strike(self):
        """event 大类统一映射为通用事件，不再一律压成 event_strike。"""
        self.assertEqual(field_resolver.ENTITY_KIND_TO_UNIT["event"], "event")
        self.assertTrue(field_resolver.is_event_unit_kind("event"))
        self.assertTrue(field_resolver.is_event_unit_kind("event_strike"))

    def test_event_labels_match_schema(self):
        """事件符号的事件中文名与 semantic-schema.json 的 symbolMeta.eventLabel 一致。"""
        symbols = self.schema["$defs"]["symbolMeta"]["symbols"]
        for symbol_key, family in semantic_vocab.EVENT_SYMBOL_FAMILIES.items():
            expected = semantic_vocab.EVENT_FAMILIES[family]["label"]
            self.assertEqual(symbols[symbol_key].get("eventLabel"), expected,
                             f"符号 {symbol_key} 的 eventLabel 与 Python 事件家族不一致")

    def test_event_visual_of_priority(self):
        """事件视觉解析：符号优先，旧 unitKind 兼容，无线索回落打击事件。"""
        self.assertEqual(field_resolver.event_visual_of("radar", "event", ""),
                         ("detect", "探测事件", "radar"))
        self.assertEqual(field_resolver.event_visual_of("", "event_strike", ""),
                         ("strike", "打击事件", "boom"))
        self.assertEqual(field_resolver.event_visual_of("magnifier", "event", "自定义侦察"),
                         ("recon", "自定义侦察", "magnifier"))

    def test_skill_profile_mapping_covers_new_kinds(self):
        for kind in ("sea_surface", "sea_subsurface", "land_unit", "land_equipment",
                     "installation", "space", "sensor", "event"):
            self.assertIn(kind, planner._NEED_PROFILE_KINDS,
                          f"技能需求映射缺少新实体大类 {kind}")


if __name__ == "__main__":
    unittest.main()
