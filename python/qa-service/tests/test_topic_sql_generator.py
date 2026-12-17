"""
文件定位：qa-service 测试文件，覆盖专题定制 SQL 生成器的候选表选择与轨迹提示词。
作用：验证大表数量下不再固定截断 15 张表、轨迹同义词与序号表加权生效、
      表头语义摘要与轨迹取数约束提示词正确注入大模型。
"""
import json
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import topic_sql_generator as gen  # noqa: E402
from topic_datasource import FieldSchema, SchemaIndex, TableSchema  # noqa: E402


def _field(name: str, role: str = "", comment: str = "", dtype: str = "VARCHAR") -> FieldSchema:
    """构造测试字段。"""
    return FieldSchema(name=name, data_type=dtype, comment=comment, role=role)


def _build_index() -> SchemaIndex:
    """构造包含侦察事件表、航迹点表与 14 张填充表的索引（共 16 张）。"""
    recon_event = TableSchema(
        dataset_id="ds_recon",
        dataset_name="侦察发现",
        table_name="mock_recon_event",
        description="侦察发现（单次侦察发现点，每架飞机通常仅一条；展示连续轨迹请使用我方航迹点）",
        semantic={"trackGroupKey": ["aircraft_id"], "eventTimeColumn": "event_time"},
        fields=[
            _field("aircraft_id", role="id", comment="侦察机编号"),
            _field("aircraft_name", comment="侦察机呼号"),
            _field("event_time", role="time", comment="侦察机活动时间"),
            _field("event_lng", role="lng", comment="发现地点经度"),
            _field("event_lat", role="lat", comment="发现地点纬度"),
        ],
    )
    track_point = TableSchema(
        dataset_id="ds_track",
        dataset_name="我方航迹点",
        table_name="mock_track_point",
        description="我方航迹点",
        semantic={
            "entityKind": "air",
            "trackGroupKey": ["aircraft_id", "mission_id"],
            "eventTimeColumn": "record_time",
            "geometry": {"lngColumn": "track_lng", "latColumn": "track_lat"},
        },
        fields=[
            _field("aircraft_id", role="id", comment="飞机编号"),
            _field("mission_id", role="id", comment="所属任务编号"),
            _field("seq", role="seq", comment="航迹点序号", dtype="INT"),
            _field("track_lng", role="lng", comment="经度", dtype="DECIMAL"),
            _field("track_lat", role="lat", comment="纬度", dtype="DECIMAL"),
            _field("faction", comment="阵营（红方/蓝方）"),
            _field("record_time", role="time", comment="记录时间"),
        ],
    )
    tables = [recon_event, track_point]
    for idx in range(14):
        tables.append(TableSchema(
            dataset_id=f"ds_fill_{idx}",
            dataset_name=f"填充表{idx}",
            table_name=f"mock_fill_{idx:02d}",
            description="填充数据集",
            fields=[_field("id", role="id"), _field("value", role="measure", dtype="DECIMAL")],
        ))
    return SchemaIndex(database_id="db_test", tables=tables)


class TopicSqlGeneratorTableContextTests(unittest.TestCase):
    """候选表上下文与轨迹提示词测试。"""

    def test_table_context_keeps_track_point_for_trajectory_question(self):
        index = _build_index()
        text, count = gen._table_context(index, "在地图上展示红方侦察机的轨迹", "")
        self.assertIn("mock_track_point", text)
        self.assertIn("mock_recon_event", text)
        self.assertEqual(count, 16)
        # 航迹点表应排在侦察事件表之前，并展示轨迹分组键与经纬度语义
        self.assertLess(text.index("### 表: mock_track_point"), text.index("### 表: mock_recon_event"))
        header = text[text.index("### 表: mock_track_point"):]
        self.assertIn("轨迹分组键=aircraft_id,mission_id", header)
        self.assertIn("经纬度列=track_lng,track_lat", header)
        self.assertIn("[角色: seq]", header)

    def test_table_context_no_longer_caps_at_fifteen_tables(self):
        index = _build_index()
        # 非轨迹问题也应把 16 张表纳入预算范围内
        _, count = gen._table_context(index, "随便看看数据", "")
        self.assertEqual(count, 16)

    def test_query_tokens_expand_trajectory_synonyms_and_chinese_ngrams(self):
        tokens = gen._query_tokens("在地图上展示红方侦察机的轨迹")
        self.assertIn("航迹", tokens)
        self.assertIn("航线", tokens)
        self.assertIn("红方", tokens)
        self.assertIn("侦察", tokens)

    def test_track_point_scores_higher_than_recon_event_for_route_intent(self):
        index = _build_index()
        tokens = gen._query_tokens("在地图上展示红方侦察机的轨迹")
        by_name = {t.table_name: t for t in index.tables}
        track_score = gen._score_table(by_name["mock_track_point"], tokens, route_intent=True)
        recon_score = gen._score_table(by_name["mock_recon_event"], tokens, route_intent=True)
        self.assertGreater(track_score, recon_score)

    def test_generate_sql_prompt_contains_route_guard_and_track_table(self):
        index = _build_index()
        ctx = SimpleNamespace(
            database_id="db_test",
            database_name="测试库",
            database_type="MySQL",
            dialect="mysql",
            index=lambda: index,
        )
        captured = {}

        def fake_post(cfg, body, timeout=40):
            captured["system"] = body["messages"][0]["content"]
            return {"choices": [{"message": {"content": "```sql\nSELECT aircraft_id, seq, track_lng, track_lat FROM mock_track_point\n```"}}]}

        with patch.object(gen, "_load_llm_config", return_value={"apiKey": "k", "apiUrl": "u", "model": "m"}), \
                patch.object(gen, "_post_llm", side_effect=fake_post):
            gen.generate_sql(
                "在地图上展示红方侦察机的轨迹",
                ctx,
                chart_hint="map",
            )
        system_prompt = captured.get("system", "")
        self.assertIn("mock_track_point", system_prompt)
        self.assertIn("禁止使用单次事件/告警表", system_prompt)
        self.assertIn("外层 SELECT 必须保留这些列", system_prompt)


if __name__ == "__main__":
    unittest.main()
