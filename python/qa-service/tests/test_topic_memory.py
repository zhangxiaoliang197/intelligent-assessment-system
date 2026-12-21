"""专题定制记忆模块单元测试。

文件定位：qa-service 测试文件，覆盖 agents/topic_memory 的记忆读写、产物提取与压缩。
作用：确认专题定制独立记忆模块的板块产物提取、原地替换、写入与压缩行为正确。
"""
import asyncio
import json
import os
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from agents import topic_memory as tm  # noqa: E402


class MemoryStore:
    def __init__(self):
        self.messages = []
        self.ctx = {}

    def get_messages(self, session_id, limit=None):
        data = self.messages[-limit:] if limit else list(self.messages)
        return {"success": True, "data": data}

    def get_context(self, session_id, context_type="full"):
        return {"success": True, "data": {"content": self.ctx.get((session_id, context_type), "")}}

    def update_context(self, session_id, content, message_range="", token_estimate=None, context_type="full"):
        self.ctx[(session_id, context_type)] = content
        return {"success": True}

    def update_session(self, *args, **kwargs):
        return {"success": True}


class TopicMemoryTest(unittest.TestCase):
    def test_extract_topic_artifacts(self):
        block = {
            "id": "blk_1",
            "type": "bar",
            "template": "bar",
            "title": "红方各基地战备完好率",
            "rows": [{"基地": "东湾", "数值": 80}],
            "columns": ["基地", "数值"],
            "config": {"xField": "基地", "yField": "数值", "unit": "%"},
            "querySpec": {
                "metric": "ready_rate", "sqlSource": "prebuilt",
                "sql": "SELECT 1", "params": {"side": "red", "dimension": "base"},
                "databaseId": "db_test", "databaseName": "测试库",
            },
        }
        arts = tm.extract_topic_artifacts(block, {"side": "red", "dimension": "base"})
        types = {a["type"] for a in arts}
        self.assertIn("topic_block", types)
        self.assertIn("data_query", types)
        self.assertIn("chart", types)
        self.assertEqual(arts[0]["blockId"], "blk_1")
        self.assertTrue(all(item.get("blockId") == "blk_1" for item in arts))

    def test_prepare_memory_reads_history_and_summary(self):
        store = MemoryStore()
        store.messages = [
            {"role": "user", "content": "红方各基地战备完好率"},
            {"role": "assistant", "content": "红方各基地战备完好率"},
        ]
        store.ctx[("sid1", "summary")] = "历史总结"
        store.ctx[("sid1", "artifact")] = json.dumps([{
            "round": 1,
            "items": [{"type": "topic_block", "title": "红方各基地战备完好率", "template": "bar"}],
        }], ensure_ascii=False)
        with patch.object(tm.chat_client, "get_messages", side_effect=store.get_messages), \
                patch.object(tm.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(tm, "_load_llm_config", return_value={"model": "deepseek-chat"}):
            bundle = tm.prepare_memory("sid1", "那蓝方呢")
        self.assertIn("历史总结", bundle.summary)
        self.assertIn("红方各基地战备完好率", bundle.history)
        self.assertIn("专题板块", bundle.artifacts)
        self.assertIn("tier", bundle.budget_info)
        self.assertIn("专题板块", bundle.to_prompt_text())

    def test_save_turn_memory_appends_artifact(self):
        store = MemoryStore()
        with patch.object(tm.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(tm.chat_client, "update_context", side_effect=store.update_context), \
                patch.object(tm, "_load_llm_config", return_value={"model": "deepseek-chat"}), \
                patch.object(tm, "should_trigger_memory_compact", return_value=False):
            tm.save_turn_memory("sid2", [{"type": "topic_block", "title": "板块1"}], 2)
        raw = store.ctx[("sid2", "artifact")]
        data = json.loads(raw)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["round"], 2)

    def test_save_turn_memory_replaces_old_block_artifacts(self):
        store = MemoryStore()
        store.ctx[("sid4", "artifact")] = json.dumps([
            {"round": 1, "items": [
                {"type": "topic_block", "blockId": "blk_1", "title": "旧卡片"},
                {"type": "data_query", "blockId": "blk_1", "sql": "SELECT old"},
            ]},
            {"round": 2, "items": [
                {"type": "topic_block", "blockId": "blk_2", "title": "另一张卡片"},
            ]},
        ], ensure_ascii=False)
        with patch.object(tm.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(tm.chat_client, "update_context", side_effect=store.update_context), \
                patch.object(tm, "_load_llm_config", return_value={"model": "deepseek-chat"}), \
                patch.object(tm, "should_trigger_memory_compact", return_value=False):
            tm.save_turn_memory(
                "sid4",
                [
                    {"type": "topic_block", "blockId": "blk_1", "title": "新卡片"},
                    {"type": "data_query", "blockId": "blk_1", "sql": "SELECT new"},
                ],
                4,
                replaces_block_id="blk_1",
            )
        data = json.loads(store.ctx[("sid4", "artifact")])
        self.assertEqual([r["round"] for r in data], [2, 4])
        all_items = [item for r in data for item in r["items"]]
        self.assertEqual(sum(1 for item in all_items if item.get("blockId") == "blk_1"), 2)
        self.assertEqual(sum(1 for item in all_items if item.get("blockId") == "blk_2"), 1)
        self.assertNotIn("SELECT old", json.dumps(data, ensure_ascii=False))

    def test_remove_block_artifacts_cleans_deleted_card(self):
        store = MemoryStore()
        store.ctx[("sid5", "artifact")] = json.dumps([
            {"round": 1, "items": [
                {"type": "topic_block", "blockId": "blk_1", "title": "卡片1"},
                {"type": "data_query", "blockId": "blk_1", "sql": "SELECT 1"},
            ]},
            {"round": 2, "items": [
                {"type": "topic_block", "blockId": "blk_2", "title": "卡片2"},
            ]},
        ], ensure_ascii=False)
        with patch.object(tm.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(tm.chat_client, "update_context", side_effect=store.update_context):
            tm.remove_block_artifacts("sid5", "blk_1")
        data = json.loads(store.ctx[("sid5", "artifact")])
        items = [item for r in data for item in r["items"]]
        self.assertTrue(all(item.get("blockId") != "blk_1" for item in items))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["blockId"], "blk_2")

    def test_compact_keeps_recent_two_rounds_and_writes_summary(self):
        store = MemoryStore()
        rounds = [
            {"round": i, "items": [{"type": "topic_block", "title": f"板块{i}"}]}
            for i in range(1, 5)
        ]
        store.ctx[("sid3", "artifact")] = json.dumps(rounds, ensure_ascii=False)

        async def fake_llm(system, user):
            return "这是压缩总结"

        with patch.object(tm.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(tm.chat_client, "update_context", side_effect=store.update_context):
            asyncio.run(tm.compact_memory_async("sid3", fake_llm, summary_label="专题定制系统"))
        self.assertEqual(store.ctx[("sid3", "summary")], "这是压缩总结")
        kept = json.loads(store.ctx[("sid3", "artifact")])
        self.assertEqual(len(kept), 2)
        self.assertEqual([r["round"] for r in kept], [3, 4])


if __name__ == "__main__":
    unittest.main()
