"""文件定位：qa-service 旧专题记录清理脚本测试。
作用：验证 cleanup_legacy_topic_maps.py 能识别含地图块的旧专题并仅删除这些记录，
      同时保留不含地图块的新专题记录，且删除前生成备份文件。
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVICE_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = SERVICE_ROOT / "scripts" / "cleanup_legacy_topic_maps.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("cleanup_legacy_topic_maps", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class CleanupLegacyTopicMapsTest(unittest.TestCase):
    def test_scan_finds_only_topics_with_map_block(self):
        module = _load_script()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tpc_map.json").write_text(json.dumps({
                "id": "tpc_map", "title": "旧地图专题",
                "blocks": [{"id": "b1", "type": "map"}, {"id": "b2", "type": "bar"}],
            }, ensure_ascii=False), encoding="utf-8")
            (root / "tpc_new.json").write_text(json.dumps({
                "id": "tpc_new", "title": "无地图专题",
                "blocks": [{"id": "b3", "type": "bar"}],
            }, ensure_ascii=False), encoding="utf-8")
            found = module._scan(root)
            self.assertEqual([p.name for p in found], ["tpc_map.json"])

    def test_apply_deletes_map_topics_and_backs_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            map_topic = root / "tpc_map.json"
            map_topic.write_text(json.dumps({
                "id": "tpc_map", "title": "旧地图专题",
                "blocks": [{"id": "b1", "type": "map"}],
            }, ensure_ascii=False), encoding="utf-8")
            new_topic = root / "tpc_new.json"
            new_topic.write_text(json.dumps({
                "id": "tpc_new", "title": "无地图专题",
                "blocks": [{"id": "b2", "type": "bar"}],
            }, ensure_ascii=False), encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            result = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--dir", str(root), "--apply"],
                capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(map_topic.exists())
            self.assertTrue(new_topic.exists())
            backups = list(root.glob("_deleted_map_topics_backup_*"))
            self.assertEqual(len(backups), 1)
            self.assertTrue((backups[0] / "tpc_map.json").exists())


if __name__ == "__main__":
    unittest.main()
