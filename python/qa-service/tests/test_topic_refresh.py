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

    def test_radar_block_refresh_rebuilds_indicators_and_series(self):
        """雷达板块刷新：按最新 rows 重建 indicators/series，同时保留 rows 供切回柱状图。"""
        block = _base_block()
        block["type"] = "radar"
        block["template"] = "radar"
        block.pop("config", None)
        block["querySpec"].update({
            "sqlSource": "generated",
            "question": "用雷达图对比各机型能力",
            "sql": "SELECT 机型, 机动性, 火力 FROM t",
            "resultMapping": {
                "columns": ["机型", "机动性", "火力"], "xField": "机型", "yField": "机动性",
                "template": "radar", "resultKind": "numeric",
            },
        })
        rows = [
            {"机型": "歼击机", "机动性": 90, "火力": 80},
            {"机型": "轰炸机", "机动性": 60, "火力": 95},
        ]
        fake_ctx = FakeCtx(rows=rows)
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual(refreshed["type"], "radar")
        self.assertEqual(["机动性", "火力"], [i["name"] for i in refreshed["indicators"]])
        self.assertEqual("歼击机", refreshed["series"][0]["name"])
        self.assertEqual([90, 80], refreshed["series"][0]["values"])
        self.assertEqual(2, len(refreshed["rows"]))
        self.assertEqual(refreshed["querySpec"]["resultMapping"]["template"], "radar")

    def _summary_block(self, rows):
        return {
            "id": "blk_summary",
            "type": "summary",
            "template": "summary",
            "title": "红方各基地战备完好率文字总结",
            "text": "东湾完好率为80。",
            "rows": rows,
            "columns": ["基地", "完好率"],
            "config": {"xField": "基地", "yField": "完好率", "unit": ""},
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "question": "用文字总结红方各基地战备完好率",
                "params": {"side": "red", "dimension": "base"},
                "sql": "SELECT 基地, 完好率 FROM t",
                "schemaFingerprint": "sha1:abc123",
                "resultMapping": {
                    "columns": ["基地", "完好率"], "xField": "基地", "yField": "完好率",
                    "template": "summary", "resultKind": "numeric",
                },
                "template": "summary",
            },
        }

    def test_expandable_block_refresh_keeps_hierarchy_and_config(self):
        """层级展开卡片刷新：保留父子完整行与 expandable 配置，供前端展开按钮继续使用。"""
        rows = [
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
        ]
        block = _base_block()
        block.update({
            "type": "bar_h",
            "template": "bar_h",
            "rows": rows,
            "columns": ["体系类型", "完成度百分比"],
            "config": {"xField": "体系类型", "yField": "完成度百分比", "unit": "%"},
        })
        block["querySpec"].update({
            "sqlSource": "generated",
            "question": "两类体系毁伤任务完成度横向柱形图，支持展开子类",
            "params": {"side": "", "dimension": "体系类型", "expandable": True},
            "sql": "SELECT 体系类型, 体系子类, 完成度百分比, __expand_level FROM t",
            "resultMapping": {
                "columns": ["体系类型", "完成度百分比"], "xField": "体系类型",
                "yField": "完成度百分比", "unit": "%", "template": "bar_h", "resultKind": "numeric",
            },
            "expandable": {
                "enabled": True, "parentField": "体系类型", "childField": "体系子类",
                "levelField": "__expand_level", "defaultExpanded": False,
            },
        })
        fake_ctx = FakeCtx(rows=rows)
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual(refreshed["type"], "bar_h")
        self.assertEqual(len(refreshed["rows"]), 3)
        self.assertTrue(refreshed["querySpec"]["expandable"]["enabled"])
        self.assertEqual(refreshed["querySpec"]["expandable"]["childField"], "体系子类")
        self.assertEqual(refreshed["columns"], ["体系类型", "完成度百分比"])

    def test_summary_block_refresh_unchanged_keeps_text_without_llm(self):
        """文字总结刷新：数据未变化时不调用大模型，保留原正文与明细。"""
        rows = [{"基地": "东湾", "完好率": 80}]
        block = self._summary_block(rows)
        with patch.object(topic_refresh, "resolve_context", return_value=FakeCtx(rows=rows)), \
                patch.object(topic_refresh, "generate_summary_text") as mock_summary:
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual(refreshed["type"], "summary")
        self.assertEqual(refreshed["text"], "东湾完好率为80。")
        self.assertEqual(1, len(refreshed["rows"]))
        mock_summary.assert_not_called()

    def test_summary_block_refresh_changed_rebuilds_text(self):
        """文字总结刷新：数据变化时重新生成文字正文并保留 summary 类型。"""
        block = self._summary_block([{"基地": "东湾", "完好率": 80}])
        changed_rows = [{"基地": "东湾", "完好率": 90}]
        with patch.object(topic_refresh, "resolve_context", return_value=FakeCtx(rows=changed_rows)), \
                patch.object(topic_refresh, "generate_summary_text", return_value="东湾完好率为90。") as mock_summary:
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual(refreshed["type"], "summary")
        self.assertEqual(refreshed["text"], "东湾完好率为90。")
        self.assertEqual(refreshed["rows"][0]["完好率"], 90)
        mock_summary.assert_called_once()

    def test_summary_refresh_list_result_stays_summary(self):
        """文字总结刷新：明细型（list）结果不被强制改成表格。"""
        block = self._summary_block([{"基地": "东湾", "状态": "正常"}])
        block["columns"] = ["基地", "状态"]
        block["config"] = {"xField": "基地", "yField": "状态", "unit": ""}
        block["querySpec"]["resultMapping"].update({
            "columns": ["基地", "状态"], "xField": "基地", "yField": "状态", "resultKind": "list",
        })
        with patch.object(topic_refresh, "resolve_context",
                          return_value=FakeCtx(rows=[{"基地": "东湾", "状态": "正常"}])), \
                patch.object(topic_refresh, "generate_summary_text"):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["block"]["type"], "summary")
        self.assertEqual(res["block"]["template"], "summary")

    def test_bar_h_block_refresh_keeps_horizontal_type(self):
        """横向柱状图刷新：类型保持 bar_h，保留明细与配置供下钻和切换回竖向柱状图。"""
        block = _base_block()
        block["type"] = "bar_h"
        block["template"] = "bar_h"
        block["rows"] = [{"基地": "东湾", "数值": 80}]
        block["columns"] = ["基地", "数值"]
        block["config"] = {"xField": "基地", "yField": "数值", "unit": ""}
        block["querySpec"].update({
            "sqlSource": "generated",
            "question": "用横向柱状图展示红方各基地战备完好率",
            "sql": "SELECT 基地, 数值 FROM t",
            "resultMapping": {
                "columns": ["基地", "数值"], "xField": "基地", "yField": "数值",
                "template": "bar_h", "resultKind": "numeric",
            },
        })
        fake_ctx = FakeCtx(rows=[{"基地": "东湾", "数值": 85}])
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual("bar_h", refreshed["type"])
        self.assertEqual("bar_h", refreshed["template"])
        self.assertEqual("bar_h", refreshed["querySpec"]["resultMapping"]["template"])
        self.assertEqual(85, refreshed["rows"][0]["数值"])

    def test_radar_block_refresh_degrades_when_numeric_missing(self):
        """刷新后数据只剩一个数值列时，雷达板块降级柱状图并给出提示。"""
        block = _base_block()
        block["type"] = "radar"
        block["template"] = "radar"
        block.pop("config", None)
        block["querySpec"].update({
            "sqlSource": "generated",
            "question": "用雷达图对比各机型能力",
            "sql": "SELECT 机型, 机动性 FROM t",
            "resultMapping": {
                "columns": ["机型", "机动性"], "xField": "机型", "yField": "机动性",
                "template": "radar", "resultKind": "numeric",
            },
        })
        fake_ctx = FakeCtx(rows=[{"机型": "歼击机", "机动性": 90}])
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual(refreshed["type"], "bar")
        self.assertIn("雷达", refreshed.get("hint", ""))
        self.assertNotIn("indicators", refreshed)

    def test_data_source_missing_returns_error_but_refreshable(self):
        block = _base_block()
        from topic_datasource import TopicDataError
        with patch.object(topic_refresh, "resolve_context", side_effect=TopicDataError("数据源不存在")):
            res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertTrue(res["refreshable"])
        self.assertIn("数据源不存在", res["error"])

    def test_geo_block_refresh_rebuilds_geo_points(self):
        block = _base_block()
        block["type"] = "map"
        block["template"] = "map"
        block["geoPoints"] = [{"name": "旧点", "lng": 1.0, "lat": 2.0}]
        block.pop("rows", None)
        block.pop("columns", None)
        block.pop("config", None)
        block["querySpec"].update({
            "sqlSource": "generated",
            "question": "在地图上展示商品配送终点的坐标",
            "sql": "SELECT dest_city, dest_lat, dest_lng FROM delivery_track",
            "resultMapping": {
                "columns": [],
                "xField": "dest_lng",
                "yField": "dest_lat",
                "template": "map",
                "resultKind": "geo",
                "title": "在地图上展示商品配送终点的坐标",
                "geoFields": {"lng": "dest_lng", "lat": "dest_lat", "name": "dest_city"},
            },
        })
        rows = [
            {"dest_city": "圣保罗", "dest_lat": -23.55, "dest_lng": -46.63},
            {"dest_city": "里约", "dest_lat": -22.91, "dest_lng": -43.17},
        ]
        fake_ctx = FakeCtx(rows=rows)
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual(refreshed["type"], "map")
        self.assertEqual(refreshed["template"], "map")
        self.assertEqual(len(refreshed["geoPoints"]), 2)
        self.assertEqual(refreshed["geoPoints"][0]["name"], "圣保罗")
        self.assertEqual(refreshed["querySpec"]["resultMapping"]["geoFields"]["lng"], "dest_lng")

    def test_geo_block_refresh_without_geo_fields_falls_back_to_detection(self):
        block = _base_block()
        block["type"] = "map"
        block["template"] = "map"
        block.pop("rows", None)
        block.pop("columns", None)
        block.pop("config", None)
        block["querySpec"].update({
            "sqlSource": "generated",
            "question": "在地图上展示商品配送终点的坐标",
            "sql": "SELECT dest_city, dest_lat, dest_lng FROM delivery_track",
            "resultMapping": {
                "columns": [],
                "template": "map",
                "resultKind": "geo",
                "title": "在地图上展示商品配送终点的坐标",
            },
        })
        rows = [{"dest_city": "圣保罗", "dest_lat": -23.55, "dest_lng": -46.63}]
        fake_ctx = FakeCtx(rows=rows)
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertEqual(refreshed["type"], "map")
        self.assertEqual(len(refreshed["geoPoints"]), 1)
        self.assertEqual(refreshed["geoPoints"][0]["name"], "圣保罗")


    def test_multi_layer_map_refresh_isolates_layer_failure(self):
        class LayerCtx(FakeCtx):
            def execute(self, sql, timeout=30):
                if "bad" in sql:
                    from topic_datasource import TopicDataError
                    raise TopicDataError("执行查询失败：模拟失败")
                return [{"dest_city": "兰州", "dest_lng": 103.8, "dest_lat": 36.0}]

        def layer(layer_id, name, sql, with_old_point=False):
            return {
                "id": layer_id,
                "name": name,
                "title": name,
                "querySpec": {
                    "databaseId": "db_test",
                    "databaseName": "测试库",
                    "sqlSource": "generated",
                    "question": "在地图上展示配送终点",
                    "sql": sql,
                    "resultMapping": {
                        "columns": [],
                        "template": "map",
                        "resultKind": "geo",
                        "title": name,
                        "geoFields": {"lng": "dest_lng", "lat": "dest_lat", "name": "dest_city"},
                    },
                },
                "geoPoints": [{"name": "旧点", "lng": 1.0, "lat": 2.0}] if with_old_point else [],
                "routes": [], "areas": [], "circles": [],
                "truncated": False, "rowCount": 1 if with_old_point else 0,
            }

        block = {
            "id": "blk_map", "type": "map", "template": "map", "title": "首个地图",
            "layers": [layer("lyr_1", "第一层", "SELECT ok1", with_old_point=True),
                       layer("lyr_2", "第二层", "SELECT bad", with_old_point=True)],
            "geoPoints": [], "routes": [], "areas": [], "circles": [],
            "querySpec": {},
        }
        fake_ctx = LayerCtx()
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        out = res["block"]
        self.assertEqual(out["type"], "map")
        self.assertEqual(len(out["layers"]), 2)
        self.assertFalse(out["layers"][0]["stale"])
        self.assertTrue(out["layers"][1]["stale"])
        self.assertIn("模拟失败", out["layers"][1]["refreshError"])
        # 失败层保留旧点位，成功层更新为新点位
        self.assertEqual(out["layers"][1]["geoPoints"][0]["name"], "旧点")
        self.assertEqual(out["layers"][0]["geoPoints"][0]["name"], "兰州")
        self.assertTrue(out["stale"])
        self.assertEqual(len(out["geoPoints"]), 2)

    def _ratio_block(self, sql_source: str = "generated"):
        """构造含比率列的板块，用于验证刷新越界拦截。"""
        block = _base_block()
        block["type"] = "bar_h"
        block["template"] = "bar_h"
        block["title"] = "两类体系毁伤任务完成度"
        block["rows"] = [{"体系类别": "军事体", "任务完成度(%)": 62.83}]
        block["columns"] = ["体系类别", "任务完成度(%)"]
        block["config"] = {"xField": "体系类别", "yField": "任务完成度(%)", "unit": "%"}
        block["querySpec"].update({
            "sqlSource": sql_source,
            "builderKey": "",
            "metric": None,
            "question": "展示两类体系毁伤任务完成度横向柱形图",
            "sql": "SELECT bad",
            "schemaFingerprint": "sha1:abc123",
            "resultMapping": {
                "columns": ["体系类别", "任务完成度(%)"],
                "xField": "体系类别",
                "yField": "任务完成度(%)",
                "template": "bar_h",
                "resultKind": "numeric",
            },
            "template": "bar_h",
        })
        return block

    def test_generated_refresh_ratio_out_of_range_preserves_old_data(self):
        """生成型板块刷新结果超过 100% 时重试用尽报错并保留旧数据。"""
        block = self._ratio_block("generated")
        fake_ctx = FakeCtx(rows=[{"体系类别": "军事体", "任务完成度(%)": 123.26}])
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_refresh, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT bad", "error": ""}) as mock_gen:
            res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertIn("超出合理范围", res["error"])
        self.assertIn("保留原有数据", res["error"])
        self.assertGreaterEqual(mock_gen.call_count, 1)

    def test_custom_refresh_ratio_out_of_range_rejected(self):
        """自定义 SQL 刷新越界时拒绝覆盖旧数据且不自动改写用户 SQL。"""
        block = self._ratio_block("custom")
        fake_ctx = FakeCtx(rows=[{"体系类别": "军事体", "任务完成度(%)": 123.26}])
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_refresh, "generate_sql") as mock_gen:
            res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertIn("超出合理范围", res["error"])
        self.assertIn("保留原有数据", res["error"])
        mock_gen.assert_not_called()

    def _hierarchy_block(self, sql_source: str = "generated"):
        """构造带层级展开配置的板块，用于验证父级未汇总拦截。"""
        block = _base_block()
        block["type"] = "bar_h"
        block["template"] = "bar_h"
        block["title"] = "两类体系毁伤任务完成度"
        block["rows"] = [{"体系类型": "军事体", "完成度百分比": 62.83}]
        block["columns"] = ["体系类型", "完成度百分比"]
        block["config"] = {"xField": "体系类型", "yField": "完成度百分比", "unit": "%"}
        block["querySpec"].update({
            "sqlSource": sql_source,
            "builderKey": "",
            "metric": None,
            "question": "展示两类体系毁伤任务完成度横向柱形图，可按层级展开",
            "sql": "SELECT bad",
            "schemaFingerprint": "sha1:abc123",
            "resultMapping": {
                "columns": ["体系类型", "完成度百分比"],
                "xField": "体系类型",
                "yField": "完成度百分比",
                "template": "bar_h",
                "resultKind": "numeric",
            },
            "expandable": {
                "enabled": True,
                "parentField": "体系类型",
                "childField": "体系子类",
                "levelField": "__expand_level",
                "defaultExpanded": False,
            },
            "template": "bar_h",
        })
        return block

    def test_refresh_uppercase_level_column_normalized(self):
        """刷新结果中的大写 __EXPAND_LEVEL 应被识别为层级并规范为小写，配置继承父级维度列。"""
        rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, "__EXPAND_LEVEL": 0},
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, "__EXPAND_LEVEL": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__EXPAND_LEVEL": 1},
            {"体系类型": "社会体", "体系子类": "社会类型1", "完成度百分比": 74.11, "__EXPAND_LEVEL": 1},
        ]
        block = self._hierarchy_block("generated")
        fake_ctx = FakeCtx(rows=rows)
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_refresh, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT good", "error": ""}), \
                patch.object(topic_refresh, "generate_summary_text", return_value=""):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        refreshed = res["block"]
        self.assertTrue(all("__expand_level" in r for r in refreshed["rows"]))
        self.assertTrue(all("__EXPAND_LEVEL" not in r for r in refreshed["rows"]))
        self.assertEqual(refreshed["querySpec"]["expandable"]["levelField"], "__expand_level")
        self.assertEqual(refreshed["config"]["xField"], "体系类型")

    def test_generated_refresh_parent_not_rolled_up_preserves_old_data(self):
        """刷新层级结果中父行为 0 而下级正值时，重试用尽报错并保留旧数据。"""
        bad_rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 0, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
        ]
        block = self._hierarchy_block("generated")
        fake_ctx = FakeCtx(rows=bad_rows)
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_refresh, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT bad", "error": ""}) as mock_gen:
            res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertIn("层级汇总异常", res["error"])
        self.assertIn("保留原有数据", res["error"])
        self.assertGreaterEqual(mock_gen.call_count, 1)
        note = mock_gen.call_args.kwargs.get("previous_note", "")
        self.assertIn("父级汇总行未汇总下级数据", note)

    def test_custom_refresh_parent_not_rolled_up_rejected(self):
        """自定义 SQL 刷新出现父级未汇总时拒绝覆盖旧数据，不自动改写用户 SQL。"""
        bad_rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 0, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
        ]
        block = self._hierarchy_block("custom")
        fake_ctx = FakeCtx(rows=bad_rows)
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_refresh, "generate_sql") as mock_gen:
            res = topic_refresh.refresh_block(block)
        self.assertFalse(res["ok"])
        self.assertIn("层级汇总异常", res["error"])
        self.assertIn("保留原有数据", res["error"])
        mock_gen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
