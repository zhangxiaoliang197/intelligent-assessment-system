from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from document_preview import MAX_PREVIEW_CHARS, document_preview


class DocumentPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.uploads = Path(self.temp.name) / "uploads"
        self.uploads.mkdir()

    def test_reads_original_markdown_from_migrated_path(self):
        filename = "kb_test_维护日志.md"
        content = "# 设备维护\n\n已完成每日巡检。"
        (self.uploads / filename).write_text(content, encoding="utf-8-sig")
        result = document_preview({"id": "kb_test", "file_path": "D:\\previous\\uploads\\" + filename}, self.uploads, [])
        self.assertEqual(result, {"content": content, "format": "markdown", "source": "original", "truncated": False})

    def test_missing_original_falls_back_to_own_chunks_only(self):
        chunks = [
            SimpleNamespace(doc_id="kb_other", text="其他文档"),
            SimpleNamespace(doc_id="kb_test", text="第一段"),
            SimpleNamespace(doc_id="kb_test", text="第二段"),
        ]
        result = document_preview({"id": "kb_test", "file_path": "/old/kb_test_维护日志.md"}, self.uploads, chunks)
        self.assertEqual(result, {"content": "第一段\n\n第二段", "format": "text", "source": "indexed", "truncated": False})

    def test_does_not_read_other_files_or_a_path_outside_uploads(self):
        (Path(self.temp.name) / "kb_test_note.md").write_text("外部文件", encoding="utf-8")
        (self.uploads / "kb_other_note.md").write_text("其他文档", encoding="utf-8")
        for path in ("../kb_test_note.md", str(self.uploads / "kb_other_note.md")):
            with self.subTest(path=path):
                result = document_preview({"id": "kb_test", "file_path": path}, self.uploads, [])
                self.assertEqual(result["source"], "unavailable")

    def test_limits_long_mixed_width_text(self):
        original = self.uploads / "kb_test_维护.txt"
        original.write_text("巡检🧰" * MAX_PREVIEW_CHARS, encoding="utf-8")
        result = document_preview({"id": "kb_test", "file_path": str(original)}, self.uploads, [])
        self.assertEqual(result["source"], "original")
        self.assertEqual(len(result["content"]), MAX_PREVIEW_CHARS)
        self.assertNotIn("�", result["content"])
        self.assertTrue(result["truncated"])
