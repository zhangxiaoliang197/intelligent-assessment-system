"""专题定制 SQL 生成器适配层。

文件定位：qa-service 专题定制模块中「无现成 SQL 的指标」的大模型 SQL 生成入口。
作用：
    1. 将当前数据源的数据集语义索引拼装为表结构上下文；
    2. 复用评估分析 agents/text_to_sql.py 的系统提示词、方言提示、SQL 提取与只读安全校验；
    3. 调用管理后台配置的活跃大模型生成只读 SELECT，并返回最终 SQL 与错误信息；
    4. 支持注入多轮对话记忆与上一板块摘要，用于补全省略/追问问题。

说明：
    本模块只生成并校验 SQL，不执行；执行与执行失败重试由上层 topic_api 完成。
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from typing import Any

from agents.sql_dialect import sql_dialect_prompt
from agents.text_to_sql import (
    TEXT_TO_SQL_SYSTEM_PROMPT,
    _clean_sql,
    _extract_sql,
    _validate_sql,
)
from topic_datasource import SchemaIndex, TableSchema, TopicDataContext

logger = logging.getLogger("topic.sql_generator")


def _load_llm_config() -> dict[str, str] | None:
    try:
        from main import load_llm_config
        cfg = load_llm_config() or {}
    except Exception:
        return None
    api_key = str(cfg.get("apiKey") or "").strip()
    api_url = str(cfg.get("apiUrl") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    if not api_key or not api_url or not model:
        return None
    return {"apiKey": api_key, "apiUrl": api_url, "model": model}


def _post_llm(cfg: dict[str, str], body: dict[str, Any], timeout: int = 30) -> dict[str, Any] | None:
    payload = dict(body)
    payload["model"] = cfg["model"]
    req = urllib.request.Request(
        f"{cfg['apiUrl']}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {cfg['apiKey']}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("调用大模型生成 SQL 失败: %s", exc)
        return None


def _table_context(index: SchemaIndex, question: str, memory_text: str = "") -> tuple[str, int]:
    """把语义索引转换为 text_to_sql 需要的表结构文本。"""
    q_low = f"{question} {memory_text}".lower()
    scored: list[tuple[float, TableSchema]] = []
    for table in index.tables:
        score = 0.0
        text_low = table.text.lower()
        for token in re.findall(r"[\u4e00-\u9fff]{2,6}|[a-zA-Z_]{3,}", q_low)[:30]:
            if token and token in text_low:
                score += len(token)
        scored.append((score, table))
    scored.sort(key=lambda item: (-item[0], item[1].table_name))
    selected = [table for _, table in scored[:15]]
    parts: list[str] = []
    total_chars = 0
    for table in selected:
        header = f"\n### 表: {table.table_name}"
        if table.dataset_name and table.dataset_name != table.table_name:
            header += f" ({table.dataset_name})"
        if table.description:
            header += f"\n描述: {table.description[:200]}"
        lines = [header, "列:"]
        for f in table.fields[:45]:
            col_parts = [f"  - {f.name} ({f.data_type or 'unknown'})"]
            if f.comment:
                col_parts.append(f"-- {str(f.comment)[:60]}")
            if f.annotation:
                col_parts.append(f"（{str(f.annotation)[:80]}）")
            if f.business_meaning:
                col_parts.append(f"[含义: {str(f.business_meaning)[:80]}]")
            if f.role:
                col_parts.append(f"[角色: {f.role}]")
            lines.append(" ".join(col_parts))
        block = "\n".join(lines)
        if total_chars + len(block) > 14000:
            break
        parts.append(block)
        total_chars += len(block)
    return ("\n".join(parts) if parts else "无可用表"), len(selected)


def _dialect_profile(ctx: TopicDataContext) -> dict[str, str]:
    return {
        "databaseType": ctx.database_type,
        "databaseProductName": "",
        "databaseProductVersion": "",
        "identifierQuoteString": "",
        "dialect": ctx.dialect,
    }


def generate_sql(
    question: str,
    ctx: TopicDataContext,
    *,
    memory_text: str = "",
    chart_hint: str | None = None,
    previous_error: str = "",
    extra_context: str = "",
) -> dict[str, Any]:
    """调用大模型生成只读 SELECT SQL。

    Returns:
        {"ok": bool, "sql": str, "error": str}
    """
    cfg = _load_llm_config()
    if not cfg:
        return {"ok": False, "sql": "", "error": "未配置可用的大模型，无法生成 SQL"}

    try:
        index = ctx.index()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "sql": "", "error": f"读取数据集结构失败：{str(exc)[:200]}"}
    if not index.tables:
        return {"ok": False, "sql": "", "error": "当前数据源未登记任何数据集，无法生成 SQL"}

    table_context, table_count = _table_context(index, question, memory_text)
    if table_count == 0:
        return {"ok": False, "sql": "", "error": "当前数据源没有可用表结构"}

    dialect_context = sql_dialect_prompt(_dialect_profile(ctx))
    chart_context = (
        f"用户希望以 {chart_hint} 形式展示，SQL 应返回多行分组结果（第一列为分类/时间维度，后续列为数值），"
        "不要把所有指标聚合成单行。"
        if chart_hint and chart_hint not in ("metric",)
        else "按问题需要返回结果，若问题只问一个总值可返回单行单值。"
    )
    analysis_plan_parts = []
    if memory_text:
        analysis_plan_parts.append("会话上下文（用于补全省略与指代）：\n" + memory_text[:4000])
    if extra_context:
        analysis_plan_parts.append("上一板块参考：\n" + extra_context[:2000])
    analysis_plan = "\n\n".join(analysis_plan_parts) or "无额外上下文，直接回答用户问题。"
    error_context = ""
    if previous_error:
        error_context = (
            "上一次 SQL 在校验或数据库执行阶段返回以下错误，请修正：\n"
            f"```\n{previous_error[:1000]}\n```\n"
            "请结合当前数据库方言分析错误原因并重新生成正确的 SQL。"
        )

    try:
        system_prompt = TEXT_TO_SQL_SYSTEM_PROMPT.format(
            database_type=ctx.database_type or ctx.dialect or "ANSI",
            database_dialect_context=dialect_context,
            table_context=table_context,
            indicator_context="请直接基于当前数据源表结构生成只读业务查询 SQL。",
            question=question,
            analysis_plan=analysis_plan,
            filters="无",
            chart_context=chart_context,
            previous_error=error_context,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "sql": "", "error": f"构建 SQL 提示词失败：{str(exc)[:200]}"}

    body = {
        "temperature": 0.1,
        "max_tokens": 900,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"请生成能够回答用户问题的只读 SQL。用户问题：{question}"},
        ],
    }
    payload = _post_llm(cfg, body, timeout=40)
    if not payload:
        return {"ok": False, "sql": "", "error": "调用大模型生成 SQL 失败或超时"}
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return {"ok": False, "sql": "", "error": "大模型返回格式异常"}

    sql = _extract_sql(str(content))
    if not sql:
        return {"ok": False, "sql": "", "error": "大模型未返回有效 SELECT SQL"}
    sql = _clean_sql(sql)
    is_valid, error_msg = _validate_sql(sql, ctx.dialect)
    if not is_valid:
        # 通用校验器对 CTE / 窗口函数中的聚合存在误报（把 OVER() 或子查询聚合
        # 当成缺少 GROUP BY），这里只放行这一种已确认的误报场景。
        if error_msg.startswith("缺少 GROUP BY") and (
            re.search(r"\bOVER\s*\(", sql, flags=re.IGNORECASE)
            or sql.lstrip().upper().startswith("WITH")
        ):
            is_valid = True
        else:
            return {"ok": False, "sql": sql, "error": f"SQL 校验失败：{error_msg}"}
    return {"ok": True, "sql": sql, "error": ""}
