"""语义视图 / 实体组筛选测试。

定位：覆盖 semantic_view、group_filter、researcher 按组筛选/按组串轨/降级/attrs 与 Planner 目录输出；
作用：确保多实体组（攻击方/被攻击方）数据能按用户问题只展示指定组，且注解属性完整透出。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent import group_filter, prompts, researcher, semantic_view
from agent.dimension_graph import TableSpec
from agent.field_resolver import FieldResolver


def _schema():
    """构造含攻击方/被攻击方两套坐标与高度的导出 schema。"""
    fields = [
        ("KILLER_LNG", "decimal", "攻击方经度", {"role": "lng"}),
        ("KILLER_LAT", "decimal", "攻击方纬度", {"role": "lat"}),
        ("KILLER_ALT", "int", "攻击方高度", {"role": "altitude", "unit": "m"}),
        ("KILLER_STATUS", "varchar", "攻击方状态",
         {"role": "status", "values": {"命中": "destroyed"}}),
        ("VICTIM_LNG", "decimal", "被攻击方经度", {"role": "lng"}),
        ("VICTIM_LAT", "decimal", "被攻击方纬度", {"role": "lat"}),
        ("VICTIM_ALT", "int", "被攻击方高度", {"role": "altitude", "unit": "m"}),
        ("EVENT_TIME", "datetime", "事件时间", {"role": "time"}),
    ]
    import json
    return {
        "datasetId": "ds_kill",
        "datasetName": "空战对抗事件",
        "tableName": "air_combat_event",
        "description": "记录攻击方与被攻击方位置的对抗事件表",
        "semanticJson": json.dumps({"entityKind": "event"}, ensure_ascii=False),
        "fields": [{
            "column": col, "type": dtype, "businessMeaning": meaning,
            "semanticJson": json.dumps(sem, ensure_ascii=False),
        } for col, dtype, meaning, sem in fields],
    }


def _spec(extra_semantic=None):
    """构造与 _schema 对应的 TableSpec。"""
    schema = _schema()
    spec = TableSpec(table="air_combat_event", dataset_id="ds_kill")
    spec.semantic = {"entityKind": "event", **(extra_semantic or {})}
    import json
    for item in schema["fields"]:
        spec.columns[item["column"]] = {
            "type": item["type"],
            "meaning": item["businessMeaning"],
            "pk": False,
            "semantic": json.loads(item["semanticJson"]),
        }
    return spec


class SemanticViewTest(unittest.TestCase):

    def test_groups_labels_attrs_and_fields(self):
        view = semantic_view.build_semantic_view(_schema())
        groups = {g["key"]: g for g in view["groups"]}
        self.assertEqual(sorted(groups), ["killer", "victim"])
        self.assertEqual(groups["killer"]["label"], "攻击方")
        self.assertEqual(groups["victim"]["label"], "被攻击方")
        self.assertIn("攻击方", groups["killer"]["aliases"])
        self.assertEqual(view["fields"]["KILLER_ALT"]["groupKey"], "killer")
        self.assertEqual(view["fields"]["KILLER_ALT"]["unit"], "m")
        self.assertEqual(view["fields"]["VICTIM_ALT"]["groupLabel"], "被攻击方")
        self.assertEqual(view["valueLabels"]["KILLER_STATUS"], {"命中": "destroyed"})
        # 全局字段保留注解（事件时间不归属任何实体组）
        self.assertEqual([f["column"] for f in view["globalFields"]], ["EVENT_TIME"])
        attrs = semantic_view.build_attrs(
            view, {"KILLER_ALT": 8000, "KILLER_STATUS": "命中", "EVENT_TIME": "2026-07-15 08:00:00"},
            "killer")
        by_key = {item["key"]: item for item in attrs}
        self.assertEqual(by_key["KILLER_ALT"]["label"], "攻击方高度")
        self.assertEqual(by_key["KILLER_ALT"]["unit"], "m")
        self.assertEqual(by_key["KILLER_STATUS"]["canonicalValue"], "destroyed")
        self.assertIn("EVENT_TIME", by_key)
        self.assertNotIn("VICTIM_ALT", by_key)

    def test_resolve_groups_by_key_and_label(self):
        view = semantic_view.build_semantic_view(_schema())
        self.assertEqual(
            [g["key"] for g in semantic_view.resolve_groups(view, ["killer"])], ["killer"])
        self.assertEqual(
            [g["key"] for g in semantic_view.resolve_groups(view, ["被攻击方"])], ["victim"])
        self.assertEqual(len(semantic_view.resolve_groups(view, None)), 2)

    def test_multi_groups_have_distinct_colors(self):
        """多实体组才分配组色，且各组颜色互不相同。"""
        view = semantic_view.build_semantic_view(_schema())
        colors = [g["color"] for g in view["groups"]]
        self.assertTrue(all(colors))
        self.assertEqual(len(set(colors)), len(colors))

    def test_single_group_has_no_group_color(self):
        """单坐标组不写 groupColor，避免压过阵营色/类型色导致整页同色。"""
        import json
        schema = {
            "datasetId": "ds_single", "tableName": "single_point",
            "semanticJson": "{}",
            "fields": [
                {"column": "lon", "type": "decimal", "businessMeaning": "经度",
                 "semanticJson": json.dumps({"role": "lng"})},
                {"column": "lat", "type": "decimal", "businessMeaning": "纬度",
                 "semanticJson": json.dumps({"role": "lat"})},
            ],
        }
        view = semantic_view.build_semantic_view(schema)
        self.assertEqual(len(view["groups"]), 1)
        self.assertEqual(view["groups"][0]["color"], "")


class GroupFilterTest(unittest.TestCase):

    def test_only_attacker_or_victim(self):
        view = semantic_view.build_semantic_view(_schema())
        self.assertEqual(group_filter.resolve_group_filter("只看攻击方的位置", view)[0], ["killer"])
        # “被攻击方”包含“攻击方”子串，不能误命中 killer
        self.assertEqual(group_filter.resolve_group_filter("只看被攻击方的位置", view)[0], ["victim"])
        both, _ = group_filter.resolve_group_filter("对比攻击方和被攻击方的态势", view)
        self.assertEqual(both, ["killer", "victim"])

    def test_generic_query_does_not_filter(self):
        view = semantic_view.build_semantic_view(_schema())
        self.assertEqual(group_filter.resolve_group_filter("最近整体态势如何", view)[0], [])


class ResearcherGroupTest(unittest.TestCase):

    COLS = ["KILLER_LNG", "KILLER_LAT", "KILLER_ALT", "KILLER_STATUS",
            "VICTIM_LNG", "VICTIM_LAT", "VICTIM_ALT", "EVENT_TIME"]
    ROW = {
        "KILLER_LNG": 120.0, "KILLER_LAT": 30.0, "KILLER_ALT": 8000,
        "KILLER_STATUS": "命中", "VICTIM_LNG": 121.0, "VICTIM_LAT": 31.0,
        "VICTIM_ALT": 5000, "EVENT_TIME": "2026-07-15 08:00:00",
    }

    def _resolver(self, extra_semantic=None):
        spec = _spec(extra_semantic)
        return FieldResolver(spec, self.COLS, "air_combat_event")

    def test_group_filter_points_only_selected_group(self):
        geo = researcher.build_geo_features(
            [dict(self.ROW)], self.COLS, "points", table_name="air_combat_event",
            resolver=self._resolver(), group_filter=["killer"])
        self.assertEqual(geo["kind"], "points")
        self.assertEqual(len(geo["units"]), 1)
        unit = geo["units"][0]
        self.assertEqual(unit["groupKey"], "killer")
        self.assertEqual(unit["groupLabel"], "攻击方")
        self.assertEqual(unit["alt"], 8000)
        attrs = {item["key"]: item for item in unit["attrs"]}
        self.assertEqual(attrs["KILLER_ALT"]["label"], "攻击方高度")
        self.assertEqual(attrs["KILLER_ALT"]["unit"], "m")
        self.assertNotIn("VICTIM_ALT", attrs)

    def test_tracks_split_per_group_with_time(self):
        cols = ["EVENT_TIME", "MISSION_ID", "KILLER_LNG", "KILLER_LAT", "KILLER_ALT",
                "VICTIM_LNG", "VICTIM_LAT", "VICTIM_ALT"]
        spec = _spec({"trackGroupKey": ["MISSION_ID"]})
        rows = [
            {"EVENT_TIME": "2026-07-15 08:00:00", "MISSION_ID": "M1",
             "KILLER_LNG": 120.0, "KILLER_LAT": 30.0, "KILLER_ALT": 8000,
             "VICTIM_LNG": 121.0, "VICTIM_LAT": 31.0, "VICTIM_ALT": 5000},
            {"EVENT_TIME": "2026-07-15 08:10:00", "MISSION_ID": "M1",
             "KILLER_LNG": 120.2, "KILLER_LAT": 30.2, "KILLER_ALT": 8200,
             "VICTIM_LNG": 121.2, "VICTIM_LAT": 31.2, "VICTIM_ALT": 5200},
        ]
        resolver = FieldResolver(spec, cols, "air_combat_event")
        geo = researcher.build_geo_features(
            rows, cols, "tracks", table_name="air_combat_event", resolver=resolver)
        self.assertEqual(geo["kind"], "tracks")
        by_group = {t["groupKey"]: t for t in geo["tracks"]}
        self.assertEqual(sorted(by_group), ["killer", "victim"])
        self.assertEqual(by_group["killer"]["points"][0]["alt"], 8000)
        self.assertEqual(by_group["victim"]["points"][0]["alt"], 5000)
        self.assertTrue(by_group["killer"]["id"].startswith("killer::"))
        # 只取被攻击方轨迹
        geo_killer = researcher.build_geo_features(
            rows, cols, "tracks", table_name="air_combat_event",
            resolver=resolver, group_filter=["killer"])
        self.assertEqual(len(geo_killer["tracks"]), 1)
        self.assertEqual(geo_killer["tracks"][0]["groupKey"], "killer")

    def test_tracks_without_time_downgrades_to_points(self):
        geo = researcher.build_geo_features(
            [dict(self.ROW)], self.COLS, "tracks", table_name="air_combat_event",
            resolver=self._resolver())
        self.assertEqual(geo["kind"], "points")
        self.assertEqual({u["groupKey"] for u in geo["units"]}, {"killer", "victim"})
        self.assertTrue(any("无法按组分别串联轨迹" in w for w in geo.get("_warnings", [])))


class PromptContextTest(unittest.TestCase):

    def test_catalog_contains_entity_groups_and_field_tags(self):
        meta = {
            "success": True,
            "data": {"schemas": [_schema()]},
            "_profiles": {"byId": {}},
        }
        text = prompts.format_meta_catalog(meta)
        self.assertIn("实体分组", text)
        self.assertIn("组键=killer", text)
        self.assertIn("攻击方", text)
        self.assertIn("角色=altitude", text)
        self.assertIn("单位=m", text)

    def test_bundle_view_carries_semantic_view(self):
        view = semantic_view.build_semantic_view(_schema())
        bundle = {"question": "q", "datasets": [{
            "id": "q1", "name": "d", "mode": "detail", "columns": ["KILLER_LNG"],
            "rows": [], "geo": {"kind": "points"},
            "geoFeatures": {"tracks": [], "units": [], "points": [], "circles": []},
            "semanticView": semantic_view.compact_view(view),
            "valueLabels": view.get("valueLabels") or {},
            "groupFilter": {"groups": [{"key": "killer", "label": "攻击方"}], "source": "planner"},
        }]}
        view_out = prompts._bundle_view(bundle, 3)
        ds = view_out["datasets"][0]
        self.assertIn("semanticView", ds)
        self.assertEqual(ds["semanticView"]["groups"][0]["key"], "killer")
        self.assertEqual(ds["groupFilter"]["groups"][0]["label"], "攻击方")


if __name__ == "__main__":
    unittest.main()
