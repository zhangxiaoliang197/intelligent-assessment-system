"""专题定制接口规则与生成编排单元测试。

文件定位：qa-service 测试文件，覆盖 topic_api 的规则解析、模板选择与生成链路兜底。
作用：验证无数据源提示、派生指标强制走 SQL 生成器、生成 SQL 板块结构正确，
      且专题代码不依赖 CSV 数据。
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

import topic_api  # noqa: E402
from topic_datasource import TopicDataContext  # noqa: E402
from topic_intent_router import TopicIntent  # noqa: E402
from agents.router_core import RouterPlanningError  # noqa: E402


class FakeCtx(TopicDataContext):
    def __init__(self):
        super().__init__("db_test", "测试库", "MySQL", "mysql")

    def index(self):
        class _Index:
            def version(self):
                return "v1"
        return _Index()

    def execute(self, sql, timeout=30):
        return [{"median_ready_rate": 82.5}]


def make_intent(**overrides) -> TopicIntent:
    """构造测试用的路由意图，未指定字段使用默认值。"""
    params = {
        "intent_type": "new_block",
        "tool": "topic_sql_query",
        "side": "red",
        "dimension": "base",
        "normalized_question": "",
    }
    params.update(overrides)
    return TopicIntent(**params)


class TopicApiTest(unittest.TestCase):
    def test_no_database_still_goes_through_router(self):
        clarify = make_intent(
            tool="topic_clarify", intent_type="clarify",
            reason="内部判断：未选择数据源",
            reply="还没有选择数据源，请先在页面顶部选择可用数据源再提问。",
        )
        with patch.object(topic_api, "route_topic_intent", return_value=clarify) as mock_route:
            block, intent = topic_api._generate("红方各基地战备完好率")
        self.assertEqual(mock_route.call_count, 1)
        self.assertEqual(mock_route.call_args.kwargs.get("database_id"), "")
        self.assertEqual(block["type"], "text")
        self.assertEqual(block["text"], clarify.reply)
        self.assertNotIn("内部判断", block["text"])
        self.assertEqual(intent["intentType"], "clarify")
        self.assertEqual(intent["routePlan"]["source"], "router")

    def test_new_block_always_generates_sql(self):
        sql_intent = make_intent(
            tool="topic_sql_query", normalized_question="红方各基地战备完好率",
        )
        with patch.object(topic_api, "resolve_context", return_value=FakeCtx()), \
                patch.object(topic_api, "route_topic_intent", return_value=sql_intent) as mock_route, \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT base_name, AVG(ready_rate) AS v FROM t GROUP BY base_name", "error": ""}) as mock_gen:
            block, intent = topic_api._generate(
                "红方各基地战备完好率", database_id="db_test", database_name="测试库", session_id="s1",
            )
        self.assertEqual(mock_route.call_count, 1)
        self.assertEqual(mock_gen.call_count, 1)
        self.assertEqual(block["querySpec"]["sqlSource"], "generated")
        self.assertNotIn("builderKey", block["querySpec"])
        self.assertEqual(intent["routePlan"]["source"], "router")

    def test_chat_question_still_goes_through_router(self):
        direct = make_intent(
            tool="topic_direct_answer", intent_type="direct_answer",
            reason="用户本轮仅为寒暄问候，应直接回复",
            reply="你好！我是专题定制助手，可以帮你用对话生成可视化分析板块。",
        )
        with patch.object(topic_api, "route_topic_intent", return_value=direct) as mock_route:
            block, intent = topic_api._generate("你好")
        self.assertEqual(mock_route.call_count, 1)
        self.assertEqual(block["type"], "text")
        self.assertEqual(block["text"], direct.reply)
        self.assertNotIn(direct.reason, block["text"])
        self.assertEqual(intent["intentType"], "direct_answer")
        self.assertEqual(intent["routePlan"]["source"], "router")

    def test_direct_answer_without_reply_uses_default_text(self):
        direct = make_intent(
            tool="topic_direct_answer", intent_type="direct_answer",
            reason="内部判断理由不展示",
        )
        with patch.object(topic_api, "route_topic_intent", return_value=direct):
            block, _ = topic_api._generate("你好")
        self.assertIn("专题定制助手", block["text"])
        self.assertNotIn("内部判断理由", block["text"])

    def test_router_failure_returns_failure_block_without_query(self):
        with patch.object(topic_api, "resolve_context", return_value=FakeCtx()), \
                patch.object(topic_api, "route_topic_intent", side_effect=RouterPlanningError("未配置可用大模型")), \
                patch.object(topic_api, "generate_sql") as mock_gen:
            block, intent = topic_api._generate(
                "红方各基地战备完好率", database_id="db_test", database_name="测试库",
            )
        self.assertEqual(block["type"], "text")
        self.assertIn("意图识别失败", block["title"])
        self.assertEqual(intent["intentType"], "router_failed")
        self.assertTrue(intent["routePlan"]["failed"])
        mock_gen.assert_not_called()

    def test_data_source_unavailable_still_goes_through_router(self):
        clarify = make_intent(
            tool="topic_clarify", intent_type="clarify", reason="请补充问题信息",
        )
        with patch.object(topic_api, "resolve_context", side_effect=topic_api.TopicDataError("数据源不存在")), \
                patch.object(topic_api, "route_topic_intent", return_value=clarify) as mock_route:
            block, intent = topic_api._generate(
                "红方各基地战备完好率", database_id="db_missing", database_name="不存在",
            )
        self.assertEqual(mock_route.call_count, 1)
        self.assertEqual(mock_route.call_args.kwargs.get("database_id"), "db_missing")
        self.assertEqual(intent["intentType"], "clarify")

    def test_helper_rules(self):
        self.assertEqual(topic_api._detect_side_explicit("红方各基地"), "red")
        self.assertEqual(topic_api._detect_side_explicit("红蓝双方对比"), "both")
        self.assertIsNone(topic_api._detect_side_explicit("各基地完好率"))
        self.assertEqual(topic_api._top_n("前三个是什么"), 3)
        self.assertEqual(topic_api._top_n("前 5 名"), 5)

    def test_card_title_uses_router_display_title(self):
        rows = [{"品类": "a", "订单数量": 1}, {"品类": "b", "订单数量": 2}]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        router_intent = make_intent(
            tool="topic_sql_query", template_hint="pie",
            display_title="商品品类前10种占比饼图",
            normalized_question="统计各订单品类的订单数量，用饼图展示各品类占比（按订单数从高到低取前10个品类）",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 品类, 订单数量 FROM orders GROUP BY 品类", "error": ""}):
            block, _ = topic_api._generate(
                "商品前是种品类的占比饼图", database_id="db_test", database_name="测试库",
            )
        self.assertEqual(block["title"], "商品品类前10种占比饼图")
        self.assertEqual(block["query"], "商品前是种品类的占比饼图")
        self.assertEqual(
            block["querySpec"]["question"],
            "统计各订单品类的订单数量，用饼图展示各品类占比（按订单数从高到低取前10个品类）",
        )

    def test_card_title_falls_back_to_normalized_question_without_display_title(self):
        rows = [{"品类": "a", "订单数量": 1}, {"品类": "b", "订单数量": 2}]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        normalized = "按商品品类统计占比，展示前10个品类的占比饼图"
        router_intent = make_intent(
            tool="topic_sql_query", template_hint="pie",
            display_title="",
            normalized_question=normalized,
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 品类, 数量 FROM orders GROUP BY 品类", "error": ""}):
            block, _ = topic_api._generate(
                "商品前是种品类的占比饼图", database_id="db_test", database_name="测试库",
            )
        self.assertEqual(block["title"], topic_api._make_result_title(normalized))
        self.assertNotEqual(block["title"], "商品前是种品类的占比饼图")

    def test_result_title_not_cut_mid_parenthesis(self):
        question = "统计各订单品类的订单数量，用饼图展示各品类占比（按订单数从高到低取前10个品类）"
        result = topic_api._infer_generated_result(
            [{"品类": "a", "订单数量": 1}, {"品类": "b", "订单数量": 2}], "pie", question,
        )
        self.assertEqual(result["title"], "统计各订单品类的订单数量，用饼图展示各品类占比")
        self.assertFalse(result["title"].endswith("（"))
        # 超长无标点问题时按自然断句或补省略号，不出现半个括号
        very_long = "请帮我统计最近一年内所有区域的订单数量和销售额并且按订单数量从高到低进行排序然后输出详细明细结果"
        title = topic_api._make_result_title(very_long)
        self.assertLessEqual(len(title), 41)
        self.assertNotIn("（", title)

    def test_infer_result_detects_geo_points(self):
        result = topic_api._infer_generated_result(
            [{"ship_name": "舰A", "lng": 120.1, "lat": 30.2, "status": "正常"}],
            None,
            "红方舰船分布",
        )
        self.assertEqual(result["result_kind"], "geo")
        self.assertEqual(result["forced_template"], "map")
        self.assertEqual(result["geo_points"][0]["name"], "舰A")
        self.assertEqual(result["geo_points"][0]["lng"], 120.1)

    def test_choose_template_validation(self):
        result = {"rows": [{"a": 1}, {"a": 2}], "result_kind": "numeric",
                  "forced_template": "bar", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(result, "pie", "type"), "pie")
        result["rows"] = result["rows"] + [{"a": 3}] * 70
        # 用户显式要求饼图时不被擅自降级
        self.assertEqual(topic_api._choose_template(result, "pie", "type"), "pie")
        # 自动推断的饼图分类过多时仍降级为柱状图
        auto_pie = {"rows": result["rows"], "result_kind": "numeric",
                    "forced_template": "pie", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(auto_pie, None, "type"), "bar")
        single = {"rows": [{"a": 1}], "result_kind": "numeric",
                  "forced_template": "metric", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(single, None, "type"), "metric")

    def test_explicit_pie_block_stays_pie_after_refresh(self):
        rows = [{"品类": f"品类{i}", "订单数量": 100 - i} for i in range(1, 21)]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        intent = make_intent(tool="topic_sql_query", template_hint="pie",
                             normalized_question="展示订单品类的饼图")
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 品类, 订单数量 FROM orders GROUP BY 品类", "error": ""}):
            block, _ = topic_api._generate(
                "展示订单品类的饼图", database_id="db_test", database_name="测试库",
            )
            self.assertIsNotNone(block)
        self.assertEqual(block["type"], "pie")
        self.assertEqual(block["querySpec"]["resultMapping"]["template"], "pie")
        # 模拟自动刷新：类型应保持饼图不变成柱状图
        import topic_refresh
        with patch.object(topic_refresh, "resolve_context", return_value=fake_ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["block"]["type"], "pie")
        self.assertEqual(res["block"]["template"], "pie")

    def test_generated_sql_block_structure(self):
        fake_ctx = FakeCtx()
        with patch.object(topic_api, "generate_sql", return_value={"ok": True, "sql": "SELECT 1", "error": ""}):
            block, err = topic_api._generate_via_sql(
                question="红方战备完好率中位数",
                ctx=fake_ctx,
                query="红方战备完好率中位数",
                intent={"intentType": "new_block"},
                params={"side": "red", "dimension": "base"},
                explicit_template=None,
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertTrue(block is not None, err)
        qs = block["querySpec"]
        self.assertEqual(qs["sqlSource"], "generated")
        self.assertEqual(qs["sql"], "SELECT 1")
        self.assertEqual(qs["databaseId"], "db_test")
        self.assertIn("生成 SQL", block["source"])
        self.assertTrue(block.get("dataHash"))

    def test_text_block_not_dashboard_and_reply_uses_text(self):
        text_block = {"id": "b1", "type": "text", "title": "专题定制助手", "text": "你好！有什么可以帮你？"}
        chart_block = {"id": "b2", "type": "bar", "title": "红方各基地战备完好率"}
        self.assertFalse(topic_api._is_dashboard_block(text_block))
        self.assertTrue(topic_api._is_dashboard_block(chart_block))
        self.assertEqual(topic_api._assistant_reply(text_block), "你好！有什么可以帮你？")
        self.assertEqual(topic_api._assistant_reply(chart_block), "红方各基地战备完好率")

    def test_query_spec_override_clears_hash(self):
        block = {
            "id": "b1", "type": "bar", "dataHash": "oldhash",
            "querySpec": {"sql": "SELECT old", "sqlSource": "prebuilt"},
        }
        specs = {
            "b1": {
                "querySpec": {"sql": "SELECT new", "sqlSource": "custom"},
                "refreshedAt": "2026-12-15T10:00:00",
            }
        }
        merged = topic_api._apply_query_override(block, specs)
        self.assertEqual(merged["querySpec"]["sql"], "SELECT new")
        self.assertEqual(merged["querySpec"]["sqlSource"], "custom")
        self.assertEqual(merged["dataHash"], "")
        unchanged = topic_api._apply_query_override(block, {})
        self.assertEqual(unchanged["querySpec"]["sql"], "SELECT old")

    def test_layout_normalize_and_apply(self):
        normalized = topic_api._normalize_layout_map({
            "b1": {"x": 20, "y": -2, "w": 20, "h": 30},
            "b2": "bad",
            "b3": {"x": "2", "y": "3", "w": 6, "h": 8},
        })
        self.assertEqual(normalized["b1"], {"x": 0, "y": 0, "w": 12, "h": 16})
        self.assertNotIn("b2", normalized)
        self.assertEqual(normalized["b3"], {"x": 2, "y": 3, "w": 6, "h": 8})
        block = topic_api._apply_layout({"id": "b3", "type": "bar"}, normalized)
        self.assertEqual(block["layout"], {"x": 2, "y": 3, "w": 6, "h": 8})
        untouched = topic_api._apply_layout({"id": "b9", "type": "bar"}, normalized)
        self.assertNotIn("layout", untouched)

    def test_topic_api_has_no_csv_fallback(self):
        source = open(topic_api.__file__, encoding="utf-8").read()
        self.assertNotIn("_load_csv", source)
        self.assertNotIn(".csv", source)
        self.assertNotIn("dynamic_indicators", source)

    def test_validate_template_map_degrades_to_table(self):
        from topic_result_infer import validate_template
        result = {"rows": [{"a": 1}], "result_kind": "numeric", "geo_points": [], "geo_routes": []}
        self.assertEqual(validate_template("map", result), "table")

    def test_geo_detection_rejects_text_meaning_column(self):
        from topic_result_infer import detect_geo_columns
        lng, lat = detect_geo_columns(
            ["note", "dest_lng", "dest_lat"],
            column_meanings={"note": "经度纬度说明", "dest_lng": "终点经度", "dest_lat": "终点纬度"},
            column_types={"note": "varchar", "dest_lng": "decimal", "dest_lat": "decimal"},
            question="展示配送终点坐标",
        )
        self.assertEqual((lng, lat), ("dest_lng", "dest_lat"))

    def test_geo_pair_scoring_matches_non_fixed_vocab(self):
        from topic_result_infer import detect_geo_columns
        columns = ["warehouse_lng", "warehouse_lat", "store_lng", "store_lat"]
        meanings = {
            "warehouse_lng": "仓库经度", "warehouse_lat": "仓库纬度",
            "store_lng": "门店经度", "store_lat": "门店纬度",
        }
        lng, lat = detect_geo_columns(
            columns, column_meanings=meanings, question="展示客户下单门店的位置分布",
        )
        self.assertEqual((lng, lat), ("store_lng", "store_lat"))

    def test_build_param_context_uses_roles(self):
        from topic_datasource import FieldSchema, SchemaIndex, TableSchema

        class RoleCtx(TopicDataContext):
            def __init__(self, fields, with_tables=True):
                super().__init__("db", "库", "MySQL", "mysql")
                if with_tables:
                    self._index = SchemaIndex("db", [TableSchema("d", "表", "t", fields=fields)])
                else:
                    self._index = SchemaIndex("db", [])

            def index(self):
                return self._index

        no_role = RoleCtx([FieldSchema(name="city", data_type="varchar")])
        text = topic_api._build_param_context(no_role, {"side": "red", "dimension": "date", "topN": 5, "order": "desc"})
        self.assertNotIn("阵营筛选", text)
        self.assertNotIn("分组维度", text)
        self.assertIn("前 5 条", text)
        role_ctx = RoleCtx([
            FieldSchema(name="faction", role="faction"),
            FieldSchema(name="stat_date", role="time"),
        ])
        text2 = topic_api._build_param_context(role_ctx, {"side": "blue", "dimension": "date"})
        self.assertIn("阵营筛选", text2)
        self.assertIn("只保留蓝方", text2)
        self.assertIn("分组维度", text2)

    def test_load_conversation_folds_map_layers_and_snapshots(self):
        map_block = {
            "id": "blk_map", "type": "map", "template": "map", "title": "首个地图",
            "geoPoints": [{"name": "A", "lng": 1, "lat": 2}],
            "querySpec": {"databaseId": "db", "sql": "SELECT 1"}, "refreshedAt": "t1",
        }
        delta = topic_api.make_map_layer_delta(
            "blk_map",
            {
                "id": "lyr_2", "name": "第二层",
                "geoPoints": [{"name": "B", "lng": 3, "lat": 4}],
                "querySpec": {"databaseId": "db", "sql": "SELECT 2"}, "rowCount": 1,
            },
            "第二层",
        )
        messages = [
            {"role": "user", "content": "q1", "sequenceNum": 0},
            {"role": "assistant", "content": "a1", "sequenceNum": 1,
             "metadata": json.dumps({"block": map_block}, ensure_ascii=False)},
            {"role": "user", "content": "q2", "sequenceNum": 2},
            {"role": "assistant", "content": "a2", "sequenceNum": 3,
             "metadata": json.dumps({"block": delta}, ensure_ascii=False)},
        ]
        with patch.object(topic_api.chat_client, "get_session",
                          return_value={"success": True, "data": {"id": "c1", "title": "t", "extraData": ""}}), \
                patch.object(topic_api.chat_client, "get_messages",
                             return_value={"success": True, "data": messages}):
            conv = topic_api._load_conversation("c1")
        self.assertEqual(len(conv["blocks"]), 1)
        self.assertEqual(len(conv["blocks"][0]["layers"]), 2)
        self.assertEqual(len(conv["blocks"][0]["geoPoints"]), 2)

        snap = dict(map_block)
        snap["geoPoints"] = [{"name": "C", "lng": 5, "lat": 6}]
        session = {"id": "c1", "title": "t",
                   "extraData": json.dumps({"blockSnapshots": {"blk_map": snap}}, ensure_ascii=False)}
        with patch.object(topic_api.chat_client, "get_session",
                          return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_messages",
                             return_value={"success": True, "data": messages}):
            conv2 = topic_api._load_conversation("c1")
        self.assertEqual(len(conv2["blocks"]), 1)
        self.assertEqual(conv2["blocks"][0]["geoPoints"][0]["name"], "C")

    def test_ask_uses_atomic_batch_and_no_partial_write(self):
        from fastapi import HTTPException
        session = {"id": "c1", "title": "t", "extraData": json.dumps({"databaseId": "db", "databaseName": "库"})}
        text_block = {"id": "blk_t", "type": "text", "title": "助手", "text": "你好"}
        intent = {"intentType": "direct_answer"}
        ask = topic_api.AskRequest(query="你好")
        with patch.object(topic_api.chat_client, "get_session", return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_last_seq", return_value=-1), \
                patch.object(topic_api, "_load_memory_for_session") as mock_mem, \
                patch.object(topic_api, "_prepare_previous_block", return_value=(None, "")), \
                patch.object(topic_api, "_generate", return_value=(text_block, intent)), \
                patch.object(topic_api.chat_client, "add_message_batch",
                             return_value={"success": True, "data": {"messages": [{"sequenceNum": 1}]}}) as mock_batch, \
                patch.object(topic_api.chat_client, "add_message") as mock_single:
            mock_mem.return_value = topic_api.shared_memory.MemoryBundle()
            res = asyncio.run(topic_api.ask_in_conversation("c1", ask))
        self.assertTrue(res["success"])
        self.assertEqual(mock_batch.call_count, 1)
        mock_single.assert_not_called()
        sent = mock_batch.call_args.args[1]
        self.assertEqual([m["role"] for m in sent], ["user", "assistant"])

        with patch.object(topic_api.chat_client, "get_session", return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_last_seq", return_value=-1), \
                patch.object(topic_api, "_load_memory_for_session") as mock_mem2, \
                patch.object(topic_api, "_prepare_previous_block", return_value=(None, "")), \
                patch.object(topic_api, "_generate", return_value=(text_block, intent)), \
                patch.object(topic_api.chat_client, "add_message_batch",
                             return_value={"success": False, "message": "模拟事务失败"}) as mock_batch2, \
                patch.object(topic_api.chat_client, "add_message") as mock_single2:
            mock_mem2.return_value = topic_api.shared_memory.MemoryBundle()
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(topic_api.ask_in_conversation("c1", ask))
        self.assertEqual(cm.exception.status_code, 503)
        self.assertEqual(mock_batch2.call_count, 1)
        mock_single2.assert_not_called()

    def test_no_preset_card_logic_remains(self):
        source = open(topic_api.__file__, encoding="utf-8").read()
        for forbidden in ("topic_sql_builders", "build_preset_query", "topic_metric_query", "_build_preset_block"):
            self.assertNotIn(forbidden, source)
        self.assertFalse(hasattr(topic_api, "_build_preset_block"))

    def test_infer_result_detects_prefixed_geo_columns(self):
        rows = [
            {"dest_city": "圣保罗", "dest_lat": -23.55, "dest_lng": -46.63, "order_count": 10},
            {"dest_city": "里约", "dest_lat": -22.91, "dest_lng": -43.17, "order_count": 8},
        ]
        result = topic_api._infer_generated_result(rows, "map", "在地图上展示商品配送终点的坐标")
        self.assertEqual(result["result_kind"], "geo")
        self.assertEqual(result["forced_template"], "map")
        self.assertEqual(len(result["geo_points"]), 2)
        self.assertEqual(result["geo_points"][0]["name"], "圣保罗")
        self.assertEqual(result["geo_fields"], {"lng": "dest_lng", "lat": "dest_lat", "name": "dest_city"})

    def test_detect_geo_columns_prefers_annotation_role(self):
        from topic_result_infer import detect_geo_columns
        columns = ["origin_lng", "origin_lat", "dest_lng", "dest_lat"]
        # 无特征列名但注解角色标明经纬度时仍可识别
        lng, lat = detect_geo_columns(
            ["x_coord", "y_coord"],
            column_roles={"x_coord": "lng", "y_coord": "lat"},
        )
        self.assertEqual((lng, lat), ("x_coord", "y_coord"))
        # 多组经纬度：按问题中的终点语义选 dest 配对
        lng, lat = detect_geo_columns(
            columns,
            column_meanings={
                "origin_lng": "起点经度", "origin_lat": "起点纬度",
                "dest_lng": "终点经度", "dest_lat": "终点纬度",
            },
            question="在地图上展示商品配送终点的坐标",
        )
        self.assertEqual((lng, lat), ("dest_lng", "dest_lat"))

    def test_map_generation_retries_when_result_has_no_geo(self):
        rows_by_sql = {
            "SELECT city, count": [{"dest_city": "圣保罗", "order_count": 10}],
            "SELECT detail": [
                {"dest_city": "圣保罗", "dest_lat": -23.55, "dest_lng": -46.63},
                {"dest_city": "里约", "dest_lat": -22.91, "dest_lng": -43.17},
            ],
        }
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows_by_sql[sql]
        gen_results = [
            {"ok": True, "sql": "SELECT city, count", "error": ""},
            {"ok": True, "sql": "SELECT detail", "error": ""},
        ]
        with patch.object(topic_api, "generate_sql", side_effect=gen_results) as mock_gen:
            block, err = topic_api._generate_via_sql(
                question="在地图上展示商品配送终点的坐标",
                ctx=fake_ctx,
                query="在地图上展示商品配送终点的坐标",
                intent={"intentType": "new_block"},
                params={"side": "red", "dimension": "base"},
                explicit_template="map",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertIsNotNone(block, err)
        self.assertEqual(mock_gen.call_count, 2)
        self.assertIn("未能识别出经纬度列", mock_gen.call_args_list[1].kwargs.get("previous_note", ""))
        self.assertEqual(block["type"], "map")
        self.assertEqual(len(block["geoPoints"]), 2)
        self.assertEqual(block["querySpec"]["resultMapping"]["geoFields"]["lng"], "dest_lng")

    def test_map_generation_degrades_to_table_after_retry(self):
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [{"dest_city": "圣保罗", "order_count": 10}]
        with patch.object(topic_api, "generate_sql",
                          return_value={"ok": True, "sql": "SELECT city, count", "error": ""}) as mock_gen:
            block, err = topic_api._generate_via_sql(
                question="在地图上展示商品配送终点的坐标",
                ctx=fake_ctx,
                query="在地图上展示商品配送终点的坐标",
                intent={"intentType": "new_block"},
                params={"side": "red", "dimension": "base"},
                explicit_template="map",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertIsNotNone(block, err)
        self.assertEqual(mock_gen.call_count, 2)
        self.assertEqual(block["type"], "table")
        self.assertEqual(block["template"], "table")
        self.assertIn("未识别到可用的经纬度列", block.get("hint", ""))

    def test_router_template_hint_overrides_rule_keyword(self):
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [{"基地": "东湾", "数值": 80}, {"基地": "西湾", "数值": 60}]
        router_intent = make_intent(
            tool="topic_sql_query", template_hint="bar",
            normalized_question="统计各基地完好率并用柱状图展示",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 基地, 数值 FROM t", "error": ""}) as mock_gen:
            block, _ = topic_api._generate(
                "在地图上展示各基地完好率", database_id="db_test", database_name="测试库",
            )
        self.assertEqual(mock_gen.call_args.kwargs.get("chart_hint"), "bar")
        self.assertEqual(block["type"], "bar")


if __name__ == "__main__":
    unittest.main()
