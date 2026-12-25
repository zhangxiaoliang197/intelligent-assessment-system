"""
文件定位：qa-service 测试文件，覆盖专题定制 SQL Harness。
作用：验证 sqlglot 结构校验（表/列/歧义/取值域/解析失败 fail-open）、枚举取值事实采样与缓存、
      结果列驱动的交互筛选字段识别、生成链路结构校验修复（两轮不过直接报错）、
      刷新链路 0 行诊断重试与旧数据保留、自定义 SQL 0 行保护。
"""
import os
import re
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_api  # noqa: E402
import topic_block_detail  # noqa: E402
import topic_datasource as ds  # noqa: E402
import topic_refresh  # noqa: E402
import topic_sql_generator as gen  # noqa: E402
import topic_sql_harness as harness  # noqa: E402
import topic_sql_validator as validator  # noqa: E402
from topic_datasource import FieldSchema, SchemaIndex, TableSchema, TopicDataContext  # noqa: E402


def _field(name, role="", comment="", dtype="VARCHAR"):
    return FieldSchema(name=name, data_type=dtype, comment=comment, role=role)


def _index() -> SchemaIndex:
    """构造与事故场景一致的表结构：airpower_case_daily.side 为阵营字段，另有一张带 faction 列的表。"""
    daily = TableSchema(
        dataset_id="ds_daily", dataset_name="空战日统计", table_name="airpower_case_daily",
        description="每日空战统计",
        fields=[
            _field("case_id", role="id", comment="案例编号"),
            _field("side", role="faction", comment="阵营"),
            _field("airbase", role="name", comment="基地"),
            _field("aircraft_type", role="dimension", comment="机型"),
            _field("sorties", role="measure", comment="出动架次", dtype="INT"),
            _field("ready_rate", role="measure", comment="战备完好率", dtype="DECIMAL"),
        ],
    )
    aircraft = TableSchema(
        dataset_id="ds_aircraft", dataset_name="飞机档案", table_name="mock_aircraft",
        description="飞机档案",
        fields=[
            _field("aircraft_id", role="id", comment="飞机编号"),
            _field("faction", role="faction", comment="阵营（红方/蓝方）"),
            _field("type", role="dimension", comment="机型"),
        ],
    )
    base = TableSchema(
        dataset_id="ds_base", dataset_name="基地档案", table_name="mock_base",
        description="基地档案",
        fields=[
            _field("airbase", role="name", comment="基地"),
            _field("side", role="faction", comment="阵营"),
        ],
    )
    return SchemaIndex(database_id="db_test", tables=[daily, aircraft, base])


class HarnessCtx(TopicDataContext):
    """带测试索引与可预测取值采样结果的上下文。"""

    def __init__(self, rows=None):
        super().__init__("db_test", "测试库", "MySQL", "mysql")
        self._index = _index()
        self.rows = rows if rows is not None else []
        self.executed: list[str] = []

    def index(self):
        return self._index

    def execute(self, sql, timeout=30):
        self.executed.append(sql)
        m = re.match(r"\s*SELECT\s+DISTINCT\s+([`\"\[\]\w]+)\s+FROM\s+([`\"\[\]\w.]+)", sql, re.I)
        if m:
            col = m.group(1).strip("`\"[]")
            table = m.group(2).strip("`\"[]").split(".")[-1].lower()
            if table == "airpower_case_daily" and col.lower() == "side":
                return [{"side": "red"}, {"side": "blue"}]
            if table == "airpower_case_daily" and col.lower() == "airbase":
                return [{"airbase": "北岭基地"}, {"airbase": "东湾基地"}]
            if table == "mock_aircraft" and col.lower() == "faction":
                return [{"faction": "红方"}, {"faction": "蓝方"}]
            if table == "mock_aircraft" and col.lower() == "type":
                return [{"type": "J-20"}, {"type": "F-16V"}]
            if table == "mock_base" and col.lower() == "side":
                return [{"side": "red"}, {"side": "blue"}]
        return self.rows

    def execute_meta(self, sql, timeout=30):
        return {"rows": self.execute(sql, timeout=timeout), "columns": [], "truncated": False}


class ValidatorTests(unittest.TestCase):
    """sqlglot 结构校验测试。"""

    def setUp(self):
        ds.invalidate_enum_cache()
        self.ctx = HarnessCtx()

    def test_unknown_column_reports_table_fields_and_other_table_hint(self):
        res = validator.validate_sql_against_schema(
            self.ctx, "SELECT faction, SUM(sorties) FROM airpower_case_daily GROUP BY faction",
        )
        self.assertTrue(res["checked"])
        codes = [i["code"] for i in res["issues"]]
        self.assertIn("UNKNOWN_COLUMN", codes)
        msg = "\n".join(i["message"] for i in res["issues"])
        self.assertIn("airpower_case_daily", msg)
        self.assertIn("side", msg)
        # 提示同名字段属于其它表，帮助模型定位用错表
        self.assertIn("mock_aircraft.faction", msg)

    def test_unknown_table_and_suggestion(self):
        res = validator.validate_sql_against_schema(self.ctx, "SELECT * FROM airpower_daily")
        codes = [i["code"] for i in res["issues"]]
        self.assertIn("UNKNOWN_TABLE", codes)
        self.assertIn("airpower_case_daily", "\n".join(i["message"] for i in res["issues"]))

    def test_value_not_in_domain_reports_real_values(self):
        res = validator.validate_sql_against_schema(
            self.ctx,
            "SELECT side, SUM(sorties) AS total FROM airpower_case_daily "
            "WHERE side IN ('红方','蓝方') GROUP BY side",
        )
        values = [i for i in res["issues"] if i["code"] == "VALUE_NOT_IN_DOMAIN"]
        self.assertEqual(len(values), 2)
        msg = values[0]["message"]
        self.assertIn("red", msg)
        self.assertIn("blue", msg)
        self.assertIn("红方", msg)
        self.assertEqual(values[0]["column"], "side")

    def test_valid_sql_with_alias_and_order_alias_passes(self):
        res = validator.validate_sql_against_schema(
            self.ctx,
            "SELECT side AS 阵营, SUM(sorties) AS 总架次 FROM airpower_case_daily "
            "WHERE side IN ('red','blue') GROUP BY side ORDER BY 总架次 DESC LIMIT 500",
        )
        self.assertTrue(res["checked"])
        self.assertEqual(res["issues"], [])

    def test_cte_and_subquery_resolved(self):
        sql = (
            "WITH x AS (SELECT side, airbase FROM airpower_case_daily) "
            "SELECT side, COUNT(*) AS c FROM x GROUP BY side"
        )
        res = validator.validate_sql_against_schema(self.ctx, sql)
        self.assertTrue(res["checked"])
        self.assertEqual(res["issues"], [])
        bad = "SELECT * FROM (SELECT side, airbase FROM airpower_case_daily) t WHERE t.not_exist = 1"
        res2 = validator.validate_sql_against_schema(self.ctx, bad)
        self.assertTrue(any(i["code"] == "UNKNOWN_COLUMN" for i in res2["issues"]))

    def test_ambiguous_column_join(self):
        sql = (
            "SELECT side, a.airbase FROM airpower_case_daily a "
            "JOIN mock_base b ON a.airbase = b.airbase"
        )
        res = validator.validate_sql_against_schema(self.ctx, sql)
        self.assertTrue(any(i["code"] == "AMBIGUOUS_COLUMN" for i in res["issues"]))

    def test_multi_cte_unqualified_column_not_ambiguous(self):
        """前序 CTE 的输出列与后序 CTE 的基表列同名时，后序 CTE 内无限定列不应判为歧义。"""
        sql = (
            "WITH daily_agg AS ("
            "SELECT side, airbase, SUM(sorties) AS sorties "
            "FROM airpower_case_daily GROUP BY side, airbase"
            "), base_agg AS ("
            "SELECT airbase, SUM(sorties) AS sorties "
            "FROM airpower_case_daily GROUP BY airbase"
            ") "
            "SELECT d.side, d.sorties FROM daily_agg d "
            "JOIN base_agg b ON d.airbase = b.airbase"
        )
        res = validator.validate_sql_against_schema(self.ctx, sql)
        self.assertTrue(res["checked"])
        self.assertEqual(res["issues"], [])

    def test_parse_failure_fails_open(self):
        res = validator.validate_sql_against_schema(self.ctx, "SELECT ((( FROM WHERE")
        self.assertFalse(res["checked"])
        self.assertEqual(res["issues"], [])

    def test_enum_sampling_cached_and_invalidated(self):
        ds.invalidate_enum_cache()
        ctx = HarnessCtx()
        v1 = ds.sample_column_values(ctx, "airpower_case_daily", "side")
        v2 = ds.sample_column_values(ctx, "airpower_case_daily", "side")
        self.assertEqual(v1, ["red", "blue"])
        self.assertEqual(v2, ["red", "blue"])
        self.assertEqual(len(ctx.executed), 1)
        ds.invalidate_enum_cache()
        ctx.execute("SELECT DISTINCT side FROM airpower_case_daily LIMIT 31")
        self.assertEqual(len(ctx.executed), 2)


class InteractiveFilterResultDrivenTests(unittest.TestCase):
    """结果列驱动的交互筛选字段识别测试（修复事故场景 faction 错配）。"""

    def setUp(self):
        ds.invalidate_enum_cache()
        self.ctx = HarnessCtx()

    def test_alias_column_matched_by_real_enum_values_and_local_filter(self):
        rows = [
            {"基地": "北岭基地", "阵营": "red", "战备完好率": 80.1},
            {"基地": "东湾基地", "阵营": "red", "战备完好率": 70.2},
            {"基地": "海门基地", "阵营": "blue", "战备完好率": 76.5},
        ]
        params = {"filterInteractive": True, "filter": "阵营", "filterOptions": ["红方", "蓝方"]}
        config = topic_api._infer_interactive_filter(
            self.ctx, params, rows, sql_tables=["airpower_case_daily"],
        )
        self.assertIsNotNone(config)
        # 字段取结果列名「阵营」，而不是语义字段 side/faction
        self.assertEqual(config["field"], "阵营")
        self.assertTrue(config["localFilter"])
        self.assertEqual([o["value"] for o in config["options"]], ["red", "blue"])
        self.assertEqual(config["label"], "阵营")

    def test_scoped_match_does_not_pick_other_table_field(self):
        # 只在 airpower_case_daily 内匹配时，不应命中 mock_aircraft.faction
        matched = topic_api._match_filter_field(
            self.ctx, "按阵营筛选", tables=["airpower_case_daily"],
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched[0].name, "side")
        self.assertEqual(matched[1], "airpower_case_daily")
        # 限定到不含阵营字段的无关表时匹配不到（或仅限该表）
        matched2 = topic_api._match_filter_field(
            self.ctx, "按阵营筛选", tables=["mock_nonexistent"],
        )
        self.assertIsNone(matched2)

    def test_requery_path_uses_real_enum_values(self):
        # SQL 把阵营聚合掉了：结果行不含筛选列 → 重查路径，候选值来自数据库真实取值
        rows = [{"基地": "北岭基地", "战备完好率": 80.1}]
        params = {"filterInteractive": True, "filter": "阵营"}
        config = topic_api._infer_interactive_filter(
            self.ctx, params, rows, sql_tables=["airpower_case_daily"],
        )
        self.assertIsNotNone(config)
        self.assertEqual(config["field"], "side")
        self.assertFalse(config["localFilter"])
        self.assertEqual([o["value"] for o in config["options"]], ["red", "blue"])


class GenerateSchemaRepairTests(unittest.TestCase):
    """生成链路：结构校验失败带证据修复，两轮不过返回 fatal 错误。"""

    def _call(self, responses, ctx):
        calls = []

        def fake_post(cfg, body, timeout=40):
            calls.append(body)
            content = responses[min(len(calls) - 1, len(responses) - 1)]
            return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}

        with patch.object(gen, "_load_llm_config",
                          return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(gen, "_post_llm", side_effect=fake_post):
            result = gen.generate_sql("统计各阵营出动架次", ctx)
        return result, calls

    def test_repair_success_after_wrong_column(self):
        ds.invalidate_enum_cache()
        ctx = HarnessCtx()
        bad = "```sql\nSELECT faction, SUM(sorties) AS total FROM airpower_case_daily GROUP BY faction\n```"
        good = "```sql\nSELECT side, SUM(sorties) AS total FROM airpower_case_daily GROUP BY side\n```"
        result, calls = self._call([bad, good], ctx)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(len(calls), 2)
        # 第二轮提示中包含事实证据（表可用字段 + 同名字段提示）
        second_prompt = calls[1]["messages"][0]["content"]
        self.assertIn("airpower_case_daily", second_prompt)
        self.assertIn("列 faction 不存在于表 airpower_case_daily", second_prompt)
        self.assertIn("side", result["sql"])

    def test_repair_value_domain_then_pass(self):
        ds.invalidate_enum_cache()
        ctx = HarnessCtx()
        bad = "```sql\nSELECT side, SUM(sorties) AS total FROM airpower_case_daily WHERE side IN ('红方','蓝方') GROUP BY side\n```"
        good = "```sql\nSELECT side, SUM(sorties) AS total FROM airpower_case_daily WHERE side IN ('red','blue') GROUP BY side\n```"
        result, calls = self._call([bad, good], ctx)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(len(calls), 2)
        self.assertIn("红方", calls[1]["messages"][0]["content"])

    def test_two_repairs_exhausted_returns_fatal_error(self):
        ds.invalidate_enum_cache()
        ctx = HarnessCtx()
        bad = "```sql\nSELECT faction FROM airpower_case_daily\n```"
        result, calls = self._call([bad, bad, bad, bad], ctx)
        self.assertFalse(result.get("ok"))
        self.assertTrue(result.get("fatal"))
        # 1 次初始 + 2 次修复
        self.assertEqual(len(calls), 3)
        self.assertIn("与数据库实际结构不一致", result["error"])
        self.assertIn("faction", result["error"])

    def test_factsheet_prompt_contains_real_values(self):
        ds.invalidate_enum_cache()
        ctx = HarnessCtx()
        captured = {}

        def fake_post(cfg, body, timeout=40):
            captured["system"] = body["messages"][0]["content"]
            return {"choices": [{"finish_reason": "stop",
                                 "message": {"content": "```sql\nSELECT side, COUNT(*) AS c FROM airpower_case_daily GROUP BY side\n```"}}]}

        with patch.object(gen, "_load_llm_config",
                          return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(gen, "_post_llm", side_effect=fake_post):
            result = gen.generate_sql("各阵营数据量", ctx)
        self.assertTrue(result.get("ok"), result)
        system_prompt = captured.get("system", "")
        self.assertIn("数据库事实", system_prompt)
        self.assertIn("[真实取值: red、blue]", system_prompt)


class _FakeFatalGenCtx(HarnessCtx):
    def __init__(self):
        super().__init__(rows=[{"side": "red", "total": 10}])


class ApiFatalHandlingTests(unittest.TestCase):
    """生成编排遇到 fatal 校验错误时直接报错，不再外层重试。"""

    def test_fatal_error_stops_retry(self):
        ctx = _FakeFatalGenCtx()
        fatal = {"ok": False, "sql": "SELECT faction FROM airpower_case_daily",
                 "error": "SQL 与数据库实际结构不一致（已自动修复 2 轮仍未通过）：列 faction 不存在",
                 "fatal": True}
        with patch.object(topic_api, "generate_sql", return_value=fatal) as mock_gen:
            block, err = topic_api._generate_via_sql(
                question="统计各阵营", ctx=ctx, query="统计各阵营",
                intent={"intentType": "new_block"}, params={},
                explicit_template="bar", memory_bundle=None,
                previous_block=None, previous_question="",
            )
        self.assertIsNone(block)
        self.assertIn("与数据库实际结构不一致", err)
        self.assertEqual(mock_gen.call_count, 1)


class RefreshZeroRowTests(unittest.TestCase):
    """刷新/筛选重查：0 行诊断重试，失败保留旧数据。"""

    def _block(self):
        return {
            "id": "blk_1", "type": "bar", "template": "bar", "title": "各基地战备完好率",
            "columns": ["side", "total"], "rows": [{"side": "red", "total": 10}],
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated",
                "sql": "SELECT side, SUM(sorties) AS total FROM airpower_case_daily WHERE side IN ('红方','蓝方') GROUP BY side",
                "question": "各阵营出动架次",
                "params": {},
                "schemaFingerprint": "sha1:v1",
                "resultMapping": {"template": "bar", "resultKind": "numeric"},
            },
        }

    def test_all_zero_rows_keeps_old_data(self):
        ctx = HarnessCtx(rows=[])
        with patch.object(topic_refresh, "resolve_context", return_value=ctx), \
                patch.object(topic_refresh, "generate_sql",
                             return_value={"ok": True, "sql": "SELECT side, SUM(sorties) AS total FROM airpower_case_daily GROUP BY side", "error": ""}) as mock_gen:
            res = topic_refresh.refresh_block(self._block())
        self.assertFalse(res["ok"])
        self.assertIn("0 行", res["error"])
        self.assertIn("保留原有数据", res["error"])
        self.assertEqual(mock_gen.call_count, 3)

    def test_filter_override_retries_with_diagnosis(self):
        ds.invalidate_enum_cache()
        ctx = HarnessCtx(rows=[])

        # 第二次执行返回数据
        exec_calls = {"count": 0}

        def fake_execute_meta(sql, timeout=30):
            exec_calls["count"] += 1
            if exec_calls["count"] == 1:
                return {"rows": [], "columns": [], "truncated": False}
            return {"rows": [{"side": "red", "total": 12}], "columns": [], "truncated": False}

        ctx.execute_meta = fake_execute_meta
        block = self._block()
        calls = []

        def fake_generate(question, ctx_arg, **kwargs):
            calls.append(kwargs)
            return {"ok": True, "sql": "SELECT side, SUM(sorties) AS total FROM airpower_case_daily WHERE side = 'red' GROUP BY side", "error": ""}

        with patch.object(topic_refresh, "resolve_context", return_value=ctx), \
                patch.object(topic_refresh, "generate_sql", side_effect=fake_generate):
            res = topic_refresh.refresh_block(block, {"field": "side", "value": "red"})
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["block"]["rows"][0]["side"], "red")
        # 第一次生成（筛选覆盖）+ 第二次 0 行修复生成
        self.assertEqual(len(calls), 2)
        self.assertIn("0 行", calls[1].get("previous_note") or "")


class CustomSqlZeroRowProtectionTests(unittest.TestCase):
    """自定义 SQL 返回 0 行时默认阻止覆盖原卡片。"""

    def _block(self):
        return {
            "id": "blk_1", "type": "bar", "template": "bar", "title": "测试",
            "columns": ["side"], "rows": [{"side": "red"}],
            "querySpec": {
                "databaseId": "db_test", "databaseName": "测试库",
                "sqlSource": "generated",
                "sql": "SELECT side FROM airpower_case_daily",
                "params": {},
                "resultMapping": {"template": "bar", "resultKind": "list"},
            },
        }

    def test_zero_rows_blocked_by_default_and_allowed_with_flag(self):
        ctx = HarnessCtx(rows=[])
        with patch.object(topic_block_detail, "resolve_context", return_value=ctx):
            updated, err = topic_block_detail.save_custom_sql(
                self._block(), "SELECT side FROM airpower_case_daily WHERE side = '红方'",
            )
        self.assertIsNone(updated)
        self.assertIn("EMPTY_RESULT", err)
        self.assertIn("0 行", err)
        with patch.object(topic_block_detail, "resolve_context", return_value=ctx):
            updated2, err2 = topic_block_detail.save_custom_sql(
                self._block(), "SELECT side FROM airpower_case_daily WHERE side = '红方'",
                allow_empty=True,
            )
        self.assertIsNotNone(updated2, err2)
        self.assertEqual(updated2["querySpec"]["sqlSource"], "custom")


if __name__ == "__main__":
    unittest.main()
