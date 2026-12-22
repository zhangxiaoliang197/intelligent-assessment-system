"""文件定位：qa-service 测试文件，覆盖已保存专题的地图块保存、读取与分享兼容。

作用：
    1. 验证保存专题时地图块被精简保留（仅 layers，去顶层平铺字段），看板计数排除地图块；
    2. 验证 GET /topic/{id}/map 返回专题图层与数据源信息，无地图块/不存在专题兼容；
    3. 验证旧页面保存不携带地图块时保留原专题地图块，专题模式 SQL 保存写回专题 JSON。
"""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import topic_api  # noqa: E402


def _map_block() -> dict:
    """构造多图层地图块：同时包含顶层平铺字段与 layers，模拟会话真实输出。"""
    layer = {
        "id": "lyr_1",
        "name": "基地分布",
        "query": "展示各基地位置",
        "querySpec": {"sql": "SELECT name, lng, lat FROM bases", "resultMapping": {"template": "map"}},
        "geoPoints": [{"name": "东区基地", "lng": 120.1, "lat": 30.2}],
        "routes": [],
        "areas": [],
        "circles": [],
        "color": "#2563eb",
        "rowCount": 1,
        "stale": False,
        "refreshError": "",
        "truncated": False,
        "refreshedAt": "2026-12-22T10:00:00",
    }
    return {
        "id": "blk_map",
        "type": "map",
        "template": "map",
        "title": "专题地图",
        "layers": [layer],
        "geoPoints": layer["geoPoints"],
        "routes": [],
        "areas": [],
        "circles": [],
        "layout": {"x": 0, "y": 0, "w": 12, "h": 4},
    }


def _bar_block() -> dict:
    return {
        "id": "blk_bar",
        "type": "bar",
        "template": "bar",
        "title": "各区域完成度",
        "rows": [{"区域": "东区", "完成度": 80}],
        "columns": ["区域", "完成度"],
        "config": {"xField": "区域", "yField": "完成度", "unit": "%"},
        "layout": {"x": 0, "y": 0, "w": 6, "h": 4},
    }


class SavedTopicMapTest(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(topic_api.router)
        self.client = TestClient(self.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(topic_api, "TOPIC_DIR", self.tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _save_topic(self, topic_id: str = "", blocks: list | None = None) -> str:
        payload = {
            "id": topic_id,
            "title": "测试专题",
            "databaseId": "db_test",
            "databaseName": "测试库",
            "blocks": blocks if blocks is not None else [_bar_block(), _map_block()],
        }
        res = self.client.post("/topic/save", json=payload)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        return data["id"]

    def test_save_topic_keeps_slim_map_block_and_excludes_map_from_count(self):
        topic_id = self._save_topic()
        saved = json.loads(open(os.path.join(self.tmp.name, f"{topic_id}.json"), encoding="utf-8").read())
        self.assertEqual(2, len(saved["blocks"]))
        map_block = next(b for b in saved["blocks"] if b["type"] == "map")
        self.assertIn("layers", map_block)
        self.assertEqual(1, len(map_block["layers"]))
        self.assertEqual("lyr_1", map_block["layers"][0]["id"])
        # 顶层重复平铺字段应被精简掉
        for key in ("geoPoints", "routes", "areas", "circles"):
            self.assertNotIn(key, map_block)
        listed = self.client.get("/topic/list").json()
        item = next(t for t in listed["topics"] if t["id"] == topic_id)
        self.assertEqual(1, item["blockCount"])

    def test_get_topic_map_returns_layers_and_database(self):
        topic_id = self._save_topic()
        res = self.client.get(f"/topic/{topic_id}/map")
        self.assertEqual(200, res.status_code)
        data = res.json()["data"]
        self.assertEqual(topic_id, data["topicId"])
        self.assertEqual("测试库", data["databaseName"])
        self.assertEqual("lyr_1", data["mapBlock"]["layers"][0]["id"])
        self.assertNotIn("geoPoints", data["mapBlock"])
        # 原专题详情仍返回完整地图块（含 layers），供地图页与保存合并使用
        topic = self.client.get(f"/topic/{topic_id}").json()["data"]
        map_block = next(b for b in topic["blocks"] if b["type"] == "map")
        self.assertEqual(1, len(map_block["layers"]))

    def test_topic_without_map_returns_null_and_missing_topic_404(self):
        topic_id = self._save_topic(blocks=[_bar_block()])
        res = self.client.get(f"/topic/{topic_id}/map")
        self.assertEqual(200, res.status_code)
        self.assertIsNone(res.json()["data"]["mapBlock"])
        missing = self.client.get("/topic/tpc_not_exist/map")
        self.assertEqual(404, missing.status_code)

    def test_resave_without_map_block_preserves_existing_map(self):
        topic_id = self._save_topic()
        # 模拟旧页面/旧客户端只提交看板卡片
        self._save_topic(topic_id=topic_id, blocks=[_bar_block()])
        saved = json.loads(open(os.path.join(self.tmp.name, f"{topic_id}.json"), encoding="utf-8").read())
        types = [b["type"] for b in saved["blocks"]]
        self.assertIn("map", types)
        self.assertIn("bar", types)
        map_block = next(b for b in saved["blocks"] if b["type"] == "map")
        self.assertEqual("lyr_1", map_block["layers"][0]["id"])

    def test_legacy_single_layer_map_normalized_on_save(self):
        legacy_map = {
            "id": "blk_map",
            "type": "map",
            "template": "map",
            "title": "旧地图",
            "geoPoints": [{"name": "西区基地", "lng": 110.2, "lat": 28.5}],
            "routes": [],
            "areas": [],
            "circles": [],
        }
        topic_id = self._save_topic(blocks=[_bar_block(), legacy_map])
        res = self.client.get(f"/topic/{topic_id}/map")
        data = res.json()["data"]
        self.assertEqual(1, len(data["mapBlock"]["layers"]))
        self.assertEqual("西区基地", data["mapBlock"]["layers"][0]["geoPoints"][0]["name"])

    def test_topic_block_sql_updates_map_layer_in_topic_json(self):
        topic_id = self._save_topic()
        updated_map = _map_block()
        updated_map["layers"][0]["name"] = "已修改图层"
        updated_map["layers"][0]["geoPoints"] = [{"name": "新点位", "lng": 118.0, "lat": 32.0}]
        with patch.object(topic_api, "save_custom_sql", return_value=(updated_map, "")):
            res = self.client.post("/topic/blocks/sql", json={
                "topicId": topic_id,
                "blockId": "blk_map",
                "layerId": "lyr_1",
                "sql": "SELECT name, lng, lat FROM new_bases",
            })
        self.assertEqual(200, res.status_code)
        self.assertEqual("已修改图层", res.json()["data"]["block"]["layers"][0]["name"])
        saved = json.loads(open(os.path.join(self.tmp.name, f"{topic_id}.json"), encoding="utf-8").read())
        map_block = next(b for b in saved["blocks"] if b["type"] == "map")
        self.assertEqual("新点位", map_block["layers"][0]["geoPoints"][0]["name"])


if __name__ == "__main__":
    unittest.main()
