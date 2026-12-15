"""专题板块刷新与结果归一化单元测试。

文件定位：qa-service 测试文件，覆盖 topic_refresh 的哈希、结果写回与刷新编排。
作用：验证无变化哈希一致、生成 SQL 刷新、旧版预置卡片不可刷新、旧板块不可刷新等行为。
"""
import copy
import os
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_refresh  # noqa: E402
from topic_datasource import TopicDataContext  # noqa: E402


class FakeCtx(TopicDataContext):
    def __init__(self, rows=None):
        super().__init__("db_test", "测试库", "MySQL", "mysql")
        self._rows = rows or []

    def index(self):
        class _Index:
            def version(self):
                return "abc123"
        return _Index()

    def execute(self, sql, timeout=30):
        return self._rows


def _base_block():
    return {
        "id": "blk_1",
        "type": "bar",
        "template": "bar",
        "title": "红方各基地战备完好率",
        "rows": [{"基地": "东湾", "数值": 80}],
        "columns": ["基地", "数值"],
        "config": {"xField": "基地", "yField": "数值", "unit": "%"},
        "querySpec": {
            "databaseId": "db_test",
            "databaseName": "测试库",
            "sqlSource": "prebuilt",
            "builderKey": "ready_rate",
            "metric": "ready_rate",
            "params": {"side": "red", "dimension": "base"},
            "sql": "SELECT * FROM t",
            "schemaFingerprint": "sha1:abc123",
            "resultMapping": {},
            "template": "bar",
        },
    }


class TopicRefreshTest(unittest.TestCase):
    def test_hash_ignores_volatile_fields(self):
        a = _base_block()
        b = copy.deepcopy(a)
        b["refreshedAt"] = "2026-12-15T10:00:00"
        b["dataHash"] = "xxx"
        self.assertEqual(topic_refresh.compute_block_hash(a), topic_refresh.compute_block_hash(b))

    def test_old_block_without_queryspec_not_refreshable(self):
        block = _base_block()
        block.pop("querySpec")
        res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertFalse(res["refreshable"])
        self.assertIn("旧版快照", res["error"])

    def test_legacy_prebuilt_block_not_refreshable(self):
        block = _base_block()
        with patch.object(topic_refresh, "resolve_context", return_value=FakeCtx()):
            res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertFalse(res["refreshable"])
        self.assertIn("旧版预置卡片", res["error"])

    def test_generated_refresh_executes_sql(self):
        block = _base_block()
        block["querySpec"].update({
            "sqlSource": "generated",
            "builderKey": "",
            "metric": None,
            "question": "红方战备完好率中位数",
            "sql": "SELECT 1 AS med",
            "resultMapping": {
                "columns": ["med"], "xField": "med", "yField": "med",
                "template": "metric", "resultKind": "numeric",
            },
        })
        block["type"] = "metric"
        block["template"] = "metric"
        block.pop("rows", None)
        block.pop("columns", None)
        block.pop("config", None)
        fake_ctx = FakeCtx(rows=[{"med": 88}])
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["block"]["value"], 88)
        self.assertEqual(res["block"]["type"], "metric")

    def test_data_source_missing_returns_error_but_refreshable(self):
        block = _base_block()
        from topic_datasource import TopicDataError
        with patch.object(topic_refresh, "resolve_context", side_effect=TopicDataError("数据源不存在")):
            res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertTrue(res["refreshable"])
        self.assertIn("数据源不存在", res["error"])


if __name__ == "__main__":
    unittest.main()
