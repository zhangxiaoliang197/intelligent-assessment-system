"""评估分析记忆模块单元测试。

文件定位：qa-service 测试文件，覆盖 agents/evaluation_memory 的记忆读写、产物提取与压缩。
作用：确认评估分析独立记忆模块的产物提取、预算准备、写入与压缩行为正确。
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

from agents import evaluation_memory as em  # noqa: E402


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


class EvaluationMemoryTest(unittest.TestCase):
    def test_extract_artifacts_from_result(self):
        result = {
            "metricResults": [{"metricName": "战损率", "value": 0.2, "unit": "%", "definition": "口径"}],
            "stepResults": [{
                "stepId": "s1",
                "sql": "SELECT side, count(*) FROM case_daily GROUP BY side",
                "columns": ["side", "cnt"],
                "rows": [{"side": "红方", "cnt": 10}],
                "rowCount": 2,
            }],
            "chartConfig": {"title": "战损对比", "kind": "bar", "xAxis": "side", "yAxis": "cnt"},
            "geoArtifacts": [{"bbox": [1, 2, 3, 4], "featureCount": 5, "categories": ["目标"]}],
            "executedSkillId": "skill-1",
        }
        artifacts = em.extract_artifacts(result)
        types = {item["type"] for item in artifacts}
        self.assertIn("metric", types)
        self.assertIn("data_query", types)
        self.assertIn("chart", types)
        self.assertIn("geo", types)
        self.assertIn("skill", types)
        data_artifact = next(item for item in artifacts if item["type"] == "data_query")
        self.assertEqual("s1", data_artifact["step"])
        self.assertEqual(1, len(data_artifact["rows_sample"]))

    def test_prepare_memory_reads_history_and_summary(self):
        store = MemoryStore()
        store.messages = [
            {"role": "user", "content": "统计红蓝双方各机型出动架次"},
            {"role": "assistant", "content": "红方 12 架次，蓝方 9 架次"},
        ]
        store.ctx[("sid1", "summary")] = "历史总结"
        store.ctx[("sid1", "artifact")] = json.dumps([{
            "round": 1,
            "items": [
                {"type": "metric", "name": "出动架次", "value": 21, "unit": "架次"},
                {"type": "data_query", "sql": "SELECT 1", "columns": ["机型"], "rowCount": 2},
            ],
        }], ensure_ascii=False)
        with patch.object(em.chat_client, "get_messages", side_effect=store.get_messages), \
                patch.object(em.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(em, "_load_llm_config", return_value={"model": "deepseek-chat"}):
            bundle = em.prepare_memory("sid1", "总结原因")
        self.assertIn("历史总结", bundle.summary)
        self.assertIn("统计红蓝双方各机型出动架次", bundle.history)
        self.assertIn("指标[出动架次]", bundle.artifacts)
        self.assertIn("数据查询", bundle.artifacts)
        self.assertIn("tier", bundle.budget_info)

    def test_save_turn_memory_appends_artifact(self):
        store = MemoryStore()
        with patch.object(em.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(em.chat_client, "update_context", side_effect=store.update_context), \
                patch.object(em, "_load_llm_config", return_value={"model": "deepseek-chat"}), \
                patch.object(em, "should_trigger_memory_compact", return_value=False):
            em.save_turn_memory("sid2", [{"type": "metric", "name": "指标1", "value": 1}], 2)
        raw = store.ctx[("sid2", "artifact")]
        data = json.loads(raw)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["round"], 2)

    def test_compact_keeps_recent_two_rounds_and_writes_summary(self):
        store = MemoryStore()
        rounds = [
            {"round": i, "items": [{"type": "metric", "name": f"指标{i}", "value": i}]}
            for i in range(1, 5)
        ]
        store.ctx[("sid3", "artifact")] = json.dumps(rounds, ensure_ascii=False)

        async def fake_llm(system, user):
            return "评估记忆压缩总结"

        with patch.object(em.chat_client, "get_context", side_effect=store.get_context), \
                patch.object(em.chat_client, "update_context", side_effect=store.update_context):
            asyncio.run(em.compact_memory_async("sid3", fake_llm))
        self.assertEqual(store.ctx[("sid3", "summary")], "评估记忆压缩总结")
        kept = json.loads(store.ctx[("sid3", "artifact")])
        self.assertEqual(len(kept), 2)
        self.assertEqual([r["round"] for r in kept], [3, 4])


if __name__ == "__main__":
    unittest.main()
