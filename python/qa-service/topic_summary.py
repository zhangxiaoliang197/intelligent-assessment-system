"""文件定位：qa-service 专题定制「文字总结」板块正文生成器。

作用：
    1. 按用户提问把查询到的指标结果转写为中性、客观的中文文字，作为指标结果的一种可视化展示方式（不是评估结论）；
    2. 复用项目现有大模型配置调用总结模型，失败时使用确定性兜底文字，保证卡片不空白；
    3. 输入行数、单元格长度、输出字数与超时统一由 topic_config 配置，不写死常量。
"""
from __future__ import annotations

import json
import logging
from typing import Any

import topic_config
from topic_sql_generator import _load_llm_config, _post_llm

logger = logging.getLogger("topic.summary")


def _clip_value(value: Any, limit: int) -> str:
    """把结果单元格转为字符串并按预算截断，避免长文本撑爆提示词。"""
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def _to_float(value: Any) -> float | None:
    """尝试把值转为浮点数，非数值返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _is_numeric_column(rows: list[dict[str, Any]], column: str) -> bool:
    """判断某列是否可视为数值列：至少有一个可解析数值且没有明显非数值文本。"""
    values = [row.get(column) for row in rows if row.get(column) not in (None, "")]
    if not values:
        return False
    numeric_count = sum(1 for value in values if _to_float(value) is not None)
    return numeric_count == len(values)


def _format_number(value: float) -> str:
    """数值格式化：整数不显示小数，其余保留至多两位小数。"""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def build_fallback_summary(
    question: str,
    rows: list[dict[str, Any]] | None,
    columns: list[str] | None = None,
    title: str = "",
) -> str:
    """确定性兜底文字：不依赖大模型，客观陈述记录条数、字段与数值极值。"""
    valid_rows = [row for row in (rows or []) if isinstance(row, dict)]
    cols = [str(col) for col in (columns or [])]
    if not cols and valid_rows:
        cols = [str(key) for key in valid_rows[0].keys()]
    subject = str(title or question or "本次查询").strip()
    if len(subject) > 40:
        subject = subject[:40] + "…"
    if not valid_rows:
        return f"关于“{subject}”的查询未返回可用数据。"
    parts = [
        f"关于“{subject}”，本次查询共返回 {len(valid_rows)} 条记录，"
        f"包含字段：{'、'.join(cols) if cols else '无'}。"
    ]
    numeric_cols = [col for col in cols if _is_numeric_column(valid_rows, col)]
    label_col = next((col for col in cols if col not in numeric_cols), cols[0] if cols else "")
    for col in numeric_cols[:3]:
        pairs = [
            (row.get(label_col), _to_float(row.get(col)))
            for row in valid_rows
            if _to_float(row.get(col)) is not None
        ]
        if not pairs:
            continue
        max_label, max_value = max(pairs, key=lambda item: item[1] if item[1] is not None else float("-inf"))
        min_label, min_value = min(pairs, key=lambda item: item[1] if item[1] is not None else float("inf"))
        if max_label not in (None, ""):
            parts.append(
                f"{col}的最大值为 {_format_number(max_value)}（{label_col}={max_label}），"
                f"最小值为 {_format_number(min_value)}（{label_col}={min_label}）。"
            )
        else:
            parts.append(
                f"{col}的最大值为 {_format_number(max_value)}，最小值为 {_format_number(min_value)}。"
            )
    if not numeric_cols:
        cell_limit = max(5, int(topic_config.TOPIC_SUMMARY_CELL_MAX_CHARS))
        preview_rows = valid_rows[:3]
        for idx, row in enumerate(preview_rows, start=1):
            fields = "，".join(
                f"{col}={_clip_value(row.get(col), cell_limit)}" for col in cols[:6]
            )
            parts.append(f"第 {idx} 条记录：{fields}。")
    text = "".join(parts)
    max_chars = max(50, int(topic_config.TOPIC_SUMMARY_MAX_CHARS))
    return topic_config.clip_text(text, max_chars, label="文字总结兜底")


def _extract_text(resp: Any) -> str:
    """从大模型响应中提取正文文本，兼容字符串与分段内容格式。"""
    if not isinstance(resp, dict):
        return ""
    choices = resp.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            str(part.get("text") or "") for part in content if isinstance(part, dict)
        )
    text = str(content or "").strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    return text


def _build_system_prompt(max_chars: int) -> str:
    """构建文字总结系统提示词：只转写一次数据事实、不做评估结论与二次概括。"""
    return (
        "你是数据查询结果的文字转写助手。你的任务是把给定的查询结果忠实转写成简洁的中文文字，"
        "作为指标结果的文字展示。\n"
        "必须遵守：\n"
        "1. 只做一次事实列举：先说明总体/总量，再逐项列出各分项的数值，列举完毕立即结束；\n"
        "2. 严禁二次概括：禁止在列举完数据后追加“合计与总体一致”“从各类数量的分布看”"
        "“某类数量最多/最少”“某类占比最高”“某类居中”“均少于某类”等复述、排名、分布分析或总结性句子；\n"
        "3. 只陈述查询结果本身的数据事实，不做优劣判断、不做评价性结论、不推断原因、"
        "不给出建议或预测；不编造数据，数据中不存在的结论不要写；\n"
        "4. 使用自然中文段落，不使用 Markdown 标题、列表符号或代码块；\n"
        f"5. 语言简洁，总字数控制在 {max_chars} 字以内。\n\n"
        "示例一：\n"
        "用户提问：按区域统计舰艇数量\n"
        "查询结果：区域 | 数量 → 东区 12，西区 5，南区 8\n"
        "正确输出：按区域统计的舰艇数量结果显示，总体舰艇数量为 25 艘。"
        "按不同区域看，东区舰艇为 12 艘，西区舰艇为 5 艘，南区舰艇为 8 艘。\n"
        "错误输出（禁止）：按区域统计的舰艇数量结果显示，总体舰艇数量为 25 艘。"
        "按不同区域看，东区舰艇为 12 艘，西区舰艇为 5 艘，南区舰艇为 8 艘。"
        "各区域数量合计与总体数量一致。从各区域数量在总体中的分布看，东区数量最多，"
        "南区居中，西区最少；其中东区占比最高，南区与西区均少于东区。"
    )


def generate_summary_text(
    question: str,
    rows: list[dict[str, Any]] | None,
    columns: list[str] | None = None,
    title: str = "",
) -> str:
    """按用户提问把查询到的指标结果转写为中文文字总结。

    Args:
        question: 用户本轮提问或板块原始问题；
        rows: 查询结果行列表；
        columns: 结果列名列表，缺省时取首行键名；
        title: 卡片标题。

    Returns:
        中文文字总结正文；无数据或大模型不可用时返回确定性兜底文字。
    """
    valid_rows = [dict(row) for row in (rows or []) if isinstance(row, dict)]
    cols = [str(col) for col in (columns or [])]
    if not cols and valid_rows:
        cols = [str(key) for key in valid_rows[0].keys()]
    if not valid_rows:
        return build_fallback_summary(question, valid_rows, cols, title)
    cfg = _load_llm_config()
    if not cfg:
        logger.warning("文字总结未获取到大模型配置，使用确定性兜底文字")
        return build_fallback_summary(question, valid_rows, cols, title)
    max_chars = max(50, int(topic_config.TOPIC_SUMMARY_MAX_CHARS))
    cell_limit = max(5, int(topic_config.TOPIC_SUMMARY_CELL_MAX_CHARS))
    input_rows = max(1, int(topic_config.TOPIC_SUMMARY_INPUT_ROWS))
    sample_rows = [
        {str(key): _clip_value(value, cell_limit) for key, value in row.items()}
        for row in valid_rows[:input_rows]
    ]
    payload = {
        "title": str(title or ""),
        "question": str(question or ""),
        "columns": cols,
        "rowCount": len(valid_rows),
        "rows": sample_rows,
    }
    user_prompt = (
        f"用户提问：{str(question or title or '')}\n"
        f"卡片标题：{str(title or '')}\n"
        f"查询结果共 {len(valid_rows)} 行，展示前 {len(sample_rows)} 行：\n"
        + json.dumps(payload, ensure_ascii=False)
        + "\n请把上述查询结果按用户提问转写为中文文字展示：先说明总体/总量，再列出各分项数值，"
        "列举完立即结束，不要追加任何总结、排名或分布分析句。"
    )
    try:
        resp = _post_llm(
            cfg,
            {
                "messages": [
                    {"role": "system", "content": _build_system_prompt(max_chars)},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": max(64, int(topic_config.TOPIC_SUMMARY_LLM_MAX_TOKENS)),
            },
            timeout=max(5, int(topic_config.TOPIC_SUMMARY_LLM_TIMEOUT)),
        )
        text = _extract_text(resp)
        if not text:
            logger.warning("文字总结大模型返回为空，使用确定性兜底文字")
            return build_fallback_summary(question, valid_rows, cols, title)
        return topic_config.clip_text(text, max_chars, label="文字总结正文")
    except Exception as exc:  # noqa: BLE001
        logger.warning("文字总结生成失败，使用确定性兜底文字: %s", exc)
        return build_fallback_summary(question, valid_rows, cols, title)
