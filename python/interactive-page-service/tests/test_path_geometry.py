"""P2 通用轨迹几何解析测试。

覆盖数据集 pathSpec 的四种模式：JSON 点数组 / WKT / GeoJSON / 起终点连线，
并确认未声明 pathSpec 时行为不变（零回归）。
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.dimension_graph import TableSpec
from agent.field_resolver import FieldResolver
from agent import researcher


def _resolver(cols, table, path_spec):
    spec = TableSpec(table=table, dataset_id="ds_x")
    spec.semantic = {"pathSpec": path_spec}
    return FieldResolver(spec, cols, table)


class PathGeometryTest(unittest.TestCase):

    def test_json_array(self):
        cols = ["track_id", "waypoints_json"]
        rows = [{"track_id": "T1", "waypoints_json": json.dumps([
            {"seq": 1, "lng": 120.1, "lat": 30.1, "city": "A"},
            {"seq": 2, "lng": 120.2, "lat": 30.2, "city": "B"},
        ])}]
        spec = {"mode": "json_array", "column": "waypoints_json",
                "pointKeys": {"lng": "lng", "lat": "lat", "seq": "seq", "label": "city"}}
        geo = researcher.build_geo_features(rows, cols, "points", table_name="t",
                                            resolver=_resolver(cols, "t", spec))
        self.assertEqual(geo["kind"], "tracks")
        self.assertEqual(len(geo["tracks"]), 1)
        self.assertEqual(len(geo["tracks"][0]["points"]), 2)

    def test_wkt(self):
        cols = ["track_id", "geom"]
        rows = [{"track_id": "W1", "geom": "LINESTRING (120.1 30.1, 120.2 30.2, 120.3 30.0)"}]
        geo = researcher.build_geo_features(rows, cols, "points", table_name="t",
                                            resolver=_resolver(cols, "t", {"mode": "wkt", "column": "geom"}))
        self.assertEqual(geo["kind"], "tracks")
        self.assertEqual(len(geo["tracks"][0]["points"]), 3)

    def test_geojson(self):
        cols = ["track_id", "geom"]
        rows = [{"track_id": "G1", "geom": json.dumps(
            {"type": "LineString", "coordinates": [[121.1, 31.1], [121.2, 31.2]]})}]
        geo = researcher.build_geo_features(rows, cols, "points", table_name="t",
                                            resolver=_resolver(cols, "t", {"mode": "geojson", "column": "geom"}))
        self.assertEqual(geo["kind"], "tracks")
        self.assertEqual(len(geo["tracks"][0]["points"]), 2)

    def test_from_to(self):
        cols = ["track_id", "origin_lng", "origin_lat", "dest_lng", "dest_lat"]
        rows = [{"track_id": "F1", "origin_lng": 113.1, "origin_lat": 23.0,
                 "dest_lng": 114.4, "dest_lat": 23.1}]
        geo = researcher.build_geo_features(rows, cols, "points", table_name="t",
                                            resolver=_resolver(cols, "t", {"mode": "from_to"}))
        self.assertEqual(geo["kind"], "tracks")
        self.assertEqual(len(geo["tracks"][0]["points"]), 2)

    def test_no_path_spec_unchanged(self):
        cols = ["track_id"]
        rows = [{"track_id": "X"}]
        geo = researcher.build_geo_features(rows, cols, "points", table_name="t",
                                            resolver=FieldResolver(None, cols, "t"))
        self.assertEqual(geo["kind"], "none")


if __name__ == "__main__":
    unittest.main()
