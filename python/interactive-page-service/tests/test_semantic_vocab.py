"""词表契约测试：Python 常量必须与 semantic-schema.json 完全一致。

定位：防止 semantic-schema.json、skill_catalog、admin 注解草稿三处词表漂移。
作用：仓库内存在 Java 资源时逐项断言；仅部署 Python 的镜像里自动跳过。
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.semantic_vocab import ENTITY_KINDS, FIELD_ROLES, RADIUS_KINDS

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
_SCHEMA_PATH = os.path.join(
    _REPO_ROOT, "java", "admin-service", "src", "main", "resources", "semantic-schema.json")


class SemanticVocabContractTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if not os.path.isfile(_SCHEMA_PATH):
            raise unittest.SkipTest("未找到 semantic-schema.json，跳过跨语言词表契约校验")
        with open(_SCHEMA_PATH, "r", encoding="utf-8") as handle:
            cls.schema = json.load(handle)

    def test_entity_kinds_match_schema(self):
        enum = self.schema["$defs"]["entityKind"]["enum"]
        self.assertEqual(list(ENTITY_KINDS), enum)

    def test_field_roles_match_schema(self):
        enum = self.schema["$defs"]["fieldSemantic"]["properties"]["role"]["enum"]
        self.assertEqual(list(FIELD_ROLES), enum)

    def test_radius_kinds_match_schema(self):
        enum = self.schema["$defs"]["fieldSemantic"]["properties"]["radiusKind"]["enum"]
        self.assertEqual(list(RADIUS_KINDS), enum)


class SkillVocabTest(unittest.TestCase):

    def test_skill_catalog_reuses_single_source(self):
        from agent import skill_catalog
        self.assertEqual(skill_catalog.ALLOWED_ENTITY_KINDS, ENTITY_KINDS)
        for kind in ("unit", "person", "organization", "task", "area", "resource"):
            self.assertIn(kind, skill_catalog.ALLOWED_ENTITY_KINDS)


if __name__ == "__main__":
    unittest.main()
