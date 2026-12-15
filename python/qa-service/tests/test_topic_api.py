"""专题定制接口规则与生成编排单元测试。

文件定位：qa-service 测试文件，覆盖 topic_api 的规则解析、模板选择与生成链路兜底。
作用：验证无数据源提示、派生指标强制走 SQL 生成器、生成 SQL 板块结构正确，
      且专题代码不依赖 CSV 数据。
"""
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

    def test_card_title_uses_original_question_not_ai_normalized(self):
        rows = [{"品类": "a", "订单数量": 1}, {"品类": "b", "订单数量": 2}]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        router_intent = make_intent(
            tool="topic_sql_query", template_hint="pie",
            normalized_question="统计各订单品类的订单数量，用饼图展示各品类占比（按订单数从高到低取前10个品类）",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 品类, 订单数量 FROM orders GROUP BY 品类", "error": ""}):
            block, _ = topic_api._generate(
                "展示订单品类的饼图", database_id="db_test", database_name="测试库",
            )
        self.assertEqual(block["title"], "展示订单品类的饼图")
        self.assertEqual(
            block["querySpec"]["question"],
            "统计各订单品类的订单数量，用饼图展示各品类占比（按订单数从高到低取前10个品类）",
        )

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

    def test_no_preset_card_logic_remains(self):
        source = open(topic_api.__file__, encoding="utf-8").read()
        for forbidden in ("topic_sql_builders", "build_preset_query", "topic_metric_query", "_build_preset_block"):
            self.assertNotIn(forbidden, source)
        self.assertFalse(hasattr(topic_api, "_build_preset_block"))


if __name__ == "__main__":
    unittest.main()
