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
from agents.session_context import project_topic_cards  # noqa: E402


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
        self.assertTrue(topic_api._detect_expandable("展示两类体系毁伤任务完成度，支持展开子类"))
        self.assertTrue(topic_api._detect_expandable("给第一个图加展开按钮"))
        self.assertFalse(topic_api._detect_expandable("展示两类体系毁伤任务完成度"))
        self.assertFalse(topic_api._detect_expandable("去掉第一个图的展开按钮"))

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
        # 卡片标题剔除可视化形式词，只保留分析主题
        self.assertEqual(block["title"], "商品品类前10种占比")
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
        self.assertEqual(result["title"], "统计各订单品类的订单数量，各品类占比")
        self.assertFalse(result["title"].endswith("（"))
        # 超长无标点问题时按自然断句或补省略号，不出现半个括号
        very_long = "请帮我统计最近一年内所有区域的订单数量和销售额并且按订单数量从高到低进行排序然后输出详细明细结果"
        title = topic_api._make_result_title(very_long)
        self.assertLessEqual(len(title), 41)
        self.assertNotIn("（", title)

    def test_result_title_strips_visualization_words(self):
        """卡片标题只表达分析主题，不包含柱形图/饼图/表格/地图等可视化形式词。"""
        self.assertEqual(
            topic_api._make_result_title("各体系毁伤任务完成度柱形图"),
            "各体系毁伤任务完成度",
        )
        self.assertEqual(
            topic_api._make_result_title("用横向柱状图展示红方各基地战备完好率"),
            "红方各基地战备完好率",
        )
        self.assertEqual(
            topic_api._make_result_title("红方各基地战备完好率的柱状图"),
            "红方各基地战备完好率",
        )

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
        result["rows"] = result["rows"] + [{"a": 3}] * 38
        # 显式饼图分类数未超过配置上限时保持饼图
        self.assertEqual(topic_api._choose_template(result, "pie", "type"), "pie")
        result["rows"] = result["rows"] + [{"a": 4}] * 20
        # 显式饼图分类数超过配置上限时降级为柱状图并带提示
        self.assertEqual(topic_api._choose_template(result, "pie", "type"), "bar")
        from topic_result_infer import choose_template_with_hint
        degraded_tpl, degraded_hint = choose_template_with_hint(result, "pie", "type")
        self.assertEqual(degraded_tpl, "bar")
        self.assertIn("分类过多", degraded_hint)
        # 自动推断的饼图分类过多时仍降级为柱状图
        auto_pie = {"rows": result["rows"], "result_kind": "numeric",
                    "forced_template": "pie", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(auto_pie, None, "type"), "bar")
        single = {"rows": [{"a": 1}], "result_kind": "numeric",
                  "forced_template": "metric", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(single, None, "type"), "metric")

    def test_choose_template_radar(self):
        """雷达模板选择：多维数值结果保持 radar，条件不满足时降级柱状图。"""
        rows = [
            {"机型": "歼击机", "机动性": 90, "火力": 80, "防护": 70},
            {"机型": "轰炸机", "机动性": 60, "火力": 95, "防护": 85},
        ]
        result = {"rows": rows, "result_kind": "numeric",
                  "forced_template": "bar", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(result, "radar", "type"), "radar")
        # 数值列不足 2 个时降级柱状图
        single_dim = {"rows": [{"机型": "歼击机", "机动性": 90}], "result_kind": "numeric",
                      "forced_template": "bar", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(single_dim, "radar", "type"), "bar")
        # 系列数（行数）超过上限时降级柱状图
        many_rows = {"rows": rows * 5, "result_kind": "numeric",
                     "forced_template": "bar", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(many_rows, "radar", "type"), "bar")

    def test_detect_template_hint_radar(self):
        """雷达关键词识别：雷达图/能力对比命中 radar 且不被柱状图关键词抢走。"""
        self.assertEqual(topic_api._detect_template_hint("用雷达图对比双方"), "radar")
        self.assertEqual(topic_api._detect_template_hint("各机型能力对比"), "radar")
        self.assertNotEqual(topic_api._detect_template_hint("雷达站分布情况"), "radar")

    def test_choose_template_summary(self):
        """文字总结：数值型与明细型结果均保持 summary，不被强制降级为表格。"""
        numeric = {"rows": [{"基地": "东湾", "完好率": 80}], "result_kind": "numeric",
                   "forced_template": "bar", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(numeric, "summary", "base"), "summary")
        list_result = {"rows": [{"基地": "东湾", "状态": "正常"}], "result_kind": "list",
                       "forced_template": "table", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(list_result, "summary", "base"), "summary")

    def test_detect_template_hint_summary(self):
        """文字总结关键词识别：文字总结/文字展示命中 summary。"""
        self.assertEqual(topic_api._detect_template_hint("用文字总结红蓝双方制空权对比"), "summary")
        self.assertEqual(topic_api._detect_template_hint("把各基地完好率用文字展示"), "summary")

    def test_generate_summary_block_with_text(self):
        """文字总结板块：照常取数、保留明细，并由总结器写入中性文字正文。"""
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [
            {"基地": "东湾", "完好率": 80},
            {"基地": "西湾", "完好率": 75},
        ]
        intent = make_intent(tool="topic_sql_query", template_hint="summary",
                             normalized_question="用文字总结各基地战备完好率")
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 基地, 完好率 FROM t", "error": ""}), \
                patch.object(topic_api, "generate_summary_text",
                             return_value="东湾完好率为80，西湾完好率为75。") as mock_summary:
            block, _ = topic_api._generate(
                "用文字总结各基地战备完好率", database_id="db_test", database_name="测试库",
            )
        self.assertEqual(block["type"], "summary")
        self.assertEqual(block["template"], "summary")
        self.assertEqual(block["text"], "东湾完好率为80，西湾完好率为75。")
        self.assertEqual(block["querySpec"]["resultMapping"]["template"], "summary")
        self.assertEqual(2, len(block["rows"]))
        mock_summary.assert_called_once()

    def test_choose_template_bar_h(self):
        """横向柱状图：显式指定 bar_h 时保持横向柱状图类型。"""
        result = {"rows": [{"基地": "东湾", "完好率": 80}], "result_kind": "numeric",
                  "forced_template": "bar", "geo_points": [], "geo_routes": []}
        self.assertEqual(topic_api._choose_template(result, "bar_h", "base"), "bar_h")

    def test_detect_template_hint_bar_h(self):
        """横向柱状图关键词识别：横向柱状图/条形图命中 bar_h，普通柱状图仍为 bar。"""
        self.assertEqual(topic_api._detect_template_hint("用横向柱状图展示红方各基地战备完好率"), "bar_h")
        self.assertEqual(topic_api._detect_template_hint("用条形图展示蓝方各基地完好率排名"), "bar_h")
        self.assertEqual(topic_api._detect_template_hint("展示红方各基地完好率柱状图"), "bar")

    def test_generate_bar_h_block_structure(self):
        """横向柱状图板块：保留明细数据与配置，resultMapping 模板为 bar_h。"""
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [
            {"基地": "东湾", "完好率": 80},
            {"基地": "西湾", "完好率": 75},
        ]
        intent = make_intent(tool="topic_sql_query", template_hint="bar_h",
                             normalized_question="用横向柱状图展示红方各基地战备完好率")
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 基地, 完好率 FROM t", "error": ""}):
            block, _ = topic_api._generate(
                "用横向柱状图展示红方各基地战备完好率", database_id="db_test", database_name="测试库",
            )
        self.assertEqual(block["type"], "bar_h")
        self.assertEqual(block["template"], "bar_h")
        self.assertEqual(block["querySpec"]["resultMapping"]["template"], "bar_h")
        self.assertEqual(2, len(block["rows"]))
        self.assertTrue(block.get("config", {}).get("xField"))

    def test_fallback_summary_describes_data_only(self):
        """确定性兜底文字：只陈述记录条数、字段与数值极值。"""
        from topic_summary import build_fallback_summary
        text = build_fallback_summary(
            "各基地战备完好率",
            [{"基地": "东湾", "完好率": 80}, {"基地": "西湾", "完好率": 75}],
            ["基地", "完好率"],
            "各基地战备完好率",
        )
        self.assertIn("2 条记录", text)
        self.assertIn("80", text)
        self.assertIn("75", text)

    def test_build_radar_data_mapping(self):
        """雷达数据推导：数值列作维度，每行作一个系列。"""
        from topic_result_infer import build_radar_data
        rows = [
            {"机型": "歼击机", "机动性": 90, "火力": 80},
            {"机型": "轰炸机", "机动性": 60, "火力": 95},
        ]
        indicators, series = build_radar_data(rows, list(rows[0].keys()))
        self.assertEqual(["机动性", "火力"], [item["name"] for item in indicators])
        self.assertEqual(2, len(series))
        self.assertEqual("歼击机", series[0]["name"])
        self.assertEqual([90, 80], series[0]["values"])
        # 每个维度按最大值补齐轴上限，避免多量纲雷达图坍缩
        self.assertEqual(["机动性", "火力"], [item["name"] for item in indicators])
        self.assertTrue(all(item.get("max", 0) >= 0 for item in indicators))

    def test_infer_prefers_rate_column_and_percent_unit(self):
        """问题问完成度/百分比时，主指标优先绑定率类列并标记百分比单位。"""
        rows = [
            {"体系": "社会体", "计划毁伤目标数": 112, "有效毁伤数量": 83, "完成度百分比": 74.11},
            {"体系": "军事体", "计划毁伤目标数": 565, "有效毁伤数量": 355, "完成度百分比": 62.83},
        ]
        result = topic_api._infer_generated_result(rows, "bar", "各体系毁伤任务完成度柱形图（百分比）")
        self.assertEqual("完成度百分比", result["y_field"])
        self.assertEqual("体系", result["x_field"])
        self.assertEqual("%", result["unit"])

    def test_infer_x_field_prefers_question_dimension_over_type_column(self):
        """结果同时含军种与部队时，分类轴应优先问题点名的部队列而非类型列。"""
        rows = [
            {"军种": "空军", "部队": "空军第一飞行师", "完成度百分比": 77.55},
            {"军种": "陆军", "部队": "陆军第三合成旅", "完成度百分比": 73.02},
        ]
        result = topic_api._infer_generated_result(
            rows, "bar", "各部队毁伤任务完成度柱形图，可按部队类型（陆军、空军、火箭军）筛选",
        )
        self.assertEqual("部队", result["x_field"])
        self.assertEqual("完成度百分比", result["y_field"])
        self.assertEqual("%", result["unit"])

    def test_interactive_filter_prefers_result_column_values(self):
        """路由筛选字段不准时，只要结果列取值与问题/候选值吻合，仍应命中正确维度并本地筛选。"""
        rows = [
            {"军种": "空军", "部队": "空军第一飞行师", "完成度百分比": 77.55},
            {"军种": "陆军", "部队": "陆军第三合成旅", "完成度百分比": 73.02},
            {"军种": "火箭军", "部队": "火箭军第一导弹旅", "完成度百分比": 64.66},
        ]
        params = {"filterInteractive": True, "filter": "部队类型", "filterOptions": ["UNIT_AF_01"]}
        result = topic_api._infer_interactive_filter(
            None, params, rows,
            question_text="各部队毁伤任务完成度柱形图，可按部队类型（陆军、空军、火箭军）筛选",
        )
        self.assertIsNotNone(result)
        self.assertEqual("军种", result["field"])
        self.assertTrue(result["localFilter"])
        self.assertEqual(["空军", "陆军", "火箭军"], [o["value"] for o in result["options"]])

    def test_build_radar_prefers_name_column(self):
        """雷达图分类轴优先名称列而非编号列。"""
        from topic_result_infer import build_radar_data
        rows = [
            {"region_id": "REG_01", "region_name": "第一作战区", "有效毁伤数量": 88, "有效毁伤记录数": 73},
            {"region_id": "REG_02", "region_name": "第二作战区", "有效毁伤数量": 75, "有效毁伤记录数": 63},
        ]
        indicators, series = build_radar_data(rows, list(rows[0].keys()))
        self.assertEqual("第一作战区", series[0]["name"])
        self.assertEqual(["有效毁伤数量", "有效毁伤记录数"], [item["name"] for item in indicators])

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

    def test_expandable_generation_writes_hierarchy_config(self):
        """用户要求展开且 SQL 返回父子两层结果时，卡片写入 expandable 配置并保留完整行。"""
        rows = [
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
            {"体系类型": "军事体", "体系子类": "军事类型2", "完成度百分比": 66.06, "__expand_level": 1},
        ]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        router_intent = make_intent(
            tool="topic_sql_query", template_hint="bar_h",
            expandable=True, expand_hint="体系子类",
            normalized_question="两类体系毁伤任务完成度横向柱形图，支持展开子类",
            display_title="两类体系毁伤任务完成度",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 体系类型, 体系子类, 完成度百分比, 0 AS __expand_level FROM t", "error": ""}) as mock_gen:
            block, _ = topic_api._generate(
                "两类体系毁伤任务完成度横向柱形图，支持展开子类",
                database_id="db_test", database_name="测试库",
            )
        self.assertIsNotNone(block)
        self.assertEqual(block["type"], "bar_h")
        qs = block["querySpec"]
        self.assertTrue(qs["expandable"]["enabled"])
        self.assertEqual(qs["expandable"]["parentField"], "体系类型")
        self.assertEqual(qs["expandable"]["childField"], "体系子类")
        self.assertEqual(qs["expandable"]["levelField"], "__expand_level")
        # 展示列不包含子级列与层级辅助列，完整父子行保留在 rows 中
        self.assertEqual(qs["resultMapping"]["columns"], ["体系类型", "完成度百分比"])
        self.assertEqual(len(block["rows"]), 4)
        self.assertEqual(qs["resultMapping"]["xField"], "体系类型")
        self.assertEqual(qs["resultMapping"]["yField"], "完成度百分比")
        self.assertTrue(mock_gen.call_args.kwargs.get("expandable"))

    def test_no_expandable_button_when_not_requested(self):
        """用户未要求展开时，即使 SQL 返回普通结果也不写入 expandable 配置。"""
        rows = [{"体系类型": "社会体", "完成度百分比": 74.11}, {"体系类型": "军事体", "完成度百分比": 62.83}]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        router_intent = make_intent(
            tool="topic_sql_query", template_hint="bar_h",
            normalized_question="两类体系毁伤任务完成度横向柱形图",
            display_title="两类体系毁伤任务完成度",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 体系类型, 完成度百分比 FROM t", "error": ""}) as mock_gen:
            block, _ = topic_api._generate(
                "展示两类体系毁伤任务完成度横向柱形图",
                database_id="db_test", database_name="测试库",
            )
        self.assertIsNotNone(block)
        self.assertNotIn("expandable", block["querySpec"])
        self.assertFalse(mock_gen.call_args.kwargs.get("expandable"))

    def test_invalid_hierarchy_falls_back_without_expand_button(self):
        """用户要求展开但结果缺少子级行时，重试用尽后降级普通卡片并提示未启用展开。"""
        rows = [
            {"体系类型": "社会体", "完成度百分比": 74.11, "__expand_level": 0},
            {"体系类型": "军事体", "完成度百分比": 62.83, "__expand_level": 0},
        ]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        router_intent = make_intent(
            tool="topic_sql_query", template_hint="bar_h",
            expandable=True, expand_hint="体系子类",
            normalized_question="两类体系毁伤任务完成度横向柱形图，支持展开子类",
            display_title="两类体系毁伤任务完成度",
        )
        with patch.object(topic_api.topic_config, "TOPIC_SQL_MAX_ATTEMPTS", 1), \
                patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 体系类型, 完成度百分比, 0 AS __expand_level FROM t", "error": ""}):
            block, _ = topic_api._generate(
                "两类体系毁伤任务完成度横向柱形图，支持展开子类",
                database_id="db_test", database_name="测试库",
            )
        self.assertIsNotNone(block)
        self.assertNotIn("expandable", block["querySpec"])
        self.assertIn("未启用展开", block.get("hint") or "")
        self.assertTrue(all("__expand_level" not in r for r in block.get("rows") or []))

    def test_revise_adds_expandable_to_existing_card(self):
        """对已有卡片说“加展开按钮”时重新生成层级 SQL 并保留原卡片 id。"""
        rows = [
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
        ]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows
        card = {
            "id": "blk_1", "type": "bar_h", "template": "bar_h",
            "title": "两类体系毁伤任务完成度",
            "querySpec": {
                "question": "两类体系毁伤任务完成度横向柱形图",
                "params": {"side": "", "dimension": "体系类型"},
                "sql": "SELECT 体系类型, 完成度百分比 FROM t",
            },
        }
        router_intent = make_intent(
            tool="topic_block_revise", intent_type="followup_block",
            block_id="blk_1", block_no=1,
            expandable=True, expand_hint="体系子类",
            normalized_question="两类体系毁伤任务完成度横向柱形图，支持展开子类",
            display_title="两类体系毁伤任务完成度",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 体系类型, 体系子类, 完成度百分比, 0 AS __expand_level FROM t", "error": ""}) as mock_gen:
            block, _ = topic_api._generate(
                "给第一个图加展开按钮",
                database_id="db_test", database_name="测试库",
                previous_block=card, previous_question="两类体系毁伤任务完成度横向柱形图",
                session_id="s1", conversation_blocks=[card],
            )
        self.assertIsNotNone(block)
        self.assertEqual(block["id"], "blk_1")
        self.assertTrue(block["querySpec"]["expandable"]["enabled"])
        self.assertTrue(mock_gen.call_args.kwargs.get("expandable"))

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
        # 阵营字段语义包含红蓝词时才使用红蓝描述
        role_ctx = RoleCtx([
            FieldSchema(name="faction", role="faction", comment="阵营（红方/蓝方）"),
            FieldSchema(name="stat_date", role="time"),
        ])
        text2 = topic_api._build_param_context(role_ctx, {"side": "blue", "dimension": "date"})
        self.assertIn("阵营筛选", text2)
        self.assertIn("只保留蓝方", text2)
        self.assertIn("分组维度", text2)
        # 非红蓝字段不硬套红蓝词，改为通用筛选条件描述
        generic_ctx = RoleCtx([
            FieldSchema(name="channel", role="faction", comment="销售渠道"),
            FieldSchema(name="stat_date", role="time"),
        ])
        text3 = topic_api._build_param_context(
            generic_ctx, {"side": "blue", "filter": "线上渠道", "dimension": "区域"},
        )
        self.assertNotIn("红方", text3)
        self.assertNotIn("蓝方", text3)
        self.assertIn("按字段 channel", text3)
        self.assertIn("线上渠道", text3)
        self.assertIn("按用户维度分组：区域", text3)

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
                patch.object(topic_api, "_load_conversation_context",
                             return_value={"blocks": [], "last_touched": "", "previous_block": None, "previous_question": ""}), \
                patch.object(topic_api, "_generate", return_value=(text_block, intent)), \
                patch.object(topic_api.chat_client, "add_message_batch",
                             return_value={"success": True, "data": {"messages": [{"sequenceNum": 1}]}}) as mock_batch, \
                patch.object(topic_api.chat_client, "add_message") as mock_single:
            mock_mem.return_value = topic_api.topic_memory.MemoryBundle()
            res = asyncio.run(topic_api.ask_in_conversation("c1", ask))
        self.assertTrue(res["success"])
        self.assertEqual(mock_batch.call_count, 1)
        mock_single.assert_not_called()
        sent = mock_batch.call_args.args[1]
        self.assertEqual([m["role"] for m in sent], ["user", "assistant"])

        with patch.object(topic_api.chat_client, "get_session", return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_last_seq", return_value=-1), \
                patch.object(topic_api, "_load_memory_for_session") as mock_mem2, \
                patch.object(topic_api, "_load_conversation_context",
                             return_value={"blocks": [], "last_touched": "", "previous_block": None, "previous_question": ""}), \
                patch.object(topic_api, "_generate", return_value=(text_block, intent)), \
                patch.object(topic_api.chat_client, "add_message_batch",
                             return_value={"success": False, "message": "模拟事务失败"}) as mock_batch2, \
                patch.object(topic_api.chat_client, "add_message") as mock_single2:
            mock_mem2.return_value = topic_api.topic_memory.MemoryBundle()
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
        import topic_config
        self.assertEqual(mock_gen.call_count, int(topic_config.TOPIC_SQL_MAX_ATTEMPTS))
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

    def test_revise_reuses_previous_block_id(self):
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [{"基地": "东湾", "数值": 80}, {"基地": "西湾", "数值": 60}]
        previous_block = {
            "id": "blk_prev",
            "type": "bar",
            "template": "bar",
            "title": "红方各基地战备完好率",
            "querySpec": {
                "question": "红方各基地战备完好率",
                "params": {"side": "red", "dimension": "base"},
                "sql": "SELECT base_name, AVG(ready_rate) FROM t GROUP BY base_name",
            },
        }
        # 路由模型即使编造了其他 blockId，也只能原地修订上一张卡片
        router_intent = make_intent(
            tool="topic_block_revise",
            intent_type="followup_block",
            template_hint="pie",
            block_id="blk_fake",
            normalized_question="红方各基地战备完好率饼图",
            display_title="红方各基地战备完好率",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 基地, 数值 FROM t", "error": ""}):
            block, intent = topic_api._generate(
                "换成饼图",
                database_id="db_test",
                database_name="测试库",
                previous_block=previous_block,
                previous_question="红方各基地战备完好率",
                session_id="s1",
            )
        self.assertEqual(block["id"], "blk_prev")
        self.assertEqual(block["type"], "pie")
        self.assertEqual(intent["intentType"], "followup_block")
        self.assertEqual(intent["targetBlockId"], "blk_prev")
        self.assertEqual(intent["inheritedFromBlockId"], "blk_prev")
        self.assertEqual(block["querySpec"]["sql"], "SELECT 基地, 数值 FROM t")

    def test_revise_failure_keeps_card_without_new_block(self):
        fake_ctx = FakeCtx()
        previous_block = {
            "id": "blk_prev",
            "type": "bar",
            "template": "bar",
            "title": "红方各基地战备完好率",
            "querySpec": {
                "question": "红方各基地战备完好率",
                "params": {"side": "red", "dimension": "base"},
                "sql": "SELECT 1",
            },
        }
        router_intent = make_intent(
            tool="topic_block_revise", intent_type="followup_block",
            normalized_question="红方各基地任务完成率",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql", return_value={"ok": False, "error": "模型不可用", "sql": ""}):
            block, intent = topic_api._generate(
                "改成任务完成率",
                database_id="db_test",
                database_name="测试库",
                previous_block=previous_block,
                previous_question="红方各基地战备完好率",
                session_id="s1",
            )
        self.assertEqual(block["type"], "text")
        self.assertEqual(intent["intentType"], "followup_failed")
        self.assertEqual(intent["targetBlockId"], "blk_prev")
        self.assertIn("原卡片保持不变", block["text"])

    def test_load_conversation_state_tracks_last_touched_card(self):
        block_a = {"id": "blk_a", "type": "bar", "title": "A"}
        block_b = {"id": "blk_b", "type": "bar", "title": "B"}
        revised_a = {"id": "blk_a", "type": "pie", "title": "A2"}
        messages = [
            {"role": "assistant", "content": "a", "sequenceNum": 1,
             "metadata": json.dumps({"block": block_a}, ensure_ascii=False)},
            {"role": "assistant", "content": "b", "sequenceNum": 2,
             "metadata": json.dumps({"block": block_b}, ensure_ascii=False)},
            {"role": "user", "content": "把A换成饼图", "sequenceNum": 3},
            {"role": "assistant", "content": "已更新", "sequenceNum": 4,
             "metadata": json.dumps({"block": revised_a}, ensure_ascii=False)},
        ]
        session = {"id": "c1", "title": "t", "extraData": ""}
        with patch.object(topic_api.chat_client, "get_session",
                          return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_messages",
                             return_value={"success": True, "data": messages}):
            conv, last_touched = topic_api._load_conversation_state("c1")
        self.assertEqual(len(conv["blocks"]), 2)
        self.assertEqual(next(b for b in conv["blocks"] if b["id"] == "blk_a")["type"], "pie")
        self.assertEqual(last_touched, "blk_a")

    def test_load_conversation_folds_map_layer_update_without_adding_layer(self):
        map_block = {
            "id": "blk_map", "type": "map", "template": "map", "title": "地图",
            "geoPoints": [{"name": "A", "lng": 1, "lat": 2}],
            "querySpec": {"sql": "SELECT 1"},
        }
        update_delta = topic_api.make_map_layer_update_delta(
            "blk_map", "lyr_1",
            {
                "id": "lyr_new", "name": "更新层",
                "geoPoints": [{"name": "B", "lng": 3, "lat": 4}],
                "querySpec": {"sql": "SELECT 2"}, "rowCount": 1,
            },
            "更新层",
        )
        messages = [
            {"role": "assistant", "content": "a1", "sequenceNum": 1,
             "metadata": json.dumps({"block": map_block}, ensure_ascii=False)},
            {"role": "assistant", "content": "a2", "sequenceNum": 2,
             "metadata": json.dumps({"block": update_delta}, ensure_ascii=False)},
        ]
        session = {"id": "c1", "title": "t", "extraData": ""}
        with patch.object(topic_api.chat_client, "get_session",
                          return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_messages",
                             return_value={"success": True, "data": messages}):
            conv, last_touched = topic_api._load_conversation_state("c1")
        self.assertEqual(last_touched, "blk_map")
        self.assertEqual(len(conv["blocks"]), 1)
        self.assertEqual(len(conv["blocks"][0]["layers"]), 1)
        self.assertEqual(conv["blocks"][0]["layers"][0]["geoPoints"][0]["name"], "B")

    def test_prepare_previous_block_uses_last_touched_not_tail(self):
        conv = {
            "blocks": [
                {"id": "blk_a", "type": "bar", "title": "A"},
                {"id": "blk_b", "type": "bar", "title": "B"},
            ],
            "messages": [{"role": "user", "content": "那饼图呢"}],
        }
        with patch.object(topic_api, "_load_conversation_state", return_value=(conv, "blk_a")):
            block, question = topic_api._prepare_previous_block("c1")
        self.assertEqual(block["id"], "blk_a")
        self.assertEqual(question, "那饼图呢")

    def test_clear_conv_block_overrides_removes_stale_snapshot_and_spec(self):
        extra = {
            "blockSnapshots": {"blk_1": {"id": "blk_1", "type": "bar"}, "blk_2": {"id": "blk_2"}},
            "blockQuerySpecs": {"blk_1": {"querySpec": {"sql": "SELECT old"}}, "blk_2": {"querySpec": {"sql": "SELECT 2"}}},
            "blockLayout": {"blk_1": {"x": 0, "y": 0, "w": 6, "h": 8}},
        }
        session = {"id": "c1", "title": "t", "extraData": json.dumps(extra, ensure_ascii=False)}
        updated = {}

        def fake_update_session(conv_id, extraData="", **kwargs):
            updated["extraData"] = extraData
            return {"success": True}

        with patch.object(topic_api.chat_client, "get_session",
                          return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "update_session", side_effect=fake_update_session):
            topic_api._clear_conv_block_overrides("c1", "blk_1")
        parsed = json.loads(updated["extraData"])
        self.assertNotIn("blk_1", parsed["blockSnapshots"])
        self.assertIn("blk_2", parsed["blockSnapshots"])
        self.assertNotIn("blk_1", parsed["blockQuerySpecs"])
        self.assertIn("blk_2", parsed["blockQuerySpecs"])
        # 布局保留，修订后卡片位置不变
        self.assertIn("blk_1", parsed["blockLayout"])

    def test_ask_revision_replaces_card_and_clears_old_overrides(self):
        session = {"id": "c1", "title": "t", "extraData": ""}
        prev_block = {
            "id": "blk_prev", "type": "bar", "template": "bar", "title": "旧标题",
            "querySpec": {"question": "红方各基地战备完好率", "params": {"side": "red"}},
        }
        new_block = {
            "id": "blk_prev", "type": "pie", "template": "pie", "title": "新标题",
            "querySpec": {"question": "红方各基地战备完好率", "params": {"side": "red"}},
        }
        intent = {"intentType": "followup_block", "targetBlockId": "blk_prev", "inheritedFromBlockId": "blk_prev"}
        with patch.object(topic_api.chat_client, "get_session", return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_last_seq", return_value=1), \
                patch.object(topic_api, "_load_memory_for_session"), \
                patch.object(topic_api, "_load_conversation_context", return_value={
                    "blocks": [prev_block], "last_touched": "blk_prev",
                    "previous_block": prev_block, "previous_question": "红方各基地战备完好率",
                }), \
                patch.object(topic_api, "_generate", return_value=(new_block, intent)), \
                patch.object(topic_api, "_clear_conv_block_overrides") as mock_clear, \
                patch.object(topic_api, "_save_conv_snapshots") as mock_snap, \
                patch.object(topic_api.chat_client, "add_message_batch",
                             return_value={"success": True, "data": {"messages": [{"sequenceNum": 3}]}}):
            topic_api._load_memory_for_session.return_value = topic_api.topic_memory.MemoryBundle()
            res = asyncio.run(topic_api.ask_in_conversation("c1", topic_api.AskRequest(query="换成饼图")))
        self.assertEqual(res["block"]["id"], "blk_prev")
        self.assertEqual(res["block"]["type"], "pie")
        self.assertEqual(res["reply"], "已更新卡片：新标题")
        mock_clear.assert_called_once_with("c1", "blk_prev")
        mock_snap.assert_not_called()

    def test_ask_map_revision_updates_target_layer(self):
        session = {"id": "c1", "title": "t", "extraData": ""}
        prev_map = {
            "id": "blk_map", "type": "map", "template": "map", "title": "地图",
            "layers": [{
                "id": "lyr_a", "name": "首层", "query": "红方船只分布",
                "geoPoints": [{"name": "A", "lng": 1, "lat": 2}],
                "querySpec": {"question": "红方船只分布"},
            }],
        }
        new_map = {
            "id": "blk_map", "type": "map", "template": "map", "title": "红方船只分布",
            "geoPoints": [{"name": "B", "lng": 3, "lat": 4}],
            "querySpec": {"question": "红方船只分布"},
        }
        intent = {"intentType": "followup_block", "targetBlockId": "blk_map", "inheritedFromBlockId": "blk_map"}
        with patch.object(topic_api.chat_client, "get_session", return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_last_seq", return_value=1), \
                patch.object(topic_api, "_load_memory_for_session"), \
                patch.object(topic_api, "_load_conversation_context", return_value={
                    "blocks": [prev_map], "last_touched": "blk_map",
                    "previous_block": prev_map, "previous_question": "红方船只分布",
                }), \
                patch.object(topic_api, "_generate", return_value=(new_map, intent)), \
                patch.object(topic_api, "_clear_conv_block_overrides") as mock_clear, \
                patch.object(topic_api, "_save_conv_snapshots") as mock_snap, \
                patch.object(topic_api.chat_client, "add_message_batch",
                             return_value={"success": True, "data": {"messages": [{"sequenceNum": 3}]}}):
            topic_api._load_memory_for_session.return_value = topic_api.topic_memory.MemoryBundle()
            res = asyncio.run(topic_api.ask_in_conversation("c1", topic_api.AskRequest(query="只看红方")))
        self.assertEqual(res["block"]["id"], "blk_map")
        self.assertEqual(len(res["block"]["layers"]), 1)
        self.assertEqual(res["block"]["layers"][0]["geoPoints"][0]["name"], "B")
        self.assertEqual(res["block"]["layers"][0]["id"], "lyr_a")
        self.assertIn("已更新地图图层", res["reply"])
        mock_clear.assert_called_once_with("c1", "blk_map")
        mock_snap.assert_called_once()

    def test_project_topic_cards_excludes_map_block_from_numbering(self):
        blocks = [
            {"id": "blk_chart", "type": "bar", "template": "bar", "title": "图表",
             "querySpec": {"question": "各区域数量"}},
            {"id": "blk_map", "type": "map", "template": "map", "title": "地图图层集合",
             "querySpec": {"question": "基地位置"}},
            {"id": "blk_table", "type": "table", "template": "table", "title": "明细",
             "querySpec": {"question": "明细列表"}},
        ]
        cards = project_topic_cards(blocks)
        self.assertEqual([c["no"] for c in cards], [1, 2])
        self.assertEqual([c["blockId"] for c in cards], ["blk_chart", "blk_table"])

    def test_parse_map_layer_no_and_card_no_do_not_conflict(self):
        self.assertEqual(topic_api._parse_map_layer_no("修改地图第2个图层，只看蓝方"), 2)
        self.assertEqual(topic_api._parse_map_layer_no("图2改成只看红方"), None)
        self.assertIsNone(topic_api._parse_target_block_no("修改地图第2个图层，只看蓝方"))
        self.assertEqual(topic_api._parse_target_block_no("修改第2张卡片"), 2)

    def test_generate_map_layer_revision_uses_target_layer_as_baseline(self):
        map_block = {
            "id": "blk_map", "type": "map", "template": "map", "title": "地图",
            "layers": [
                {
                    "id": "lyr_a", "name": "第一图层", "query": "红方基地位置",
                    "querySpec": {"question": "红方基地位置", "sql": "SELECT 1"},
                    "geoPoints": [{"name": "A", "lng": 1, "lat": 2}],
                },
                {
                    "id": "lyr_b", "name": "第二图层", "query": "蓝方舰船分布",
                    "querySpec": {"question": "蓝方舰船分布", "sql": "SELECT 2"},
                    "geoPoints": [{"name": "B", "lng": 3, "lat": 4}],
                },
            ],
        }
        revise_intent = make_intent(
            tool="topic_block_revise", intent_type="followup_block",
            block_id="blk_map", layer_id="lyr_a", normalized_question="红方基地位置只看红方",
        )
        captured: dict = {}

        def fake_revise(**kwargs):
            captured["target_block"] = kwargs["target_block"]
            return {
                "id": kwargs["target_block"]["id"], "type": "map", "template": "map",
                "title": "蓝方舰船分布", "querySpec": {"question": "蓝方舰船分布"},
                "geoPoints": [{"name": "B2", "lng": 5, "lat": 6}],
                "intent": {"intentType": "followup_block"},
            }, ""

        with patch.object(topic_api, "resolve_context", return_value=FakeCtx()), \
                patch.object(topic_api, "route_topic_intent", return_value=revise_intent) as mock_route, \
                patch.object(topic_api, "_revise_target_block", side_effect=fake_revise):
            block, intent = topic_api._generate(
                "修改地图第2个图层，只看蓝方", database_id="db_test", database_name="测试库",
                session_id="s1", previous_block=map_block,
                conversation_blocks=[map_block, {"id": "blk_bar", "type": "bar", "title": "图表"}],
            )
        # 路由上下文的地图图层目录包含两层且不把地图块当普通卡片
        self.assertEqual(len(mock_route.call_args.kwargs.get("map_layers")), 2)
        self.assertEqual([c["blockId"] for c in mock_route.call_args.kwargs.get("cards")], ["blk_bar"])
        # 修订基线取目标图层（第 2 层）自身 querySpec，而非合并块顶层首层 querySpec
        target = captured["target_block"]
        self.assertEqual(target["querySpec"]["question"], "蓝方舰船分布")
        self.assertEqual(target["name"], "第二图层")
        self.assertEqual(intent["targetLayerId"], "lyr_b")
        self.assertEqual(intent["targetLayerNo"], 2)
        self.assertEqual(block["id"], "blk_map")

    def test_ask_chart_to_map_keeps_chart_and_appends_map_layer(self):
        session = {"id": "c1", "title": "t", "extraData": ""}
        chart_block = {
            "id": "blk_chart", "type": "bar", "template": "bar", "title": "图表",
            "querySpec": {"question": "各区域数量", "sql": "SELECT 1"},
        }
        existing_map = {
            "id": "blk_map", "type": "map", "template": "map", "title": "地图",
            "layers": [{
                "id": "lyr_a", "name": "首层", "query": "红方基地位置",
                "geoPoints": [{"name": "A", "lng": 1, "lat": 2}],
                "querySpec": {"question": "红方基地位置"},
            }],
        }
        new_map = {
            "id": "blk_chart", "type": "map", "template": "map", "title": "改成地图",
            "geoPoints": [{"name": "B", "lng": 3, "lat": 4}],
            "querySpec": {"question": "各区域数量"},
        }
        intent = {
            "intentType": "followup_block", "targetBlockId": "blk_chart",
            "inheritedFromBlockId": "blk_chart",
        }
        with patch.object(topic_api.chat_client, "get_session", return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_last_seq", return_value=1), \
                patch.object(topic_api, "_load_memory_for_session"), \
                patch.object(topic_api, "_load_conversation_context", return_value={
                    "blocks": [chart_block, existing_map], "last_touched": "blk_chart",
                    "previous_block": chart_block, "previous_question": "各区域数量",
                }), \
                patch.object(topic_api, "_generate", return_value=(new_map, intent)), \
                patch.object(topic_api, "_clear_conv_block_overrides") as mock_clear, \
                patch.object(topic_api, "_save_conv_snapshots") as mock_snap, \
                patch.object(topic_api.chat_client, "add_message_batch",
                             return_value={"success": True, "data": {"messages": [{"sequenceNum": 3}]}}):
            topic_api._load_memory_for_session.return_value = topic_api.topic_memory.MemoryBundle()
            res = asyncio.run(topic_api.ask_in_conversation("c1", topic_api.AskRequest(query="改成地图")))
        self.assertEqual(res["block"]["id"], "blk_map")
        self.assertEqual(len(res["block"]["layers"]), 2)
        self.assertEqual(res["block"]["layers"][1]["geoPoints"][0]["name"], "B")
        self.assertIn("已在地图页面添加图层", res["reply"])
        self.assertIn("原卡片保持不变", res["reply"])
        mock_clear.assert_not_called()
        mock_snap.assert_called_once()

    def test_get_conversation_map_returns_slim_block_or_null(self):
        map_block = {
            "id": "blk_map", "type": "map", "template": "map", "title": "地图",
            "layers": [{
                "id": "lyr_a", "name": "首层", "query": "红方基地位置",
                "geoPoints": [{"name": "A", "lng": 1, "lat": 2}],
                "querySpec": {"question": "红方基地位置"},
            }],
        }
        conv = {
            "id": "c1", "databaseId": "db1", "databaseName": "测试库",
            "blocks": [{"id": "blk_bar", "type": "bar", "title": "图表"}, map_block],
        }
        with patch.object(topic_api, "_load_conversation", return_value=conv):
            res = topic_api.get_conversation_map("c1")
        data = res["data"]
        self.assertEqual(data["databaseName"], "测试库")
        self.assertEqual(data["mapBlock"]["id"], "blk_map")
        self.assertEqual(len(data["mapBlock"]["layers"]), 1)
        self.assertNotIn("geoPoints", data["mapBlock"])

        empty_conv = {"id": "c2", "databaseId": "", "databaseName": "", "blocks": []}
        with patch.object(topic_api, "_load_conversation", return_value=empty_conv):
            res2 = topic_api.get_conversation_map("c2")
        self.assertIsNone(res2["data"]["mapBlock"])

    # ── 按编号修改卡片与修订目标解析 ──

    def _make_card(self, block_id: str, title: str, question: str, template: str = "bar") -> dict:
        return {
            "id": block_id,
            "type": template,
            "template": template,
            "title": title,
            "querySpec": {
                "question": question,
                "params": {"side": "red", "dimension": "base"},
                "sql": f"SELECT '{block_id}' AS v",
            },
        }

    def _four_cards(self) -> list[dict]:
        return [
            self._make_card("blk_1", "各体系毁伤任务完成度", "第一张：各体系毁伤任务完成度"),
            self._make_card("blk_2", "各区域毁伤任务完成度", "第二张：各区域毁伤任务完成度"),
            self._make_card("blk_3", "各部队毁伤任务完成度", "第三张：各部队毁伤任务完成度"),
            self._make_card("blk_4", "毁伤任务完成度时间趋势", "第四张：毁伤任务完成度时间趋势", "line"),
        ]

    def test_parse_target_block_no_variants(self):
        self.assertEqual(topic_api._parse_target_block_no("第一个图横坐标使用中文"), 1)
        self.assertEqual(topic_api._parse_target_block_no("修改第2个图换成饼图"), 2)
        self.assertEqual(topic_api._parse_target_block_no("第 3 张卡片改成表格"), 3)
        self.assertEqual(topic_api._parse_target_block_no("把第4个板块换成柱状图"), 4)
        self.assertEqual(topic_api._parse_target_block_no("第十二个图换成饼图"), 12)
        self.assertEqual(topic_api._parse_target_block_no("图2换成饼图"), 2)
        self.assertEqual(topic_api._parse_target_block_no("修改卡片3"), 3)
        self.assertEqual(topic_api._parse_target_block_no("编号4换成折线图"), 4)
        # 普通数量/列数表达不误判为卡片编号
        self.assertIsNone(topic_api._parse_target_block_no("前 3 个按基地分组"))
        self.assertIsNone(topic_api._parse_target_block_no("表格3列展示"))
        self.assertIsNone(topic_api._parse_target_block_no("换成饼图"))

    def test_revise_explicit_first_card_targets_first_not_last(self):
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [{"体系": "陆军", "数值": 80}]
        cards = self._four_cards()
        router_intent = make_intent(
            tool="topic_block_revise",
            intent_type="followup_block",
            block_id="blk_4",
            block_no=4,
            normalized_question="第一张：各体系毁伤任务完成度，横坐标使用中文",
            display_title="各体系毁伤任务完成度",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent) as mock_route, \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 体系, 数值 FROM t", "error": ""}) as mock_gen:
            block, intent = topic_api._generate(
                "第一个图横坐标使用中文",
                database_id="db_test",
                database_name="测试库",
                previous_block=cards[-1],
                previous_question="第四张问题",
                session_id="s1",
                conversation_blocks=cards,
            )
        # 路由提示词收到了带编号的完整卡片目录
        sent_cards = mock_route.call_args.kwargs.get("cards") or []
        self.assertEqual([c["no"] for c in sent_cards], [1, 2, 3, 4])
        self.assertEqual(sent_cards[0]["blockId"], "blk_1")
        # 显式编号确定性绑定到第 1 张卡片，而不是最后一张
        self.assertEqual(block["id"], "blk_1")
        self.assertEqual(block["type"], "bar")
        self.assertEqual(intent["intentType"], "followup_block")
        self.assertEqual(intent["targetBlockId"], "blk_1")
        self.assertEqual(intent["inheritedFromBlockId"], "blk_1")
        self.assertEqual(intent["targetBlockNo"], 1)
        self.assertEqual(mock_gen.call_count, 1)
        sql_question = mock_gen.call_args.kwargs.get("question") or mock_gen.call_args.args[0]
        self.assertIn("第一张", sql_question)

    def test_revise_explicit_ordinal_out_of_range_returns_clarify_without_sql(self):
        cards = self._four_cards()
        router_intent = make_intent(
            tool="topic_block_revise",
            intent_type="followup_block",
            block_id="blk_4",
            normalized_question="把第九个图换成饼图",
        )
        with patch.object(topic_api, "resolve_context", return_value=FakeCtx()), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql") as mock_gen:
            block, intent = topic_api._generate(
                "修改第9个图换成饼图",
                database_id="db_test",
                database_name="测试库",
                previous_block=cards[-1],
                previous_question="第四张问题",
                session_id="s1",
                conversation_blocks=cards,
            )
        mock_gen.assert_not_called()
        self.assertEqual(block["type"], "text")
        self.assertEqual(intent["intentType"], "clarify")
        self.assertEqual(intent["targetBlockNo"], 9)
        self.assertIn("4", block["text"])
        self.assertIn("9", block["text"])

    def test_revise_router_selected_card_by_id_targets_that_card(self):
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [{"区域": "东区", "数值": 80}]
        cards = self._four_cards()
        router_intent = make_intent(
            tool="topic_block_revise",
            intent_type="followup_block",
            block_id="blk_2",
            block_no=2,
            template_hint="pie",
            normalized_question="第二张换成饼图",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 区域, 数值 FROM t", "error": ""}):
            block, intent = topic_api._generate(
                "把各区域那张图换成饼图",
                database_id="db_test",
                database_name="测试库",
                previous_block=cards[-1],
                previous_question="第四张问题",
                session_id="s1",
                conversation_blocks=cards,
            )
        self.assertEqual(block["id"], "blk_2")
        self.assertEqual(intent["targetBlockId"], "blk_2")
        self.assertEqual(intent["targetBlockNo"], 2)

    def test_revise_invalid_router_id_falls_back_to_previous_card(self):
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [{"基地": "东湾", "数值": 80}]
        cards = self._four_cards()
        router_intent = make_intent(
            tool="topic_block_revise",
            intent_type="followup_block",
            block_id="blk_fake",
            template_hint="pie",
            normalized_question="第四张换成饼图",
        )
        with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                patch.object(topic_api, "route_topic_intent", return_value=router_intent), \
                patch.object(topic_api, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT 基地, 数值 FROM t", "error": ""}):
            block, intent = topic_api._generate(
                "换成饼图",
                database_id="db_test",
                database_name="测试库",
                previous_block=cards[-1],
                previous_question="第四张问题",
                session_id="s1",
                conversation_blocks=cards,
            )
        self.assertEqual(block["id"], "blk_4")
        self.assertEqual(intent["targetBlockId"], "blk_4")
        self.assertEqual(intent["targetBlockNo"], 4)

    def test_load_conversation_state_filters_hidden_and_falls_back_last_touched(self):
        block_a = {"id": "blk_a", "type": "bar", "title": "A"}
        block_b = {"id": "blk_b", "type": "bar", "title": "B"}
        messages = [
            {"role": "assistant", "content": "a", "sequenceNum": 1,
             "metadata": json.dumps({"block": block_a}, ensure_ascii=False)},
            {"role": "assistant", "content": "b", "sequenceNum": 2,
             "metadata": json.dumps({"block": block_b}, ensure_ascii=False)},
        ]
        extra = {
            "hiddenBlockIds": ["blk_b"],
            "blockSnapshots": {"blk_b": {"id": "blk_b", "type": "pie", "title": "B2"}},
        }
        session = {"id": "c1", "title": "t", "extraData": json.dumps(extra, ensure_ascii=False)}
        with patch.object(topic_api.chat_client, "get_session",
                          return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "get_messages",
                             return_value={"success": True, "data": messages}):
            conv, last_touched = topic_api._load_conversation_state("c1")
        self.assertEqual([b["id"] for b in conv["blocks"]], ["blk_a"])
        # 原最近触达卡片被隐藏后，自动回落到最后一个可见卡片
        self.assertEqual(last_touched, "blk_a")

    def test_delete_conversation_block_persists_hidden_and_cleans_metadata(self):
        extra = {
            "blockSnapshots": {"blk_1": {"id": "blk_1"}, "blk_2": {"id": "blk_2"}},
            "blockQuerySpecs": {"blk_1": {"querySpec": {"sql": "SELECT 1"}}, "blk_2": {"querySpec": {"sql": "SELECT 2"}}},
            "blockLayout": {"blk_1": {"x": 0, "y": 0, "w": 6, "h": 8}},
        }
        session = {"id": "c1", "title": "t", "extraData": json.dumps(extra, ensure_ascii=False)}
        updated = {}

        def fake_update_session(conv_id, extraData="", **kwargs):
            updated["extraData"] = extraData
            return {"success": True}

        with patch.object(topic_api.chat_client, "get_session",
                          return_value={"success": True, "data": session}), \
                patch.object(topic_api.chat_client, "update_session", side_effect=fake_update_session), \
                patch.object(topic_api.topic_memory, "remove_block_artifacts") as mock_remove:
            res = topic_api.delete_conversation_block("c1", "blk_1")
        self.assertTrue(res["success"])
        parsed = json.loads(updated["extraData"])
        self.assertIn("blk_1", parsed["hiddenBlockIds"])
        self.assertNotIn("blk_1", parsed["blockSnapshots"])
        self.assertIn("blk_2", parsed["blockSnapshots"])
        self.assertNotIn("blk_1", parsed["blockQuerySpecs"])
        self.assertIn("blk_2", parsed["blockQuerySpecs"])
        self.assertIn("blk_1", parsed["blockLayout"])
        mock_remove.assert_called_once_with("c1", "blk_1")

    def test_ratio_out_of_range_retries_then_succeeds(self):
        """结果比率越界时带修复反馈重试，第二轮合法结果正常生成卡片。"""
        rows_by_sql = {
            "SELECT bad": [{"体系类别": "军事体", "任务完成度(%)": 123.26}],
            "SELECT good": [{"体系类别": "军事体", "任务完成度(%)": 62.83}],
        }
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows_by_sql[sql]
        gen_results = [
            {"ok": True, "sql": "SELECT bad", "error": ""},
            {"ok": True, "sql": "SELECT good", "error": ""},
        ]
        with patch.object(topic_api, "generate_sql", side_effect=gen_results) as mock_gen:
            block, err = topic_api._generate_via_sql(
                question="展示两类体系毁伤任务完成度横向柱形图",
                ctx=fake_ctx,
                query="展示两类体系毁伤任务完成度横向柱形图",
                intent={"intentType": "new_block"},
                params={"dimension": "体系"},
                explicit_template="bar_h",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertIsNotNone(block, err)
        self.assertEqual(mock_gen.call_count, 2)
        note = mock_gen.call_args_list[1].kwargs.get("previous_note", "")
        self.assertIn("超出合理范围", note)
        self.assertIn("COUNT(*)", note)
        self.assertEqual(block["querySpec"]["sql"], "SELECT good")

    def test_ratio_out_of_range_exhausted_aborts_without_summary(self):
        """比率越界且重试用尽时终止生成，不创建板块也不调用文字总结。"""
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: [{"体系类别": "军事体", "任务完成度(%)": 123.26}]
        with patch.object(topic_api, "generate_sql",
                          return_value={"ok": True, "sql": "SELECT bad", "error": ""}) as mock_gen, \
                patch.object(topic_api, "generate_summary_text") as mock_summary:
            block, err = topic_api._generate_via_sql(
                question="展示两类体系毁伤任务完成度横向柱形图",
                ctx=fake_ctx,
                query="展示两类体系毁伤任务完成度横向柱形图",
                intent={"intentType": "new_block"},
                params={"dimension": "体系"},
                explicit_template="summary",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertIsNone(block)
        self.assertIn("超出合理范围", err)
        self.assertIn("已停止生成卡片与文字总结", err)
        self.assertEqual(mock_gen.call_count, int(topic_api.topic_config.TOPIC_SQL_MAX_ATTEMPTS))
        mock_summary.assert_not_called()

    def test_hierarchy_parent_not_rolled_up_retries_then_succeeds(self):
        """父级行未汇总下级数据时带反馈重试，第二轮正确汇总后正常生成卡片。"""
        bad_rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 0, "__expand_level": 0},
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
            {"体系类型": "军事体", "体系子类": "军事类型2", "完成度百分比": 66.06, "__expand_level": 1},
        ]
        good_rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 62.83, "__expand_level": 0},
            {"体系类型": "社会体", "体系子类": None, "完成度百分比": 74.11, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
            {"体系类型": "军事体", "体系子类": "军事类型2", "完成度百分比": 66.06, "__expand_level": 1},
        ]
        rows_by_sql = {"SELECT bad": bad_rows, "SELECT good": good_rows}
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: rows_by_sql[sql]
        gen_results = [
            {"ok": True, "sql": "SELECT bad", "error": ""},
            {"ok": True, "sql": "SELECT good", "error": ""},
        ]
        with patch.object(topic_api, "generate_sql", side_effect=gen_results) as mock_gen:
            block, err = topic_api._generate_via_sql(
                question="展示两类体系毁伤任务完成度横向柱形图，可按层级展开",
                ctx=fake_ctx,
                query="展示两类体系毁伤任务完成度横向柱形图，可按层级展开",
                intent={"intentType": "new_block"},
                params={"dimension": "体系", "expandable": True},
                explicit_template="bar_h",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertIsNotNone(block, err)
        self.assertEqual(mock_gen.call_count, 2)
        note = mock_gen.call_args_list[1].kwargs.get("previous_note", "")
        self.assertIn("父级汇总行未汇总下级数据", note)
        self.assertIn("ROOT_ID", note)
        self.assertTrue(block["querySpec"]["expandable"]["enabled"])
        parent_rows = [r for r in block["rows"] if str(r.get("__expand_level")) == "0"]
        military = next(r for r in parent_rows if r["体系类型"] == "军事体")
        self.assertAlmostEqual(float(military["完成度百分比"]), 62.83, places=2)

    def test_hierarchy_parent_not_rolled_up_exhausted_aborts(self):
        """父级未汇总且重试用尽时终止生成，不展示 0% 错误结果。"""
        bad_rows = [
            {"体系类型": "军事体", "体系子类": None, "完成度百分比": 0, "__expand_level": 0},
            {"体系类型": "军事体", "体系子类": "军事类型1", "完成度百分比": 64.10, "__expand_level": 1},
        ]
        fake_ctx = FakeCtx()
        fake_ctx.execute = lambda sql, timeout=30: bad_rows
        with patch.object(topic_api, "generate_sql",
                          return_value={"ok": True, "sql": "SELECT bad", "error": ""}) as mock_gen, \
                patch.object(topic_api, "generate_summary_text") as mock_summary:
            block, err = topic_api._generate_via_sql(
                question="展示两类体系毁伤任务完成度横向柱形图，可按层级展开",
                ctx=fake_ctx,
                query="展示两类体系毁伤任务完成度横向柱形图，可按层级展开",
                intent={"intentType": "new_block"},
                params={"dimension": "体系", "expandable": True},
                explicit_template="bar_h",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertIsNone(block)
        self.assertIn("层级汇总结果异常", err)
        self.assertIn("已停止生成卡片与文字总结", err)
        self.assertEqual(mock_gen.call_count, int(topic_api.topic_config.TOPIC_SQL_MAX_ATTEMPTS))
        mock_summary.assert_not_called()


if __name__ == "__main__":
    unittest.main()
