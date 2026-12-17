"""
文件定位：qa-service 测试文件，覆盖专题定制硬编码与截断治理方案新增能力。
作用：验证统一配置解析、多方言行数限制、语义版本指纹与 TTL、结果推断抽样与词表、
      路由结构化投影与输出截断重试、SQL 生成字段优先级与 token 截断重试、元数据 LRU 淘汰。
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_api  # noqa: E402
import topic_config  # noqa: E402
import topic_datasource as ds  # noqa: E402
import topic_intent_router as router_mod  # noqa: E402
import topic_result_infer as infer_mod  # noqa: E402
import topic_sql_generator as gen  # noqa: E402
import topic_refresh  # noqa: E402
from agents.session_context import fit_projection_json, project_topic_block  # noqa: E402
from topic_datasource import FieldSchema, SchemaIndex, TableSchema  # noqa: E402


class ConfigGovernanceTests(unittest.TestCase):
    """统一配置读取、校验与词表合并测试。"""

    def test_env_int_parses_and_falls_back_on_invalid_value(self):
        with patch.dict(os.environ, {"TOPIC_TEST_INT": "30"}, clear=False):
            self.assertEqual(topic_config._read_int("TOPIC_TEST_INT", 5), 30)
        with patch.dict(os.environ, {"TOPIC_TEST_INT": "abc"}, clear=False):
            self.assertEqual(topic_config._read_int("TOPIC_TEST_INT", 5), 5)
        with patch.dict(os.environ, {"TOPIC_TEST_INT": "0"}, clear=False):
            self.assertEqual(topic_config._read_int("TOPIC_TEST_INT", 5, minimum=1), 5)
        with patch.dict(os.environ, {"TOPIC_LEGACY_ALIAS": "9"}, clear=False):
            self.assertEqual(
                topic_config._read_int("TOPIC_NEW_NAME", 5, aliases=("TOPIC_LEGACY_ALIAS",)), 9,
            )

    def test_lexicon_default_and_external_file_merge(self):
        default_lex = topic_config.get_lexicon()
        self.assertIn("lng", default_lex["geo"]["lngTokens"])
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
            json.dump({"geo": {"lngTokens": ["west"]}, "nameColumns": ["custom_name"]}, fh, ensure_ascii=False)
            temp_path = fh.name
        try:
            with patch.object(topic_config, "TOPIC_LEXICON_PATH", temp_path):
                merged = topic_config.get_lexicon()
            self.assertIn("west", merged["geo"]["lngTokens"])
            self.assertIn("lng", merged["geo"]["lngTokens"])
            self.assertIn("custom_name", merged["nameColumns"])
        finally:
            os.unlink(temp_path)


class DialectLimitTests(unittest.TestCase):
    """多方言确定性行数限制测试。"""

    def test_wrap_query_with_limit_for_all_dialects(self):
        sql = "SELECT a, b FROM t ORDER BY a"
        self.assertEqual(ds.wrap_query_with_limit("mysql", sql, 10), f"{sql} LIMIT 10")
        self.assertEqual(ds.wrap_query_with_limit("postgresql", sql, 10), f"{sql} LIMIT 10")
        self.assertEqual(ds.wrap_query_with_limit("sqlite", sql, 10), f"{sql} LIMIT 10")
        self.assertEqual(
            ds.wrap_query_with_limit("sqlserver", sql, 10),
            f"SELECT TOP (10) * FROM ({sql}) AS _topic_limited",
        )
        self.assertEqual(
            ds.wrap_query_with_limit("oracle", sql, 10),
            f"SELECT * FROM ({sql}) WHERE ROWNUM <= 10",
        )
        self.assertEqual(
            ds.wrap_query_with_limit("dameng", sql, 10),
            f"SELECT * FROM ({sql}) WHERE ROWNUM <= 10",
        )

    def test_existing_limit_not_wrapped_twice(self):
        cases = [
            ("mysql", "SELECT * FROM t LIMIT 5"),
            ("postgresql", "SELECT * FROM t LIMIT 5"),
            ("oracle", "SELECT * FROM (SELECT * FROM t) WHERE ROWNUM <= 5"),
            ("sqlserver", "SELECT TOP (5) * FROM t"),
            ("sqlserver", "SELECT * FROM t ORDER BY a OFFSET 0 ROWS FETCH NEXT 5 ROWS ONLY"),
        ]
        for dialect, sql in cases:
            self.assertEqual(ds.wrap_query_with_limit(dialect, sql, 10), sql)

    def test_unsafe_sql_skips_wrapping(self):
        locked = "SELECT * FROM t FOR UPDATE"
        self.assertEqual(ds.wrap_query_with_limit("oracle", locked, 10), locked)
        self.assertEqual(ds.wrap_query_with_limit("sqlserver", locked, 10), locked)


class SchemaVersionTests(unittest.TestCase):
    """语义版本指纹与索引 TTL 测试。"""

    def _index(self, *, annotation: str = "", comment: str = "", semantic: dict | None = None) -> SchemaIndex:
        field = FieldSchema(
            name="stat_date", data_type="DATE", comment=comment,
            annotation=annotation, business_meaning="统计日期", role="time",
        )
        table = TableSchema(
            dataset_id="ds1", dataset_name="测试表", table_name="mock_stat",
            description="统计表", semantic=semantic or {"eventTimeColumn": "stat_date"},
            fields=[field],
        )
        return SchemaIndex(database_id="db", tables=[table])

    def test_version_changes_when_annotation_or_semantic_changes(self):
        base = self._index().version()
        self.assertEqual(len(base), 16)
        self.assertEqual(base, self._index().version())
        self.assertNotEqual(base, self._index(annotation="工作日统计").version())
        self.assertNotEqual(base, self._index(comment="统计日期（含节假日）").version())
        self.assertNotEqual(base, self._index(semantic={"eventTimeColumn": "other"}).version())

    def test_index_ttl_expiry_reloads_metadata(self):
        payload = {
            "success": True,
            "data": {"schemas": [{
                "datasetId": "ds1", "datasetName": "测试表", "tableName": "mock_stat",
                "fields": [{"column": "id", "dataType": "INT"}],
            }]},
        }
        with patch.object(topic_config, "TOPIC_INDEX_TTL_SECONDS", 0), \
                patch.object(ds, "_api_get", return_value=payload) as mock_get:
            ds.invalidate_index("db_ttl")
            ds.load_index("db_ttl")
            ds.load_index("db_ttl")
        self.assertEqual(mock_get.call_count, 2)
        ds.invalidate_index("db_ttl")


class ResultInferGovernanceTests(unittest.TestCase):
    """结果推断抽样、词表与截断信息测试。"""

    def test_numeric_detection_uses_configurable_sample_rows(self):
        rows = []
        for idx in range(60):
            rows.append({"区域": f"区{idx}", "数值": None if idx < 20 else idx})
        result = infer_mod.infer_generated_result(rows, None, "各区域数值")
        self.assertEqual(result.get("y_field"), "数值")
        self.assertEqual(result.get("result_kind"), "numeric")
        self.assertEqual(result.get("forced_template"), "bar")

    def test_name_column_role_and_custom_geo_token(self):
        rows = [{"west_pos": 120.1, "south_pos": 30.2, "custom_col": "A", "v": 1}]
        cols = ["west_pos", "south_pos", "custom_col", "v"]
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
            json.dump({"geo": {"lngTokens": ["west"], "latTokens": ["south"]}}, fh, ensure_ascii=False)
            temp_path = fh.name
        try:
            with patch.object(topic_config, "TOPIC_LEXICON_PATH", temp_path):
                lng = infer_mod._geo_kind("west_pos", role="", data_type="DECIMAL")
                lat = infer_mod._geo_kind("south_pos", role="", data_type="DECIMAL")
                name_col = infer_mod._pick_name_column(
                    cols, rows, "west_pos", "south_pos", {}, {"custom_col": "label"},
                )
        finally:
            os.unlink(temp_path)
        self.assertEqual(lng, "lng")
        self.assertEqual(lat, "lat")
        self.assertEqual(name_col, "custom_col")

    def test_route_type_column_sampling_beyond_thirty_rows(self):
        rows = []
        for idx in range(60):
            rows.append({
                "order_id": f"O{idx}", "order_type": "起点" if idx < 30 else "终点", "v": idx,
            })
        columns = ["order_id", "order_type", "v"]
        picked = infer_mod._pick_route_columns(
            columns, rows, None, None, None, {}, {},
        )
        self.assertEqual(picked.get("group"), "order_id")
        self.assertEqual(picked.get("type"), "order_type")

    def test_truncation_metadata_and_refresh_propagation(self):
        rows = [{"区域": f"区{idx}", "数值": idx} for idx in range(10)]
        result = infer_mod.infer_generated_result(rows, None, "各区域数值", max_rows=3)
        self.assertTrue(result.get("truncated"))
        self.assertEqual(result.get("truncatedLimit"), 3)
        self.assertEqual(result.get("truncatedReason"), infer_mod.TRUNCATED_REASON_ROW_LIMIT)
        self.assertEqual(result.get("maxRows"), 3)
        block = {
            "id": "blk1", "type": "bar", "template": "bar", "title": "测试",
            "querySpec": {"databaseId": "db", "sql": "SELECT 1", "params": {"dimension": ""}},
            "columns": ["区域", "数值"], "rows": [], "resultMapping": {},
        }
        updated = topic_refresh.apply_query_result(block, result)
        self.assertTrue(updated.get("truncated"))
        self.assertEqual(updated.get("truncatedReason"), infer_mod.TRUNCATED_REASON_ROW_LIMIT)
        self.assertEqual(updated.get("limits", {}).get("maxRows"), 3)

    def test_row_limit_resolves_params_first(self):
        self.assertEqual(infer_mod.resolve_row_limit("map", {"max_rows": 12}), 12)
        with patch.object(topic_config, "TOPIC_MAP_MAX_POINTS", 77), \
                patch.object(topic_config, "TOPIC_DEFAULT_MAX_ROWS", 33):
            self.assertEqual(infer_mod.resolve_row_limit("map", {}), 77)
            self.assertEqual(infer_mod.resolve_row_limit(None, {}), 33)


class RouterGovernanceTests(unittest.TestCase):
    """路由自由维度、中性提示词、结构化投影与截断重试测试。"""

    def test_parse_plan_free_dimension_filter_and_topn_clamp(self):
        candidates = router_mod.build_topic_candidates(True, True)
        raw = json.dumps({
            "intent": "new_block", "tool": "topic_sql_query",
            "dimension": "按品类", "filter": "线上渠道", "topN": 999, "confidence": 0.9,
            "normalizedQuestion": "按品类统计线上渠道订单",
        }, ensure_ascii=False)
        intent, errors = router_mod._parse_plan(raw, candidates, None, "原始问题")
        self.assertEqual(errors, [])
        self.assertEqual(intent.dimension, "品类")
        self.assertEqual(intent.filter, "线上渠道")
        self.assertEqual(intent.top_n, topic_config.TOPIC_TOP_N_MAX)
        self.assertTrue(intent.top_n_clamped)
        self.assertIn("filter", intent.to_dict())
        empty = json.dumps({"intent": "new_block", "tool": "topic_sql_query", "dimension": ""})
        intent2, _ = router_mod._parse_plan(empty, candidates, None, "原始问题")
        self.assertEqual(intent2.dimension, "")

    def test_prompts_are_neutral_without_military_examples(self):
        candidates = router_mod.build_topic_candidates(True, True)
        catalog = json.dumps([c.to_prompt_dict() for c in candidates], ensure_ascii=False)
        system = router_mod._build_system_prompt(candidates, True)
        for word in ("红方", "蓝方", "基地", "侦察机", "歼"):
            self.assertNotIn(word, catalog)
            self.assertNotIn(word, system)
        self.assertIn("规则辅助线索只是参考", system)

    def test_projection_is_valid_json_with_budget(self):
        block = {
            "id": "blk1", "type": "bar", "template": "bar", "title": "标题",
            "columns": [f"col_{i}" for i in range(40)] + ["lng", "lat"],
            "rows": [{"col_0": "x" * 50} for _ in range(10)],
            "querySpec": {
                "sql": "SELECT " + ", ".join(f"col_{i}" for i in range(200)) + " FROM t",
                "params": {"dimension": "区域", "topN": 5},
                "question": "问题",
            },
        }
        projection = project_topic_block(block, max_rows=3, sql_max_chars=100, max_columns=10)
        self.assertLessEqual(len(projection["columns"]), 10)
        self.assertGreater(projection.get("columnsOmitted", 0), 0)
        self.assertTrue(projection["sql"].endswith(topic_config.TRUNCATION_MARKER))
        self.assertIn("lng", projection["columns"])
        text = fit_projection_json(projection, 600)
        parsed = json.loads(text)
        self.assertIn("blockId", parsed)
        self.assertLessEqual(len(text), 700)

    def test_router_llm_retries_with_higher_max_tokens_on_length(self):
        cfg = {"apiKey": "k", "apiUrl": "http://example.invalid/v1", "model": "m"}
        bodies = []

        def fake_urlopen(req, timeout=0):
            body = json.loads(req.data.decode("utf-8"))
            bodies.append(body)
            payload = {
                "choices": [{
                    "finish_reason": "length" if len(bodies) == 1 else "stop",
                    "message": {"content": "{\"intent\": \"new_block\"}"},
                }],
            }
            resp = MagicMock()
            resp.__enter__.return_value.read.return_value = json.dumps(payload).encode("utf-8")
            return resp

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            content = router_mod._make_llm_call(cfg)("sys", "user")
        self.assertIn("new_block", content)
        self.assertEqual(len(bodies), 2)
        self.assertGreater(bodies[1]["max_tokens"], bodies[0]["max_tokens"])


class SqlGeneratorGovernanceTests(unittest.TestCase):
    """字段上下文优先级、轨迹加权条件与 token 截断重试测试。"""

    def test_wide_table_keeps_role_fields_and_marks_omission(self):
        fields = [FieldSchema(name=f"normal_{i}", data_type="VARCHAR", comment="普通字段") for i in range(65)]
        fields.append(FieldSchema(name="track_lng", data_type="DECIMAL", role="lng", comment="经度" + "长" * 200))
        fields.append(FieldSchema(name="track_lat", data_type="DECIMAL", role="lat", comment="纬度"))
        fields.append(FieldSchema(name="seq", data_type="INT", role="seq", comment="序号"))
        table = TableSchema(
            dataset_id="ds", dataset_name="宽表", table_name="wide_table",
            description="宽表描述", fields=fields,
        )
        block = gen._render_table_block(table)
        self.assertIn("track_lng", block)
        self.assertIn("track_lat", block)
        self.assertIn("seq", block)
        self.assertIn("因预算未展示", block)
        self.assertIn("…", block)

    def test_route_boost_requires_seq_track_key_and_geo_roles(self):
        fields = [
            FieldSchema(name="seq", role="seq"), FieldSchema(name="lng", role="lng"),
            FieldSchema(name="lat", role="lat"), FieldSchema(name="aircraft_id", role="id"),
        ]
        good = TableSchema(
            dataset_id="ds1", dataset_name="点位", table_name="pt_good",
            semantic={"trackGroupKey": ["aircraft_id"]}, fields=fields,
        )
        no_track = TableSchema(
            dataset_id="ds2", dataset_name="点位", table_name="pt_no_track",
            semantic={}, fields=fields,
        )
        self.assertGreater(
            gen._score_table(good, [], route_intent=True),
            gen._score_table(no_track, [], route_intent=True),
        )
        # 非轨迹意图不加权；缺少轨迹分组键的表即使是轨迹意图也不加权
        self.assertEqual(gen._score_table(good, [], route_intent=False), 0.0)
        self.assertEqual(gen._score_table(no_track, [], route_intent=True), 0.0)

    def test_generate_sql_retries_once_when_finish_reason_length(self):
        index = SchemaIndex(database_id="db", tables=[TableSchema(
            dataset_id="ds", dataset_name="测试", table_name="t",
            fields=[FieldSchema(name="id", data_type="INT", role="id")],
        )])
        ctx = SimpleNamespace(
            database_id="db", database_name="库", database_type="MySQL", dialect="mysql",
            index=lambda: index,
        )
        bodies = []

        def fake_post(cfg, body, timeout=40):
            bodies.append(body)
            return {
                "choices": [{
                    "finish_reason": "length" if len(bodies) == 1 else "stop",
                    "message": {"content": "```sql\nSELECT id FROM t\n```"},
                }],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }

        with patch.object(gen, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(gen, "_post_llm", side_effect=fake_post):
            res = gen.generate_sql("查询 id", ctx)
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(len(bodies), 2)
        self.assertGreater(bodies[1]["max_tokens"], bodies[0]["max_tokens"])
        self.assertIn("LIMIT", res["sql"])


class MetadataGovernanceTests(unittest.TestCase):
    """会话元数据 LRU 淘汰与布局上限测试。"""

    def test_lru_eviction_prefers_inactive_ids(self):
        mapping = {f"blk_{i}": i for i in range(5)}
        evicted = topic_api._evict_metadata_lru(
            mapping, 3, active_ids=["blk_1", "blk_2", "blk_3", "blk_4"], label="test",
        )
        self.assertNotIn("blk_0", mapping)
        self.assertEqual(len(mapping), 3)
        self.assertIn("blk_0", evicted)
        # 仍超限时按最旧顺序淘汰
        mapping2 = {"a": 1, "b": 2, "c": 3}
        topic_api._evict_metadata_lru(mapping2, 2, active_ids=["a", "b", "c"], label="test")
        self.assertNotIn("a", mapping2)
        self.assertEqual(len(mapping2), 2)

    def test_layout_normalization_respects_config_limit(self):
        layouts = {f"b{i}": {"x": 0, "y": 0, "w": 6, "h": 8} for i in range(5)}
        with patch.object(topic_config, "TOPIC_METADATA_MAX_BLOCKS", 2):
            normalized = topic_api._normalize_layout_map(layouts)
        self.assertEqual(len(normalized), 2)


if __name__ == "__main__":
    unittest.main()
