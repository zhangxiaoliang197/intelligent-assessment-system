"""注解驱动的渐进式数据源上下文测试。

文件定位：qa-service 的单元测试，覆盖 agents/schema_context.py 的纯逻辑与缓存。

作用：
    校验 L0/L1/L2 摘要、相关性选表、预算截断、显式表名强命中与索引缓存，
    避免路由阶段一次性注入全部字段导致上下文膨胀。
"""
import asyncio
import os
import sys
import unittest
from unittest.mock import patch

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SERVICE_ROOT not in sys.path:
    sys.path.insert(0, SERVICE_ROOT)

import agents.schema_context as schema_context  # noqa: E402
from agents.schema_context import (  # noqa: E402
    FieldInfo,
    SchemaIndex,
    TableInfo,
    build_schema_brief_from_index,
)


def _field(name, meaning="", role="", category="", primary=False, annotated=True):
    """构造测试字段。"""
    return FieldInfo(
        name=name,
        meaning=meaning,
        role=role,
        category=category,
        is_primary=primary,
        annotated=annotated,
    )


def _index() -> SchemaIndex:
    """构造测试用数据源索引。"""
    case_table = TableInfo(
        dataset_id="ds_case",
        name="红蓝对抗-评估案例表",
        table_name="airpower_case",
        description="案例元信息：时间范围、区域、口径版本与数据来源。",
        entity_kind="task",
        event_time_column="start_date",
        annotated=True,
        fields=[
            _field("case_id", "案例编号", role="id", primary=True),
            _field("case_name", "案例名称", role="name"),
            _field("region", "区域", role="dimension"),
            _field("start_date", "开始日期", role="time"),
            _field("end_date", "结束日期", role="time"),
            _field("description", "案例描述", role="dimension"),
        ],
    )
    daily_table = TableInfo(
        dataset_id="ds_daily",
        name="红蓝对抗-日度评估事实表",
        table_name="airpower_case_daily",
        description="按日期/阵营/基地/机型记录出动、任务完成、战损、战备与雷达保障。",
        entity_kind="event",
        event_time_column="stat_date",
        annotated=True,
        fields=[
            _field("record_id", "记录号", role="id", primary=True),
            _field("side", "阵营", role="faction"),
            _field("airbase", "基地", role="dimension"),
            _field("aircraft_type", "机型", role="dimension"),
            _field("sorties", "出动架次", role="measure"),
            _field("mission_success_rate", "任务完成率", role="measure"),
            _field("losses", "战损数", role="measure"),
            _field("ready_rate", "战备完好率", role="measure"),
            _field("stat_date", "统计日期", role="time"),
        ],
    )
    aircraft_table = TableInfo(
        dataset_id="ds_aircraft",
        name="飞机档案",
        table_name="mock_aircraft",
        description="飞机档案与所属基地。",
        entity_kind="air",
        annotated=False,
        fields=[
            _field("aircraft_id", "飞机编号", role="id", primary=True),
            _field("aircraft_type", "机型", role="dimension"),
            _field("airbase", "所属基地", role="dimension"),
        ],
    )
    return SchemaIndex(
        database_id="db_1",
        tables=[case_table, daily_table, aircraft_table],
        indicators=[
            {"name": "制空权指数", "formula": "综合出动、任务完成、战损与保障"},
            {"name": "任务完成率", "formula": "成功架次 / 出动架次"},
        ],
        version="v1",
        loaded_at=0.0,
    )


class SchemaBriefTest(unittest.TestCase):
    """摘要生成测试。"""

    def test_relevant_tables_and_fields_are_selected(self):
        brief = build_schema_brief_from_index(
            "红蓝双方发生几次对抗，对第一次对抗进行分析",
            _index(),
        )
        self.assertIn("数据源概览", brief.text)
        self.assertIn("airpower_case", brief.text)
        self.assertIn("airpower_case_daily", brief.text)
        self.assertIn("案例", brief.text)
        self.assertIn("日度", brief.text)
        self.assertIn("side", brief.text)
        self.assertIn("sorties", brief.text)
        self.assertIn("losses", brief.text)
        self.assertGreater(brief.chars, 0)
        self.assertIn("airpower_case_daily", brief.analysis_hint)
        self.assertIn("sorties", brief.analysis_hint)
        self.assertIn("losses", brief.analysis_hint)
        self.assertIn("side", brief.analysis_hint)

    def test_explicit_table_name_wins(self):
        brief = build_schema_brief_from_index(
            "mock_aircraft 里有哪些飞机",
            _index(),
        )
        table_names = [item["tableName"] for item in brief.tables]
        self.assertIn("mock_aircraft", table_names)

    def test_budget_truncates_tables_and_fields(self):
        with patch.dict(
            os.environ,
            {
                "EVALUATION_SCHEMA_BRIEF_MAX_TABLES": "1",
                "EVALUATION_SCHEMA_BRIEF_MAX_FIELDS_PER_TABLE": "2",
                "EVALUATION_SCHEMA_BRIEF_MAX_CHARS": "700",
            },
        ):
            brief = build_schema_brief_from_index(
                "统计红蓝双方出动架次与战损",
                _index(),
            )
        self.assertLessEqual(brief.chars, 700)
        self.assertGreater(brief.truncated_fields, 0)

    def test_other_table_names_are_mentioned(self):
        with patch.dict(
            os.environ,
            {
                "EVALUATION_SCHEMA_BRIEF_MAX_TABLES": "1",
                "EVALUATION_SCHEMA_BRIEF_MAX_FIELDS_PER_TABLE": "5",
                "EVALUATION_SCHEMA_BRIEF_MAX_CHARS": "3000",
            },
        ):
            brief = build_schema_brief_from_index(
                "统计红蓝双方出动架次",
                _index(),
            )
        self.assertIn("其他表名", brief.text)


class ExportLoadTest(unittest.TestCase):
    """注解导出结构解析测试。"""

    def test_nested_export_data_is_parsed(self):
        payload = {
            "success": True,
            "data": {
                "schemas": [
                    {
                        "datasetId": "ds_case",
                        "datasetName": "红蓝对抗-评估案例表",
                        "tableName": "airpower_case",
                        "description": "案例元信息",
                        "semanticJson": '{"entityKind":"task","eventTimeColumn":"start_date"}',
                        "fields": [
                            {
                                "column": "case_id",
                                "annotation": "案例编号",
                                "businessMeaning": "案例编号",
                                "isPrimaryKey": True,
                            },
                            {
                                "column": "start_date",
                                "annotation": "开始日期",
                                "businessMeaning": "开始日期",
                            },
                        ],
                    }
                ],
                "indicators": [{"name": "制空权指数", "formula": "综合评估"}],
            },
        }
        with patch("agents.tools._api_get", return_value=payload):
            index = schema_context._load_index("db_1")
        self.assertEqual(1, len(index.tables))
        self.assertEqual("airpower_case", index.tables[0].table_name)
        self.assertEqual("task", index.tables[0].entity_kind)
        self.assertEqual("start_date", index.tables[0].event_time_column)
        self.assertEqual("案例编号", index.tables[0].fields[0].meaning)
        self.assertEqual("制空权指数", index.indicators[0]["name"])


class CacheTest(unittest.TestCase):
    """索引缓存测试。"""

    def test_second_request_uses_cache(self):
        calls = []

        def fake_load(database_id):
            calls.append(database_id)
            return _index()

        schema_context._CACHE.clear()
        schema_context._LOCKS.clear()
        with patch.object(schema_context, "_load_index", side_effect=fake_load):
            first = asyncio.run(
                schema_context.get_schema_brief("统计对抗次数", "db_1")
            )
            second = asyncio.run(
                schema_context.get_schema_brief("分析第一次对抗", "db_1")
            )
        self.assertTrue(first.text)
        self.assertTrue(second.text)
        self.assertEqual(["db_1"], calls)


class TokenTest(unittest.TestCase):
    """分词与粒度推断测试。"""

    def test_tokens_include_chinese_bigrams(self):
        tokens = schema_context._tokens("红蓝对抗")
        self.assertIn("红蓝", tokens)
        self.assertIn("对抗", tokens)

    def test_infer_grain(self):
        daily = TableInfo(dataset_id="", name="日度表", table_name="case_daily", description="按日记录")
        case = TableInfo(dataset_id="", name="案例表", table_name="case", description="案例元信息")
        self.assertEqual("日度", schema_context._infer_grain(daily))
        self.assertEqual("案例", schema_context._infer_grain(case))


if __name__ == "__main__":
    unittest.main()
