"""文件定位：qa-service 测试文件，覆盖专题定制新增多柱/堆叠/柱线组合/散点图表能力。

作用：
    1. 验证新模板关键词识别、校验降级与中文提示；
    2. 验证多指标配置推导、生成板块结构、刷新与自定义 SQL 保持类型；
    3. 验证路由 templateHint 透传、类型切换接口核心逻辑与层级展开降级。
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_api  # noqa: E402
import topic_block_detail as detail  # noqa: E402
import topic_hierarchy as th  # noqa: E402
import topic_intent_router as router_mod  # noqa: E402
import topic_refresh  # noqa: E402
import topic_result_infer as infer  # noqa: E402
from agents import topic_memory  # noqa: E402
from test_topic_api import FakeCtx, make_intent  # noqa: E402


class ExtendedChartInferTest(unittest.TestCase):
    def test_keyword_priority(self):
        """多柱/堆叠/柱线组合/散点关键词识别正确且不被普通柱状图/表格抢走。"""
        cases = {
            "展示各区域毁伤任务完成度多柱形图": "bar_multi",
            "用分组柱状图对比双方数量": "bar_multi",
            "用堆叠柱状图展示各体系任务完成度构成": "bar_stack",
            "用柱线组合图展示出动架次和完好率": "combo",
            "用散点图展示各基地出动架次与完好率的关系": "scatter",
            "展示红方各基地完好率柱状图": "bar",
            "展示红方各基地完好率条形图": "bar_h",
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                self.assertEqual(topic_api._detect_template_hint(question), expected)

    def test_validate_new_templates_and_hints(self):
        rows = [
            {"区域": "东区", "红方": 80, "蓝方": 70},
            {"区域": "西区", "红方": 65, "蓝方": 90},
        ]
        valid_result = {
            "rows": rows, "columns": ["区域", "红方", "蓝方"],
            "result_kind": "numeric", "forced_template": "bar",
            "geo_points": [], "geo_routes": [],
        }
        for tpl in ("bar_multi", "bar_stack", "combo", "scatter"):
            with self.subTest(template=tpl):
                self.assertEqual(infer.choose_template(valid_result, tpl, "base"), tpl)
        single_metric = {
            "rows": [{"区域": "东区", "红方": 80}],
            "columns": ["区域", "红方"],
            "result_kind": "numeric", "forced_template": "bar",
            "geo_points": [], "geo_routes": [],
        }
        for tpl in ("bar_multi", "bar_stack", "combo"):
            with self.subTest(template=tpl):
                final, hint = infer.choose_template_with_hint(single_metric, tpl, "base")
                self.assertEqual(final, "bar")
                self.assertIn("至少需要两个数值指标列", hint)
        final, hint = infer.choose_template_with_hint(single_metric, "scatter", "base")
        self.assertEqual(final, "bar")
        self.assertIn("至少两个数值列", hint)
        one_point = {
            "rows": [{"区域": "东区", "红方": 80, "蓝方": 70}],
            "columns": ["区域", "红方", "蓝方"],
            "result_kind": "numeric", "forced_template": "bar",
            "geo_points": [], "geo_routes": [],
        }
        final, hint = infer.choose_template_with_hint(one_point, "scatter", "base")
        self.assertEqual(final, "bar")
        self.assertIn("至少需要两个数据点", hint)

    def test_build_template_config(self):
        rows = [
            {"区域": "东区", "红方": 80, "蓝方": 70, "完好率": 81.5},
            {"区域": "西区", "红方": 65, "蓝方": 90, "完好率": 74.2},
        ]
        cols = ["区域", "红方", "蓝方", "完好率"]
        cfg = infer.build_template_config("bar_multi", rows, cols, question="对比")
        self.assertEqual("区域", cfg["xField"])
        self.assertEqual(["红方", "蓝方", "完好率"], cfg["yFields"])
        combo = infer.build_template_config("combo", rows, cols, question="对比")
        self.assertEqual(["红方"], combo["barFields"])
        self.assertEqual(["蓝方", "完好率"], combo["lineFields"])
        # 散点图：前两个数值列为 X/Y，文本列分组数不足 2 行时作为名称列
        scatter = infer.build_template_config("scatter", rows, cols, question="关系")
        self.assertEqual("红方", scatter["xField"])
        self.assertEqual("蓝方", scatter["yField"])
        self.assertEqual("", scatter["seriesField"])
        self.assertEqual("区域", scatter["nameField"])

    def test_strip_visualization_words_and_artifact(self):
        self.assertEqual(
            infer.strip_visualization_words("用多柱柱状图展示各区域毁伤任务完成度"),
            "各区域毁伤任务完成度",
        )
        self.assertEqual(
            infer.strip_visualization_words("各区域毁伤任务完成度堆叠柱状图"),
            "各区域毁伤任务完成度",
        )
        artifacts = topic_memory.extract_topic_artifacts({
            "id": "blk_1", "type": "bar_multi", "title": "各区域完成度",
            "rows": [{"区域": "东区", "红方": 80, "蓝方": 70}],
            "columns": ["区域", "红方", "蓝方"],
            "config": {"xField": "区域", "yFields": ["红方", "蓝方"]},
            "querySpec": {},
        })
        chart = next(a for a in artifacts if a.get("type") == "chart")
        self.assertEqual("bar_multi", chart["kind"])
        self.assertIn("红方", chart["yAxis"])


class ExtendedChartFlowTest(unittest.TestCase):
    def test_generate_new_chart_blocks(self):
        """生成链路：多柱与散点板块保留 rows/columns/config 与 resultMapping 扩展字段。"""
        rows = [
            {"区域": "东区", "红方": 80, "蓝方": 70},
            {"区域": "西区", "红方": 65, "蓝方": 90},
        ]
        for hint, question in (
            ("bar_multi", "用多柱柱状图展示各区域红蓝双方完好率"),
            ("scatter", "用散点图展示各区域红方与蓝方完好率的关系"),
        ):
            with self.subTest(template=hint):
                fake_ctx = FakeCtx()
                fake_ctx.execute = lambda sql, timeout=30, _rows=rows: list(_rows)
                intent = make_intent(tool="topic_sql_query", template_hint=hint,
                                     normalized_question=question)
                with patch.object(topic_api, "resolve_context", return_value=fake_ctx), \
                        patch.object(topic_api, "route_topic_intent", return_value=intent), \
                        patch.object(topic_api, "generate_sql",
                                     return_value={"ok": True, "sql": "SELECT * FROM t", "error": ""}):
                    block, _ = topic_api._generate(
                        question, database_id="db_test", database_name="测试库",
                    )
                self.assertEqual(block["type"], hint)
                self.assertEqual(block["template"], hint)
                self.assertEqual(hint, block["querySpec"]["resultMapping"]["template"])
                if hint == "bar_multi":
                    self.assertEqual(["红方", "蓝方"], block["config"]["yFields"])
                    self.assertEqual(["红方", "蓝方"],
                                     block["querySpec"]["resultMapping"]["yFields"])
                else:
                    self.assertEqual("红方", block["config"]["xField"])
                    self.assertEqual("蓝方", block["config"]["yField"])
                    self.assertIn("seriesField", block["config"])

    def test_refresh_keeps_and_degrades_new_chart(self):
        """刷新链路：数据满足时保持新模板并更新配置，不满足时降级 bar 并写中文提示。"""
        base = {
            "id": "blk_multi", "type": "bar_multi", "template": "bar_multi",
            "title": "各区域双方对比",
            "rows": [{"区域": "东区", "红方": 80, "蓝方": 70}],
            "columns": ["区域", "红方", "蓝方"],
            "config": {"xField": "区域", "yField": "红方", "yFields": ["红方", "蓝方"], "unit": ""},
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "question": "用多柱柱状图展示各区域双方对比",
                "template": "bar_multi",
                "params": {"side": "both"},
                "resultMapping": {
                    "columns": ["区域", "红方", "蓝方"], "xField": "区域", "yField": "红方",
                    "template": "bar_multi", "resultKind": "numeric",
                },
            },
        }
        result = {
            "ok": True, "rows": [
                {"区域": "东区", "红方": 82, "蓝方": 71},
                {"区域": "西区", "红方": 66, "蓝方": 92},
            ],
            "columns": ["区域", "红方", "蓝方"], "x_field": "区域", "y_field": "红方",
            "unit": "", "title": "各区域双方对比", "result_kind": "numeric",
            "forced_template": "bar_multi", "geo_points": [], "geo_routes": [],
            "row_count": 2, "truncated": False,
        }
        updated = topic_refresh.apply_query_result(base, result, {})
        self.assertEqual("bar_multi", updated["type"])
        self.assertEqual(["红方", "蓝方"], updated["config"]["yFields"])
        self.assertEqual(["红方", "蓝方"],
                         updated["querySpec"]["resultMapping"]["yFields"])
        # 数据只剩一个数值列时降级 bar 并提示
        degraded_result = {
            **result, "rows": [{"区域": "东区", "红方": 82}],
            "columns": ["区域", "红方"],
        }
        degraded = topic_refresh.apply_query_result(base, degraded_result, {})
        self.assertEqual("bar", degraded["type"])
        self.assertIn("至少需要两个数值指标列", degraded.get("hint", ""))

    def test_custom_sql_keeps_new_template(self):
        """自定义 SQL 保存后：新模板类型保持，resultMapping 带 yFields 扩展字段。"""
        ctx = FakeCtx()
        ctx.execute = lambda sql, timeout=30: [
            {"区域": "东区", "红方": 80, "蓝方": 70},
            {"区域": "西区", "红方": 65, "蓝方": 90},
        ]
        block = {
            "id": "blk_multi", "type": "bar_multi", "template": "bar_multi",
            "title": "各区域双方对比",
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "question": "用多柱柱状图展示各区域双方对比",
                "params": {"side": "both"}, "sql": "SELECT * FROM aircraft",
                "resultMapping": {"template": "bar_multi", "resultKind": "numeric"},
                "template": "bar_multi",
            },
        }
        with patch.object(detail, "resolve_context", return_value=ctx):
            updated, err = detail.save_custom_sql(
                block, "SELECT region, red_cnt, blue_cnt FROM stats",
            )
        self.assertEqual("", err)
        self.assertIsNotNone(updated)
        self.assertEqual("bar_multi", updated["type"])
        self.assertEqual("bar_multi", updated["querySpec"]["resultMapping"]["template"])
        self.assertEqual(["红方", "蓝方"], updated["querySpec"]["resultMapping"]["yFields"])

    def test_manual_template_switch(self):
        """手动切换：兼容数据切换成功并重建配置，不兼容数据返回中文原因。"""
        block = {
            "id": "blk_1", "type": "bar", "template": "bar", "title": "各区域双方对比",
            "rows": [
                {"区域": "东区", "红方": 80, "蓝方": 70},
                {"区域": "西区", "红方": 65, "蓝方": 90},
            ],
            "columns": ["区域", "红方", "蓝方"],
            "config": {"xField": "区域", "yField": "红方", "unit": ""},
            "querySpec": {
                "template": "bar", "question": "各区域双方对比",
                "resultMapping": {"template": "bar", "resultKind": "numeric"},
            },
        }
        switched, err = topic_api._apply_block_template_switch(block, "bar_multi")
        self.assertEqual("", err)
        self.assertEqual("bar_multi", switched["type"])
        self.assertEqual(["红方", "蓝方"], switched["config"]["yFields"])
        self.assertEqual("bar_multi", switched["querySpec"]["resultMapping"]["template"])
        combo, err = topic_api._apply_block_template_switch(block, "combo")
        self.assertEqual("", err)
        self.assertEqual(["红方"], combo["config"]["barFields"])
        self.assertEqual(["蓝方"], combo["config"]["lineFields"])
        scatter, err = topic_api._apply_block_template_switch(block, "scatter")
        self.assertEqual("", err)
        self.assertEqual("红方", scatter["config"]["xField"])
        self.assertEqual("蓝方", scatter["config"]["yField"])
        invalid, err = topic_api._apply_block_template_switch(
            {**block, "rows": [{"区域": "东区", "红方": 80}], "columns": ["区域", "红方"]},
            "bar_multi",
        )
        self.assertIsNone(invalid)
        self.assertIn("至少需要两个数值指标列", err)

    def test_router_accepts_new_template_hints(self):
        """意图路由接受四种新模板的 templateHint 并透传。"""
        self.assertTrue({"bar_multi", "bar_stack", "combo", "scatter"} <= router_mod._ALLOWED_TEMPLATES)
        for hint in ("bar_multi", "bar_stack", "combo", "scatter"):
            with self.subTest(template=hint):
                payload = {
                    "intent": "new_block", "tool": "topic_sql_query",
                    "templateHint": hint,
                    "normalizedQuestion": "展示各区域指标",
                    "displayTitle": "各区域指标对比",
                    "reason": "用户点名图表类型", "confidence": 0.9,
                }
                fake_llm = lambda system, user, _p=payload: json.dumps(_p, ensure_ascii=False)
                with patch.object(router_mod, "_load_llm_config",
                                  return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                        patch.object(router_mod, "_make_llm_call", return_value=fake_llm):
                    intent = router_mod.route_topic_intent(
                        "展示各区域指标", database_id="db_1", database_name="库",
                    )
                self.assertEqual(hint, intent.template_hint)

    def test_hierarchy_coerce_new_templates(self):
        """新模板触发层级展开时降级横向柱状图并展示中文类型名。"""
        for tpl in ("bar_multi", "bar_stack", "combo", "scatter"):
            with self.subTest(template=tpl):
                target, hint = th.coerce_supported_template(tpl)
                self.assertEqual("bar_h", target)
                self.assertIn("不支持层级展开", hint)
                self.assertNotIn(tpl, hint)


if __name__ == "__main__":
    unittest.main()
