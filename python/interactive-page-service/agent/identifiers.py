"""标识符解析与归一化（纯函数，零 IO）。

定位：统一「表引用解析 / 安全校验 / 名称归一化 / 常见前缀剥离 / 单复数」，
供维度图（外键发现）与 profiler（实体键推断）共用，避免两处各写一套命名规则。

作用：换库后 schema 限定名（public.orders）、驼峰（customerId）、单号/编码（order_no /
region_code）都能被同一套规则识别；只做可解释的等价变换，不做模糊相似，
保证"识别不到"时可预测，而不是错连后静默改变过滤口径。
"""
import re
from dataclasses import dataclass
from typing import Set, Tuple

# 单个标识符段：字母/数字/下划线/$/中文（与 admin 侧 SAFE_IDENT 同口径）
_SEGMENT_RE = re.compile(r"^[A-Za-z_一-龥][A-Za-z0-9_$一-龥]*$")
# 驼峰边界：customerId → customer_Id；HTTPServer → HTTP_Server
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")

# 常见表名前缀（按长度倒序，避免只剥掉一部分）
_TABLE_PREFIXES: Tuple[str, ...] = (
    "mock_", "dim_", "fact_", "ods_", "dwd_", "dws_", "tmp_", "tb_", "dw_", "t_",
)


@dataclass(frozen=True)
class TableRef:
    """表引用：raw 原样保留，qualifier 为 schema/库限定段，bare 为裸表名。"""

    raw: str
    qualifier: Tuple[str, ...]
    bare: str


def parse_table_ref(raw) -> TableRef:
    """解析 `schema.table` / `db.schema.table`；非法输入返回空 bare（由调用方拒绝）。"""
    text = str(raw or "").strip()
    parts = tuple(part.strip() for part in text.split(".") if part.strip())
    if not parts:
        return TableRef(text, (), "")
    return TableRef(text, parts[:-1], parts[-1])


def is_safe_column(name) -> bool:
    """列名是否安全（单段标识符）。"""
    return bool(_SEGMENT_RE.match(str(name or "").strip()))


def is_safe_table_ref(raw) -> bool:
    """表引用是否安全：逐段校验，最多 3 段（db.schema.table）。"""
    ref = parse_table_ref(raw)
    if not ref.bare or len(ref.qualifier) > 2:
        return False
    return all(_SEGMENT_RE.match(part) for part in ref.qualifier + (ref.bare,))


def split_camel(name) -> str:
    """驼峰转下划线并转小写（customerId → customer_id）。"""
    text = str(name or "").strip()
    if not text:
        return ""
    return _CAMEL_RE.sub("_", text).lower()


def normalize_ident(name) -> str:
    """标识符归一化：去引用符、驼峰转下划线、统一分隔符、合并连续下划线。"""
    text = split_camel(name).strip("`\"[]").replace("-", "_").replace(" ", "_")
    return _MULTI_UNDERSCORE_RE.sub("_", text).strip("_")


def strip_table_prefix(bare) -> str:
    """剥离常见表名前缀（mock_/dim_/fact_/ods_/dwd_/dws_/tmp_/tb_/dw_/t_）。"""
    text = str(bare or "").strip().lower()
    for prefix in _TABLE_PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix):
            return text[len(prefix):]
    return text


def _is_ascii_word(text: str) -> bool:
    """是否只由 ASCII 字母与下划线组成（可安全做英文单复数变换）。"""
    return bool(text) and all(ch.isascii() and (ch.isalpha() or ch == "_") for ch in text)


def singular_plural_forms(name) -> Set[str]:
    """返回名称的单复数候选集合。

    仅对 ASCII 字母/下划线生效（orders→order、categories→category）；
    中文名称原样返回，不做拼音或单复数推断，避免臆测。
    """
    text = str(name or "").strip().lower()
    if not text:
        return set()
    forms = {text}
    if not _is_ascii_word(text):
        return forms
    if text.endswith("ies") and len(text) > 3:
        forms.add(text[:-3] + "y")
    elif text.endswith("ses") and len(text) > 3:
        forms.add(text[:-2])
    elif text.endswith("s") and not text.endswith("ss") and len(text) > 2:
        forms.add(text[:-1])
    else:
        forms.add(text + "s")
        if text.endswith("y") and len(text) > 1:
            forms.add(text[:-1] + "ies")
    return forms
