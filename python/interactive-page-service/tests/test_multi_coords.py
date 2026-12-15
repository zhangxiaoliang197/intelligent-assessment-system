"""P1 多坐标组测试：coordPairs 或字段角色 role=lng/lat 声明多组坐标时，各组成点或连成起终点线段。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.dimension_graph import TableSpec, annotated_geo_pair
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


def _role_resolver(cols, roles, semantic=None):
    """构造仅用字段角色声明坐标的解析器。"""
    spec = TableSpec(table="t", dataset_id="ds_x")
    spec.semantic = semantic or {}
    for col in cols:
        role = roles.get(col, "")
        spec.columns[col] = {
            "type": "decimal", "meaning": "",
            "semantic": {"role": role} if role else {},
        }
    return FieldResolver(spec, cols, "t")


class RoleCoordPairsTest(unittest.TestCase):
    """字段角色 role=lng/lat 多组配对：与 coordPairs 等价的起终点场景。"""

    COLS = ["route_id", "origin_lng", "origin_lat", "dest_lng", "dest_lat"]
    ROLES = {
        "origin_lng": "lng", "origin_lat": "lat",
        "dest_lng": "lng", "dest_lat": "lat",
    }
    ROW = {"route_id": "R1", "origin_lng": 113.1, "origin_lat": 23.0,
           "dest_lng": 114.4, "dest_lat": 23.1}

    def test_pairs_derived_from_roles(self):
        resolver = _role_resolver(self.COLS, self.ROLES)
        pairs = resolver.coord_pairs()
        self.assertEqual([(p[0], p[1], p[2]) for p in pairs], [
            ("origin", "origin_lng", "origin_lat"),
            ("dest", "dest_lng", "dest_lat"),
        ])
        self.assertEqual(resolver.annotated_coord_pair(), ("origin_lng", "origin_lat"))

    def test_points_per_group_from_roles(self):
        geo = researcher.build_geo_features(
            [self.ROW], self.COLS, "points", table_name="t",
            resolver=_role_resolver(self.COLS, self.ROLES))
        self.assertEqual(geo["kind"], "points")
        self.assertEqual(len(geo["points"]), 2)
        self.assertEqual({p.get("group") for p in geo["points"]}, {"origin", "dest"})

    def test_tracks_from_roles(self):
        geo = researcher.build_geo_features(
            [self.ROW], self.COLS, "tracks", table_name="t",
            resolver=_role_resolver(self.COLS, self.ROLES))
        self.assertEqual(geo["kind"], "tracks")
        self.assertEqual(len(geo["tracks"]), 1)
        self.assertEqual(len(geo["tracks"][0]["points"]), 2)

    def test_path_spec_from_to_uses_role_pairs(self):
        """from_to 必须使用注解配对结果：即使列名没有 _lng/_lat 后缀也能连线。"""
        cols = ["route_id", "from_lng", "from_lat", "to_lng", "to_lat"]
        roles = {"from_lng": "lng", "from_lat": "lat", "to_lng": "lng", "to_lat": "lat"}
        row = {"route_id": "R1", "from_lng": 113.1, "from_lat": 23.0,
               "to_lng": 114.4, "to_lat": 23.1}
        geo = researcher.build_geo_features(
            [row], cols, "points", table_name="t",
            resolver=_role_resolver(cols, roles, {"pathSpec": {"mode": "from_to"}}))
        self.assertEqual(geo["kind"], "tracks")
        points = geo["tracks"][0]["points"]
        self.assertEqual(len(points), 2)
        self.assertAlmostEqual(points[0]["lng"], 113.1)
        self.assertAlmostEqual(points[1]["lng"], 114.4)

    def test_mismatched_roles_use_valid_pair_and_warn(self):
        cols = ["origin_lng", "origin_lat", "dest_lng"]
        roles = {"origin_lng": "lng", "origin_lat": "lat", "dest_lng": "lng"}
        resolver = _role_resolver(cols, roles)
        self.assertEqual(resolver.coord_pairs(),
                         [("origin", "origin_lng", "origin_lat")])
        self.assertTrue(any("dest_lng" in note for note in resolver.notes))

    def test_ambiguous_roles_ignored_with_note(self):
        cols = ["a", "b", "c", "d"]
        roles = {"a": "lng", "b": "lat", "c": "lng", "d": "lat"}
        resolver = _role_resolver(cols, roles)
        self.assertEqual(resolver.coord_pairs(), [])
        self.assertTrue(any("无法配对" in note for note in resolver.notes))

    def test_no_pairs_with_path_spec_does_not_crash(self):
        cols = ["route_id", "a", "b"]
        row = {"route_id": "R1", "a": 1, "b": 2}
        geo = researcher.build_geo_features(
            [row], cols, "points", table_name="t",
            resolver=_role_resolver(cols, {}, {"pathSpec": {"mode": "from_to"}}))
        self.assertIn(geo["kind"], ("none", "points"))

    def test_annotated_geo_pair_primary_by_prefix(self):
        schema = {"fields": [
            {"name": "dest_lng", "semanticJson": '{"role":"lng"}'},
            {"name": "origin_lat", "semanticJson": '{"role":"lat"}'},
            {"name": "origin_lng", "semanticJson": '{"role":"lng"}'},
            {"name": "dest_lat", "semanticJson": '{"role":"lat"}'},
        ]}
        self.assertEqual(annotated_geo_pair(schema), ("origin_lng", "origin_lat"))


if __name__ == "__main__":
    unittest.main()
