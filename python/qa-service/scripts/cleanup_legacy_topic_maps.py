"""文件定位：qa-service 专题定制旧专题记录清理脚本。
作用：原地图卡片已改为独立全屏地图页，本脚本扫描已保存专题 JSON，找出所有包含地图块
      （blocks 中存在 type == "map"）的旧专题记录；默认 dry-run 仅列出清单，
      传入 --apply 时先备份到专题目录下的备份文件夹，再直接删除这些旧专题记录文件。
说明：只清理专题存储目录中的旧专题 JSON，不动会话表与消息表（会话内地图图层保留，
      供地图页自动恢复）；执行前请确认清单元数据并保留备份。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

# 默认专题目录：qa-service/data/topics（与本脚本的上级目录结构保持一致）
DEFAULT_TOPIC_DIR = Path(__file__).resolve().parent.parent / "data" / "topics"


def _has_map_block(topic_file: Path) -> tuple[bool, dict]:
    """读取专题 JSON，判断 blocks 中是否存在 type == "map" 的地图块。"""
    try:
        with topic_file.open("r", encoding="utf-8") as fp:
            document = json.load(fp)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[跳过] 无法读取 {topic_file.name}: {exc}")
        return False, {}
    if not isinstance(document, dict):
        return False, {}
    blocks = document.get("blocks")
    if not isinstance(blocks, list):
        return False, document
    has_map = any(
        isinstance(block, dict) and str(block.get("type") or "") == "map"
        for block in blocks
    )
    return has_map, document


def _scan(topic_dir: Path) -> list[Path]:
    """扫描专题目录，返回所有含地图块的专题文件列表（按文件名排序）。"""
    if not topic_dir.exists():
        return []
    found: list[Path] = []
    for topic_file in sorted(topic_dir.glob("*.json")):
        if not topic_file.is_file():
            continue
        has_map, _ = _has_map_block(topic_file)
        if has_map:
            found.append(topic_file)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="清理包含旧地图卡片的已保存专题记录")
    parser.add_argument(
        "--dir",
        default=str(DEFAULT_TOPIC_DIR),
        help=f"专题 JSON 存储目录（默认：{DEFAULT_TOPIC_DIR}）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正执行删除（默认只列出待删清单，不删除任何文件）",
    )
    args = parser.parse_args()
    topic_dir = Path(args.dir).resolve()
    print(f"专题目录：{topic_dir}")
    targets = _scan(topic_dir)
    if not targets:
        print("未发现包含地图块的旧专题记录，无需清理。")
        return 0

    print(f"发现 {len(targets)} 条包含旧地图卡片的专题记录：")
    for topic_file in targets:
        has_map, document = _has_map_block(topic_file)
        if not has_map:
            continue
        title = str(document.get("title") or "未命名专题")
        created_at = str(document.get("createdAt") or "")
        print(f"  - {topic_file.name} | {title} | {created_at}")

    if not args.apply:
        print("当前为 dry-run（未删除任何文件）；确认清单无误后追加 --apply 执行删除。")
        return 0

    backup_dir = topic_dir / f"_deleted_map_topics_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    deleted = 0
    failed = 0
    for topic_file in targets:
        try:
            shutil.copy2(topic_file, backup_dir / topic_file.name)
            topic_file.unlink()
            deleted += 1
        except OSError as exc:
            failed += 1
            print(f"[失败] 删除 {topic_file.name} 出错：{exc}")
    print(f"清理完成：已删除 {deleted} 条，失败 {failed} 条。")
    print(f"备份目录：{backup_dir}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
