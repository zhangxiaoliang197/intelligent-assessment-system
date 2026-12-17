"""
文件定位：qa-service 测试文件，覆盖专题定制「卡片交互式筛选」与「主动澄清」两个功能。
作用：验证路由 filter_interactive/clarify 结构化解析、筛选字段匹配与候选值推断优先级、
      SQL 生成约束提示、interactiveFilter 落库、筛选切换重查（filter_override）与澄清响应结构。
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
import topic_refresh  # noqa: E402
import topic_intent_router as router_mod  # noqa: E402
import topic_sql_generator as topic_api_gen  # noqa: E402
from topic_datasource import FieldSchema, SchemaIndex, TableSchema, TopicDataContext  # noqa: E402
from topic_intent_router import TopicIntent  # noqa: E402


def _field(name, role="", comment="", dtype="VARCHAR", semantic=None):
    """构造测试字段。"""
    return FieldSchema(name=name, data_type=dtype, comment=comment, role=role, semantic=semantic or {})


def _faction_index(with_value_styles=False):
    """构造含阵营字段与指标字段的数据源索引。"""
    styles = {"红方": {"color": "#ef4444"}, "蓝方": {"color": "#2563eb"}} if with_value_styles else None
    table = TableSchema(
        dataset_id="ds1", dataset_name="出动架次", table_name="mock_sortie",
        description="出动架次记录表",
        fields=[
            _field("faction", role="faction",
                   comment="阵营（红方/蓝方）",
                   semantic={"valueStyles": styles} if styles else {}),
            _field("sortie_count", role="measure", comment="出动架次", dtype="INT"),
            _field("stat_date", role="time", comment="统计日期"),
        ],
    )
    return SchemaIndex(database_id="db_test", tables=[table])


class FilterCtx(TopicDataContext):
    """带阵营语义索引与可控行数据的测试上下文。"""

    def __init__(self, rows=None, with_value_styles=False):
        super().__init__("db_test", "测试库", "MySQL", "mysql")
        self._index = _faction_index(with_value_styles=with_value_styles)
        self._rows = rows if rows is not None else [
            {"faction": "红方", "sortie_count": 12},
            {"faction": "蓝方", "sortie_count": 8},
        ]
        self.executed_sqls = []

    def index(self):
        return self._index

    def execute(self, sql, timeout=30):
        self.executed_sqls.append(sql)
        return self._query_rows(sql)

    def execute_meta(self, sql, timeout=30):
        self.executed_sqls.append(sql)
        return {"rows": self._query_rows(sql), "columns": [], "truncated": False}

    def _query_rows(self, sql: str):
        """按 SQL 类型返回行数据：DISTINCT faction 查询返回阵营取值，其余返回当前行。"""
        if "DISTINCT" in sql.upper() and "faction" in sql.lower():
            return [{"faction": "红方"}, {"faction": "蓝方"}]
        return self._rows


class RouterFilterClarifyTests(unittest.TestCase):
    """路由 filter_interactive/filter_options 与 clarify 结构化解析测试。"""

    def test_parse_plan_filter_interactive_and_options(self):
        candidates = router_mod.build_topic_candidates(True, True)
        raw = json.dumps({
            "intent": "new_block", "tool": "topic_sql_query",
            "filter": "阵营", "filterInteractive": True,
            "filterOptions": ["红方", "蓝方", "红方", ""],
            "normalizedQuestion": "展示红方蓝方出动架次数量",
        }, ensure_ascii=False)
        intent, errors = router_mod._parse_plan(raw, candidates, None, "原始问题")
        self.assertEqual(errors, [])
        self.assertTrue(intent.filter_interactive)
        self.assertEqual(intent.filter, "阵营")
        self.assertEqual(intent.filter_options, ["红方", "蓝方"])
        self.assertIn("filterInteractive", intent.to_dict())

    def test_parse_plan_clarify_structured(self):
        candidates = router_mod.build_topic_candidates(True, True)
        raw = json.dumps({
            "intent": "clarify", "tool": "topic_clarify",
            "reply": "地区筛选希望怎么划分？",
            "clarifyQuestion": "地区筛选希望怎么划分？",
            "clarifyOptions": [
                {"label": "按南北划分", "value": "按南北地区筛选"},
                {"label": "按省份划分", "value": "按省份筛选"},
                {"label": "华东/华南", "value": "按华东华南区域筛选"},
            ],
        }, ensure_ascii=False)
        intent, errors = router_mod._parse_plan(raw, candidates, None, "原始问题")
        self.assertEqual(errors, [])
        self.assertEqual(intent.clarify_question, "地区筛选希望怎么划分？")
        self.assertEqual(len(intent.clarify_options), 3)
        self.assertEqual(intent.clarify_options[0]["label"], "按南北划分")
        self.assertEqual(intent.clarify_options[0]["value"], "按南北地区筛选")

    def test_parse_plan_clarify_options_limit_and_string_compat(self):
        candidates = router_mod.build_topic_candidates(True, True)
        raw = json.dumps({
            "intent": "clarify", "tool": "topic_clarify",
            "clarifyQuestion": "怎么分组？",
            "clarifyOptions": ["按类型", {"label": "按区域", "value": "按区域"}] + [
                {"label": f"选项{i}", "value": f"v{i}"} for i in range(6)
            ],
        }, ensure_ascii=False)
        intent, _ = router_mod._parse_plan(raw, candidates, None, "原始问题")
        # 最多 4 项；纯字符串选项兼容为 label=value
        self.assertEqual(len(intent.clarify_options), 4)
        self.assertEqual(intent.clarify_options[0], {"label": "按类型", "value": "按类型"})


class FilterFieldMatchTests(unittest.TestCase):
    """筛选字段匹配与候选值推断优先级测试。"""

    def test_match_filter_field_by_faction_role_and_text(self):
        ctx = FilterCtx()
        matched = topic_api._match_filter_field(ctx, "按红蓝筛选")
        self.assertIsNotNone(matched)
        self.assertEqual(matched[0].name, "faction")

    def test_match_filter_field_returns_none_when_no_hit(self):
        ctx = FilterCtx()
        self.assertIsNone(topic_api._match_filter_field(ctx, "完全不相关的描述xyzq"))

    def test_infer_interactive_filter_value_styles_priority(self):
        ctx = FilterCtx(with_value_styles=True)
        params = {"filterInteractive": True, "filter": "按红蓝筛选",
                  "filterOptions": ["红方", "绿方"]}
        config = topic_api._infer_interactive_filter(ctx, params, ctx._rows)
        self.assertIsNotNone(config)
        self.assertEqual(config["field"], "faction")
        self.assertEqual(config["label"], "阵营")
        # 路由候选含行数据中不存在的取值时不整组采用，回落 valueStyles
        self.assertEqual([o["value"] for o in config["options"]], ["红方", "蓝方"])
        self.assertTrue(config["localFilter"])
        self.assertFalse(config["moreValues"])

    def test_infer_interactive_filter_falls_back_to_row_distinct(self):
        ctx = FilterCtx()  # 无 valueStyles
        params = {"filterInteractive": True, "filter": "按红蓝筛选", "filterOptions": []}
        config = topic_api._infer_interactive_filter(ctx, params, ctx._rows)
        self.assertEqual([o["value"] for o in config["options"]], ["红方", "蓝方"])

    def test_infer_interactive_filter_requery_when_column_missing(self):
        # 行不含筛选列（SQL 已把阵营聚合掉）：走重查路径 + 数据库 distinct 兜底
        ctx = FilterCtx(rows=[{"sortie_count": 20}])
        params = {"filterInteractive": True, "filter": "按红蓝筛选", "filterOptions": []}
        config = topic_api._infer_interactive_filter(ctx, params, ctx._rows)
        self.assertIsNotNone(config)
        self.assertFalse(config["localFilter"])
        self.assertEqual([o["value"] for o in config["options"]], ["红方", "蓝方"])
        self.assertTrue(any("DISTINCT" in s.upper() for s in ctx.executed_sqls))

    def test_infer_interactive_filter_returns_none_without_field(self):
        ctx = FilterCtx()
        params = {"filterInteractive": True, "filter": "", "filterOptions": []}
        self.assertIsNone(topic_api._infer_interactive_filter(ctx, params, ctx._rows))
        self.assertIsNone(topic_api._infer_interactive_filter(ctx, {"filter": "x"}, ctx._rows))


class FilterParamContextTests(unittest.TestCase):
    """交互式筛选的 SQL 生成约束提示测试。"""

    def test_param_context_generic_interactive_hint(self):
        ctx = FilterCtx()
        text = topic_api._build_param_context(
            ctx, {"filterInteractive": True, "filter": "按红蓝筛选"},
        )
        self.assertIn("交互式筛选", text)
        self.assertIn("筛选维度列", text)
        self.assertIn("不要把筛选值写死为单一取值", text)
        # 具体列名与真实取值由 FactSheet 与结构校验保证，不在 param_context 猜测列名
        self.assertNotIn("SQL 必须包含筛选列", text)


class GenerateInteractiveFilterTests(unittest.TestCase):
    """生成链路写入 interactiveFilter 与澄清响应结构测试。"""

    def test_generated_block_contains_interactive_filter(self):
        ctx = FilterCtx(with_value_styles=True)
        intent = TopicIntent(
            intent_type="new_block", tool="topic_sql_query",
            filter="阵营", filter_interactive=True, filter_options=["红方", "蓝方"],
            normalized_question="展示红方蓝方出动架次数量",
        )
        params = {"filterInteractive": True, "filter": "阵营", "filterOptions": ["红方", "蓝方"]}
        with patch.object(topic_api, "generate_sql",
                          return_value={"ok": True, "sql": "SELECT faction, sortie_count FROM mock_sortie", "error": ""}):
            block, err = topic_api._generate_via_sql(
                question="展示红方蓝方出动架次数量",
                ctx=ctx,
                query="展示红方蓝方出动架次数量，按红蓝筛选",
                intent={"intentType": "new_block"},
                params=params,
                explicit_template="bar",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertEqual(err, "")
        config = block["querySpec"].get("interactiveFilter")
        self.assertIsNotNone(config)
        self.assertEqual(config["field"], "faction")
        self.assertTrue(block["intent"].get("filterInteractive"))

    def test_generated_block_degrades_without_interactive(self):
        ctx = FilterCtx()
        params = {"filter": "按红蓝筛选"}
        with patch.object(topic_api, "generate_sql",
                          return_value={"ok": True, "sql": "SELECT sortie_count FROM mock_sortie", "error": ""}):
            block, _ = topic_api._generate_via_sql(
                question="展示出动架次",
                ctx=ctx,
                query="展示出动架次",
                intent={"intentType": "new_block"},
                params=params,
                explicit_template="bar",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
            )
        self.assertNotIn("interactiveFilter", block["querySpec"])

    def test_clarify_response_contains_structured_options(self):
        clarify = TopicIntent(
            intent_type="clarify", tool="topic_clarify",
            clarify_question="地区筛选希望怎么划分？",
            clarify_options=[{"label": "按南北划分", "value": "按南北地区筛选"}],
            reply="地区筛选希望怎么划分？",
        )
        with patch.object(topic_api, "route_topic_intent", return_value=clarify):
            block, intent = topic_api._generate("按地区筛选", database_id="db_test", database_name="测试库")
        self.assertEqual(block["type"], "text")
        self.assertEqual(intent.get("clarifyQuestion"), "地区筛选希望怎么划分？")
        self.assertEqual(intent.get("clarifyOptions"), [{"label": "按南北划分", "value": "按南北地区筛选"}])


class FilterSwitchRefreshTests(unittest.TestCase):
    """筛选切换重查（filter_override）测试。"""

    def test_refresh_generated_regenerates_sql_with_filter_value(self):
        ctx = FilterCtx(rows=[{"faction": "红方", "sortie_count": 12}])
        block = {
            "id": "blk_1", "type": "bar", "template": "bar", "title": "架次",
            "columns": ["faction", "sortie_count"], "rows": [],
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "sql": "SELECT faction, sortie_count FROM mock_sortie",
                "question": "展示红方蓝方出动架次数量",
                "params": {"question": "展示红方蓝方出动架次数量"},
                "schemaFingerprint": "sha1:v1",
                "resultMapping": {"template": "bar", "resultKind": "numeric"},
                "interactiveFilter": {
                    "field": "faction", "label": "阵营", "current": "",
                    "options": [{"label": "红方", "value": "红方"}, {"label": "蓝方", "value": "蓝方"}],
                    "localFilter": False,
                },
            },
        }
        captured = {}

        def fake_generate_sql(question, ctx_arg, **kwargs):
            captured["param_context"] = kwargs.get("param_context") or ""
            return {"ok": True, "sql": "SELECT faction, sortie_count FROM mock_sortie WHERE faction = '红方'", "error": ""}

        with patch.object(topic_refresh, "resolve_context", return_value=ctx), \
                patch.object(topic_refresh, "generate_sql", side_effect=fake_generate_sql):
            res = topic_refresh.refresh_block(block, {"field": "faction", "value": "红方"})
        self.assertTrue(res["ok"], res.get("error"))
        self.assertIn("红方", captured["param_context"])
        self.assertEqual(res["block"]["querySpec"]["interactiveFilter"]["current"], "红方")

    def test_refresh_without_override_keeps_current(self):
        ctx = FilterCtx(rows=[{"faction": "红方", "sortie_count": 12}])
        block = {
            "id": "blk_1", "type": "bar", "template": "bar", "title": "架次",
            "columns": ["faction", "sortie_count"], "rows": [],
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated", "sql": "SELECT faction, sortie_count FROM mock_sortie",
                "question": "展示红方蓝方出动架次数量",
                "params": {}, "schemaFingerprint": "sha1:v1",
                "resultMapping": {"template": "bar", "resultKind": "numeric"},
                "interactiveFilter": {
                    "field": "faction", "label": "阵营", "current": "红方",
                    "options": [{"label": "红方", "value": "红方"}], "localFilter": False,
                },
            },
        }
        with patch.object(topic_refresh, "resolve_context", return_value=ctx):
            res = topic_refresh.refresh_block(block)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["block"]["querySpec"]["interactiveFilter"]["current"], "红方")


class ZeroRowRetryTests(unittest.TestCase):
    """0 行结果诊断重试与阵营实际取值注入测试。"""

    def test_zero_row_diagnosis_extracts_where_columns(self):
        ctx = FilterCtx()
        ctx.execute = lambda sql, timeout=30: (
            [{"side": "red"}, {"side": "blue"}] if "DISTINCT" in sql.upper() else []
        )
        diagnosis = topic_api._zero_row_diagnosis(
            ctx,
            "SELECT side, SUM(sorties) FROM airpower_case_daily "
            "WHERE case_id = 'case_x' AND side IN ('红方', '蓝方') GROUP BY side LIMIT 500",
        )
        # 诊断应包含 WHERE 条件列的实际取值证据
        self.assertIn("side", diagnosis)
        self.assertIn("red", diagnosis)

    def test_zero_row_triggers_retry_with_diagnosis_note(self):
        ctx = FilterCtx()
        # 主业务查询返回 0 行；DISTINCT 诊断查询返回 side 实际取值 red/blue
        def rows_for_sql(sql):
            if "DISTINCT" in sql.upper():
                return [{"side": "red"}, {"side": "blue"}]
            return []

        ctx.execute = lambda sql, timeout=30: rows_for_sql(sql)
        ctx.execute_meta = lambda sql, timeout=30: {
            "rows": rows_for_sql(sql), "columns": [], "truncated": False,
        }
        calls = []

        def fake_generate_sql(question, ctx_arg, **kwargs):
            calls.append(kwargs)
            return {
                "ok": True,
                "sql": "SELECT side, SUM(sorties) AS v FROM airpower_case_daily "
                       "WHERE case_id = 'case_x' AND side IN ('红方', '蓝方') GROUP BY side",
                "error": "",
            }

        with patch.object(topic_api, "generate_sql", side_effect=fake_generate_sql):
            block, err = topic_api._generate_via_sql(
                question="展示红方蓝方各机型出动架次",
                ctx=ctx,
                query="展示红方蓝方各机型出动架次，按红蓝筛选",
                intent={"intentType": "new_block"},
                params={"filterInteractive": True, "filter": "阵营"},
                explicit_template="bar",
                memory_bundle=None,
                previous_block=None,
                previous_question="",
                title_question="红蓝各机型出动架次",
            )
        # 第一次 0 行触发带诊断的修复重试，直至用尽尝试次数；仍为 0 行则输出暂无数据文本块
        import topic_config as _cfg
        self.assertEqual(len(calls), max(1, int(_cfg.TOPIC_SQL_MAX_ATTEMPTS)))
        retry_note = calls[1].get("previous_note") or ""
        self.assertIn("0 行", retry_note)
        self.assertIn("red", retry_note)
        self.assertEqual(block["type"], "text")
        self.assertIn("没有可用数据", block["text"])

    def test_factsheet_injects_real_enum_values(self):
        from topic_datasource import invalidate_enum_cache
        ctx = FilterCtx()
        # 模拟 airpower_case_daily.side 实际存英文取值的场景
        ctx._index = SchemaIndex(database_id="db_test", tables=[TableSchema(
            dataset_id="ds1", dataset_name="日统计", table_name="airpower_case_daily",
            fields=[
                _field("side", role="faction", comment="阵营"),
                _field("sorties", role="measure", comment="出动架次", dtype="INT"),
            ],
        )])

        def rows_for(sql):
            if "DISTINCT" in sql.upper():
                return [{"side": "red"}, {"side": "blue"}]
            return []

        ctx.execute = lambda sql, timeout=30: rows_for(sql)
        invalidate_enum_cache()
        text, count = topic_api_gen._table_context(ctx._index, "展示出动架次", ctx=ctx)
        self.assertEqual(count, 1)
        self.assertIn("数据库事实", text)
        self.assertIn("真实取值", text)
        self.assertIn("red、blue", text)
        self.assertIn("sorties", text)

    def test_generate_sql_prompt_forbids_fabricated_constants(self):
        import json as _json
        from types import SimpleNamespace

        index = SchemaIndex(database_id="db", tables=[TableSchema(
            dataset_id="ds", dataset_name="测试", table_name="t",
            fields=[_field("id", role="id", dtype="INT")],
        )])
        ctx = SimpleNamespace(
            database_id="db", database_name="库", database_type="MySQL", dialect="mysql",
            index=lambda: index,
        )
        captured = {}

        def fake_post(cfg, body, timeout=40):
            captured["system"] = body["messages"][0]["content"]
            return {"choices": [{"finish_reason": "stop",
                                 "message": {"content": "```sql\nSELECT id FROM t\n```"}}]}

        with patch.object(topic_api_gen, "_load_llm_config",
                          return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(topic_api_gen, "_post_llm", side_effect=fake_post):
            topic_api_gen.generate_sql("查询 id", ctx)
        self.assertIn("禁止臆测", captured.get("system", ""))
        self.assertIn("实际存储值", captured.get("system", ""))


if __name__ == "__main__":
    unittest.main()
