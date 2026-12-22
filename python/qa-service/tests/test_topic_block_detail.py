"""专题定制卡片数据表与自定义 SQL 服务单元测试。

文件定位：qa-service 测试文件，覆盖 topic_block_detail 的表识别、表详情组装、
自定义 SQL 校验保存与 custom 刷新分支。
"""
import os
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_block_detail as detail  # noqa: E402
import topic_refresh  # noqa: E402
from topic_datasource import (  # noqa: E402
    FieldSchema,
    SchemaIndex,
    TableSchema,
    TopicDataContext,
    TopicDataError,
)


class FakeCtx(TopicDataContext):
    def __init__(self, rows=None, fail_sql=""):
        super().__init__("db_test", "测试库", "MySQL", "mysql")
        self._rows = rows if rows is not None else [{"faction": "红方", "cnt": 3}]
        self.executed = []
        self._fail_sql = fail_sql

    def index(self):
        return SchemaIndex("db_test", [
            TableSchema(
                dataset_id="d1", dataset_name="飞机表", table_name="aircraft",
                description="飞机基础表",
                fields=[
                    FieldSchema(name="id", data_type="int", comment="主键"),
                    FieldSchema(name="faction", data_type="varchar", comment="阵营", role="faction"),
                ],
            ),
            TableSchema(dataset_id="d2", dataset_name="打表", table_name="strike_event",
                        fields=[FieldSchema(name="id", data_type="int")]),
            TableSchema(
                dataset_id="d3", dataset_name="日度指标表", table_name="airpower_case_daily",
                description="日度汇总",
                fields=[
                    FieldSchema(name="faction", data_type="varchar", comment="阵营", role="faction"),
                    FieldSchema(name="base_name", data_type="varchar", comment="基地"),
                    FieldSchema(name="stat_date", data_type="varchar", comment="日期", role="time"),
                    FieldSchema(name="ready_rate", data_type="decimal", comment="战备完好率"),
                    FieldSchema(name="mission_success_rate", data_type="decimal", comment="任务完成率"),
                    FieldSchema(name="sorties", data_type="int", comment="出动架次"),
                    FieldSchema(name="losses", data_type="int", comment="战损"),
                    FieldSchema(name="radar_hours", data_type="decimal", comment="雷达保障时长"),
                    FieldSchema(name="fuel_days", data_type="decimal", comment="油料天数"),
                    FieldSchema(name="runway_status", data_type="varchar", comment="跑道状态"),
                ],
            ),
        ])

    def execute(self, sql, timeout=30):
        self.executed.append(sql)
        if self._fail_sql and self._fail_sql in sql:
            raise TopicDataError("执行查询失败：模拟数据库错误")
        if sql.lstrip().upper().startswith("SELECT *"):
            return [{"faction": "红方", "id": 1, "extra_col": "x", "FACTION": "ignored"}]
        if "FROM `aircraft`" in sql:
            # 模拟物理表列顺序与数据集字段结构不一致、且包含多余列
            return [{"FACTION": "红方", "extra_col": "x", "id": 1}]
        return list(self._rows)


class TopicBlockDetailTest(unittest.TestCase):
    def test_extract_sql_tables_single_join_cte_and_unregistered(self):
        index = FakeCtx().index()
        self.assertEqual(
            detail.extract_sql_tables("SELECT * FROM aircraft WHERE faction='红方'", index),
            ["aircraft"],
        )
        self.assertEqual(
            detail.extract_sql_tables(
                "SELECT a.id FROM aircraft a JOIN strike_event s ON a.mission_id = s.id", index
            ),
            ["aircraft", "strike_event"],
        )
        cte_sql = "WITH tmp AS (SELECT * FROM aircraft) SELECT * FROM tmp"
        self.assertEqual(detail.extract_sql_tables(cte_sql, index), ["aircraft"])
        self.assertEqual(
            detail.extract_sql_tables("SELECT * FROM aircraft\nSELECT * FROM unknown_tbl", index),
            ["aircraft", "unknown_tbl"],
        )

    def test_build_block_detail_returns_schema_and_preview(self):
        block = {
            "id": "blk_1", "type": "bar", "title": "红方飞机",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "sql": "SELECT * FROM aircraft",
            },
        }
        ctx = FakeCtx()
        with patch.object(detail, "resolve_context", return_value=ctx):
            data = detail.build_block_detail(block)
        self.assertEqual(data["sql"], "SELECT * FROM aircraft")
        self.assertEqual(len(data["tables"]), 1)
        page = data["tables"][0]
        self.assertEqual(page["tableName"], "aircraft")
        self.assertEqual(page["datasetName"], "飞机表")
        self.assertTrue(page["registered"])
        self.assertEqual(page["columns"][1]["name"], "faction")
        self.assertEqual(page["columns"][1]["role"], "faction")
        self.assertEqual(page["previewColumns"], ["id", "faction"])
        self.assertEqual(list(page["previewRows"][0].keys()), ["id", "faction"])
        self.assertEqual(page["previewRows"][0]["faction"], "红方")
        self.assertEqual(page["previewRows"][0]["id"], 1)
        preview_sql = ctx.executed[-1]
        self.assertIn("`id`, `faction`", preview_sql)

    def test_build_block_detail_returns_card_business_sql(self):
        business_sql = (
            "SELECT base_name AS 基地, ROUND(AVG(ready_rate) * 100, 2) AS 数值"
            " FROM airpower_case_daily GROUP BY base_name ORDER BY 数值 DESC"
        )
        block = {
            "id": "blk_2", "type": "bar", "title": "红方各基地战备完好率",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "params": {"side": "red", "dimension": "base"},
                "sql": business_sql,
            },
        }
        ctx = FakeCtx()
        with patch.object(detail, "resolve_context", return_value=ctx):
            data = detail.build_block_detail(block)
        self.assertEqual(data["sql"], business_sql)
        self.assertEqual(data["tables"][0]["tableName"], "airpower_case_daily")

    def test_custom_sql_card_detail_returns_own_sql(self):
        custom_sql = "SELECT faction, COUNT(*) AS cnt FROM aircraft GROUP BY faction"
        block = {
            "id": "blk_3", "type": "bar", "title": "自定义",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "custom", "sql": custom_sql,
            },
        }
        with patch.object(detail, "resolve_context", return_value=FakeCtx()):
            data = detail.build_block_detail(block)
        self.assertEqual(data["sql"], custom_sql)
        self.assertEqual(data["sqlSource"], "custom")

    def test_build_block_detail_rejects_old_snapshot(self):
        with self.assertRaises(TopicDataError):
            detail.build_block_detail({"id": "old", "type": "bar"})

    def test_save_custom_sql_rejects_invalid_sql(self):
        ctx = FakeCtx()
        block = {
            "id": "blk_1", "type": "bar", "title": "红方飞机",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "sql": "SELECT * FROM aircraft",
            },
        }
        with patch.object(detail, "resolve_context", return_value=ctx):
            updated, err = detail.save_custom_sql(block, "UPDATE aircraft SET faction='x'")
            self.assertIsNone(updated)
            self.assertIn("校验失败", err)
            updated, err = detail.save_custom_sql(block, "SELECT 1; SELECT 2")
            self.assertIsNone(updated)
            self.assertIn("单条", err)
            updated, err = detail.save_custom_sql(block, "   ")
            self.assertIsNone(updated)
            self.assertIn("不能为空", err)
        self.assertEqual(ctx.executed, [])

    def test_save_custom_sql_updates_block_and_preserves_layout(self):
        ctx = FakeCtx(rows=[{"faction": "红方", "cnt": 3}])
        layout = {"x": 0, "y": 2, "w": 6, "h": 8}
        block = {
            "id": "blk_1", "type": "bar", "title": "红方飞机数量", "layout": layout,
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated",
                "params": {"side": "red", "dimension": "base"},
                "question": "红方飞机数量", "sql": "SELECT * FROM aircraft",
            },
        }
        new_sql = "SELECT faction, COUNT(*) AS cnt FROM aircraft GROUP BY faction"
        with patch.object(detail, "resolve_context", return_value=ctx):
            updated, err = detail.save_custom_sql(block, new_sql)
        self.assertEqual(err, "")
        self.assertIsNotNone(updated)
        qs = updated["querySpec"]
        self.assertEqual(qs["sqlSource"], "custom")
        self.assertEqual(qs["sql"], new_sql)
        self.assertEqual(qs["tables"], ["aircraft"])
        self.assertTrue(qs["sqlEditedAt"])
        self.assertEqual(qs["question"], "红方飞机数量")
        self.assertEqual(updated["title"], "红方飞机数量")
        self.assertEqual(updated["layout"], layout)
        self.assertEqual(updated["rows"][0]["faction"], "红方")
        self.assertIn("自定义 SQL", updated["source"])
        self.assertTrue(updated["dataHash"])

    def test_save_custom_sql_summary_keeps_type_and_rebuilds_text(self):
        """文字总结卡片保存自定义 SQL：保持 summary 类型并按新结果重建正文。"""
        ctx = FakeCtx(rows=[{"faction": "红方", "cnt": 3}, {"faction": "蓝方", "cnt": 2}])
        block = {
            "id": "blk_sum", "type": "summary", "template": "summary",
            "title": "红蓝双方数量文字总结", "text": "旧总结文字",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "question": "用文字总结双方数量",
                "params": {"side": "both"}, "sql": "SELECT * FROM aircraft",
                "resultMapping": {"template": "summary", "resultKind": "numeric"},
                "template": "summary",
            },
        }
        new_sql = "SELECT faction, COUNT(*) AS cnt FROM aircraft GROUP BY faction"
        with patch.object(detail, "resolve_context", return_value=ctx), \
                patch.object(detail, "generate_summary_text", return_value="红方3个，蓝方2个。") as mock_summary:
            updated, err = detail.save_custom_sql(block, new_sql)
        self.assertEqual(err, "")
        self.assertIsNotNone(updated)
        self.assertEqual("summary", updated["type"])
        self.assertEqual("summary", updated["template"])
        self.assertEqual("红方3个，蓝方2个。", updated["text"])
        self.assertEqual(2, len(updated["rows"]))
        self.assertEqual("summary", updated["querySpec"]["resultMapping"]["template"])
        mock_summary.assert_called_once()

    def test_save_custom_sql_bar_h_keeps_horizontal_type(self):
        """横向柱状图卡片保存自定义 SQL：仍保持 bar_h 类型。"""
        ctx = FakeCtx(rows=[{"faction": "红方", "cnt": 3}])
        block = {
            "id": "blk_bh", "type": "bar_h", "template": "bar_h",
            "title": "双方数量横向柱状图",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "question": "用横向柱状图展示双方数量",
                "params": {"side": "both"}, "sql": "SELECT * FROM aircraft",
                "resultMapping": {"template": "bar_h", "resultKind": "numeric"},
                "template": "bar_h",
            },
        }
        new_sql = "SELECT faction, COUNT(*) AS cnt FROM aircraft GROUP BY faction"
        with patch.object(detail, "resolve_context", return_value=ctx):
            updated, err = detail.save_custom_sql(block, new_sql)
        self.assertEqual(err, "")
        self.assertIsNotNone(updated)
        self.assertEqual("bar_h", updated["type"])
        self.assertEqual("bar_h", updated["template"])
        self.assertEqual("bar_h", updated["querySpec"]["resultMapping"]["template"])
        self.assertEqual("红方", updated["rows"][0]["faction"])

    def test_save_custom_sql_returns_db_error(self):
        ctx = FakeCtx(fail_sql="missing_col")
        block = {
            "id": "blk_1", "type": "bar", "title": "测试",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "sql": "SELECT * FROM aircraft",
            },
        }
        with patch.object(detail, "resolve_context", return_value=ctx):
            updated, err = detail.save_custom_sql(block, "SELECT missing_col FROM aircraft")
        self.assertIsNone(updated)
        self.assertIn("模拟数据库错误", err)

    def test_save_custom_sql_map_without_coords_degrades_to_table(self):
        ctx = FakeCtx(rows=[{"faction": "红方", "cnt": 3}])
        layer_qs = {
            "databaseId": "db_test", "databaseName": "测试库",
            "sqlSource": "generated", "sql": "SELECT dest_lng, dest_lat FROM aircraft",
            "question": "在地图上展示配送终点",
            "resultMapping": {
                "columns": [], "template": "map", "resultKind": "geo",
                "title": "地图", "geoFields": {"lng": "dest_lng", "lat": "dest_lat"},
            },
        }
        block = {
            "id": "blk_map", "type": "map", "template": "map", "title": "地图",
            "querySpec": layer_qs,
            "layers": [{
                "id": "lyr_1", "name": "图层1", "title": "地图",
                "querySpec": layer_qs, "geoPoints": [{"name": "旧点", "lng": 1, "lat": 2}],
                "routes": [], "areas": [], "circles": [],
            }],
            "geoPoints": [{"name": "旧点", "lng": 1, "lat": 2}],
        }
        with patch.object(detail, "resolve_context", return_value=ctx):
            updated, err = detail.save_custom_sql(block, "SELECT faction, cnt FROM aircraft")
        self.assertEqual(err, "")
        self.assertIsNotNone(updated)
        self.assertEqual(updated["type"], "table")
        self.assertEqual(updated["template"], "table")
        self.assertIn("未识别到可用的经纬度列", updated.get("hint", ""))
        self.assertNotIn("layers", updated)

    def test_build_block_detail_selects_map_layer(self):
        layer1_qs = {
            "databaseId": "db_test", "databaseName": "测试库",
            "sqlSource": "generated", "sql": "SELECT * FROM aircraft", "tables": ["aircraft"],
        }
        layer2_qs = {
            "databaseId": "db_test", "databaseName": "测试库",
            "sqlSource": "generated", "sql": "SELECT * FROM strike_event", "tables": ["strike_event"],
        }
        block = {
            "id": "blk_map", "type": "map", "template": "map", "title": "地图",
            "querySpec": layer1_qs,
            "layers": [
                {"id": "lyr_1", "name": "图层1", "querySpec": layer1_qs, "geoPoints": []},
                {"id": "lyr_2", "name": "图层2", "querySpec": layer2_qs, "geoPoints": []},
            ],
        }
        ctx = FakeCtx()
        with patch.object(detail, "resolve_context", return_value=ctx):
            data = detail.build_block_detail(block, layer_id="lyr_2")
        self.assertEqual(data["selectedLayerId"], "lyr_2")
        self.assertEqual(len(data["layers"]), 2)
        self.assertEqual(data["sql"], "SELECT * FROM strike_event")
        self.assertEqual(data["tables"][0]["tableName"], "strike_event")

    def test_refresh_block_custom_executes_user_sql(self):
        ctx = FakeCtx(rows=[{"faction": "蓝方", "cnt": 5}])
        block = {
            "id": "blk_1", "type": "bar", "title": "红方飞机数量",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "custom",
                "sql": "SELECT faction, COUNT(*) AS cnt FROM aircraft GROUP BY faction",
                "params": {"side": "red", "dimension": "base"},
                "resultMapping": {
                    "columns": ["faction", "cnt"], "xField": "faction", "yField": "cnt",
                    "unit": "", "template": "bar", "resultKind": "numeric", "title": "红方飞机数量",
                },
            },
        }
        with patch.object(topic_refresh, "resolve_context", return_value=ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        out = res["block"]
        self.assertEqual(out["querySpec"]["sql"], block["querySpec"]["sql"])
        self.assertEqual(out["rows"][0]["faction"], "蓝方")
        self.assertEqual(out["title"], "红方飞机数量")


if __name__ == "__main__":
    unittest.main()
