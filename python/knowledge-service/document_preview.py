from codecs import getincrementaldecoder
from pathlib import Path
import re
from typing import Any, Iterable


MAX_PREVIEW_CHARS = 100_000
TEXT_FORMATS = {".md": "markdown", ".markdown": "markdown", ".txt": "text", ".csv": "text"}


def _read_original(item: dict, upload_dir: Path) -> dict | None:
    document_id = item.get("id") or ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", document_id):
        return None
    filename = str(item.get("file_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(filename).suffix.lower()
    if ":" in filename or suffix not in TEXT_FORMATS or not (filename[:-len(suffix)] == document_id or filename.startswith(document_id + "_")):
        return None

    byte_limit = (MAX_PREVIEW_CHARS + 1) * 4
    try:
        root = upload_dir.resolve()
        candidate = root / filename
        if candidate.resolve() != candidate or not candidate.is_file():
            return None
        with candidate.open("rb") as file:
            raw = file.read(byte_limit + 1)
    except (OSError, RuntimeError, ValueError):
        return None

    overflow = len(raw) > byte_limit
    encodings = ("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            text = getincrementaldecoder(encoding)().decode(raw[:byte_limit], final=not overflow)
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError:
            continue
        if text.strip() and "\0" not in text:
            return {"content": text[:MAX_PREVIEW_CHARS], "format": TEXT_FORMATS[suffix],
                    "source": "original", "truncated": overflow or len(text) > MAX_PREVIEW_CHARS}
    return None


def document_preview(item: dict, upload_dir: Path, chunks: Iterable[Any]) -> dict:
    original = _read_original(item, upload_dir)
    if original is not None:
        return original

    parts = []
    remaining = MAX_PREVIEW_CHARS
    truncated = False
    for chunk in chunks:
        if chunk.doc_id != item["id"] or not chunk.text.strip():
            continue
        part = ("\n\n" if parts else "") + chunk.text
        parts.append(part[:remaining])
        if len(part) > remaining:
            truncated = True
            break
        remaining -= len(part)
    return {"content": "".join(parts), "format": "text", "source": "indexed" if parts else "unavailable",
            "truncated": truncated}
