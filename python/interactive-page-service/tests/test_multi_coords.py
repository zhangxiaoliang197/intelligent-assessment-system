"""P1 多坐标组测试：coordPairs 声明多组坐标时，各组成点或连成起终点线段。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.dimension_graph import TableSpec
from agent.field_resolver import FieldResolver
from agent import researcher


def _resolver(cols, table, semantic):
    spec = TableSpec(table=table, dataset_id="ds_x")
    spec.semantic = semantic or {}
    return FieldResolver(spec, cols, table)


class MultiCoordPairsTest(unittest.TestCase):

    COLS = ["track_id", "origin_lng", "origin_lat", "dest_lng", "dest_lat"]
    ROW = {"track_id": "T1", "origin_lng": 113.1, "origin_lat": 23.0,
           "dest_lng": 114.4, "dest_lat": 23.1}
    SEM = {"coordPairs": [
        {"name": "起点", "lngColumn": "origin_lng", "latColumn": "origin_lat"},
        {"name": "终点", "lngColumn": "dest_lng", "latColumn": "dest_lat"},
    ]}

    def test_points_per_group(self):
        geo = researcher.build_geo_features([self.ROW], self.COLS, "points", table_name="t",
                                            resolver=_resolver(self.COLS, "t", self.SEM))
        self.assertEqual(geo["kind"], "points")
        self.assertEqual(len(geo["points"]), 2)
        groups = {p.get("group") for p in geo["points"]}
        self.assertEqual(groups, {"起点", "终点"})
        self.assertTrue(all(p.get("groupColor") for p in geo["points"]))

    def test_tracks_from_to(self):
        geo = researcher.build_geo_features([self.ROW], self.COLS, "tracks", table_name="t",
                                            resolver=_resolver(self.COLS, "t", self.SEM))
        self.assertEqual(geo["kind"], "tracks")
        self.assertEqual(len(geo["tracks"]), 1)
        self.assertEqual(len(geo["tracks"][0]["points"]), 2)

    def test_single_pair_unchanged(self):
        cols = ["track_id", "origin_lng", "origin_lat"]
        row = {"track_id": "T1", "origin_lng": 113.1, "origin_lat": 23.0}
        geo = researcher.build_geo_features([row], cols, "points", table_name="t",
                                            resolver=FieldResolver(None, cols, "t"))
        self.assertEqual(geo["kind"], "points")
        self.assertEqual(len(geo["points"]), 1)
        self.assertIsNone(geo["points"][0].get("group"))


if __name__ == "__main__":
    unittest.main()
