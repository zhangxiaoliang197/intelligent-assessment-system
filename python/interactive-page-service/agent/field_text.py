"""字段文本合并工具（interactive-page-service）。

定位：统一字段「业务含义（businessMeaning）」「人工备注（annotation）」
「数据库注释（comment）」三类文本的合并方式。

作用：历史实现多用 ``a or b or c`` 短路取第一个非空值，导致人工备注在
存在业务含义时被整体丢弃、无法参与画像与推理。本模块保证三者同时参与，
且对重复文本去重，避免提示词膨胀。
"""
from typing import List


def merge_field_texts(*values) -> str:
    """按顺序合并多个字段文本，去重后以「；」连接。

    Args:
        *values: 任意数量的字段文本，允许 None 或空串。

    Returns:
        合并后的字符串；全部为空时返回空串。
    """
    parts: List[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in parts:
            parts.append(text)
    return "；".join(parts)
