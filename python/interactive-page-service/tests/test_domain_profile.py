"""第 6 批（P16）：领域简报生成与缓存测试。

定位：验证"领域叙事跟随数据源元数据"这一确定性能力，不依赖 LLM 与数据库。
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import domain_profile


def _meta(schemas):
    """构造 /export/for-llm 形态的元数据。"""
    return {"success": True, "databaseId": "db1", "data": {"schemas": schemas}}


def _schema(ds_id, name, fields, description=""):
    return {
        "datasetId": ds_id,
        "datasetName": name,
        "tableName": name,
        "description": description,
        "fields": [{"name": f} for f in fields],
    }


class DomainProfileTest(unittest.TestCase):
    """确定性领域画像：只读元数据，输出可复现。"""

    def setUp(self):
        domain_profile.clear_cache()

    def test_build_profile_lists_datasets_and_capabilities(self):
        meta = _meta([
            _schema("ds1", "订单明细", ["order_id", "lng", "lat", "created_at"]),
            _schema("ds2", "客户", ["customer_id", "segment"]),
        ])
        meta["_profiles"] = {"byId": {
            "ds1": {"capabilities": {"geo": {"lng": "lng", "lat": "lat"},
                                     "time": {"column": "created_at"},
                                     "measures": ["amount"]}},
            "ds2": {"capabilities": {"category": ["segment"]}},
        }}
        profile = domain_profile.build_profile(meta)
        self.assertIn("2 个可用数据集", profile["line"])
        self.assertIn("订单明细", profile["line"])
        self.assertIn("坐标", profile["capabilities"])
        self.assertIn("时间", profile["capabilities"])
        self.assertTrue(any("订单明细（坐标、时间、度量）" == item
                            for item in profile["datasets"]))

    def test_empty_meta_returns_empty_profile(self):
        self.assertEqual(domain_profile.build_profile({})["line"], "")
        self.assertEqual(domain_profile.format_for_prompt(
            domain_profile.build_profile({"success": False})), "")

    def test_format_includes_narrative_constraint(self):
        meta = _meta([_schema("ds1", "订单明细", ["order_id"])])
        text = domain_profile.format_for_prompt(domain_profile.build_profile(meta))
        self.assertIn("【数据领域简报】", text)
        self.assertIn("不得套用与数据无关的行业术语", text)
        # 去军事化：简报本身不得引入军事词汇
        self.assertNotIn("军用", text)
        self.assertNotIn("敌我", text)

    def test_brief_is_deterministic_when_llm_disabled(self):
        meta = _meta([_schema("ds1", "订单明细", ["order_id"])])
        with mock.patch.object(domain_profile.config, "IPAGE_DOMAIN_PROFILE_LLM", False):
            brief = domain_profile.build_brief(meta, "订单趋势")
            again = domain_profile.build_brief(meta, "订单趋势")
        self.assertIn("订单明细", brief)
        self.assertEqual(brief, again)

    def test_cache_cleared_by_invalidation(self):
        meta = _meta([_schema("ds1", "订单明细", ["order_id"])])

        def _boom(*args, **kwargs):
            raise RuntimeError("模型不可用")

        with mock.patch.object(domain_profile.config, "IPAGE_DOMAIN_PROFILE_LLM", True), \
                mock.patch.object(domain_profile, "call_llm", _boom):
            domain_profile.build_brief(meta)
        # 降级结果同样进缓存，注解变更后按数据源精确清理
        self.assertEqual(domain_profile.clear_cache("db1"), 1)
        self.assertEqual(domain_profile.clear_cache("db1"), 0)

    def test_llm_failure_falls_back_to_metadata(self):
        meta = _meta([_schema("ds1", "订单明细", ["order_id"])])

        def _boom(*args, **kwargs):
            raise RuntimeError("模型不可用")

        with mock.patch.object(domain_profile.config, "IPAGE_DOMAIN_PROFILE_LLM", True), \
                mock.patch.object(domain_profile, "call_llm", _boom):
            brief = domain_profile.build_brief(meta)
        self.assertIn("订单明细", brief)


if __name__ == "__main__":
    unittest.main()
