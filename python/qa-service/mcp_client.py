"""MCP over HTTP 客户端。

提供三类能力，供评估分析按需调用外部 MCP 工具：
1. list_mcp_tools —— 从 admin-service 获取已启用的 MCP 工具结构；
2. match_mcp_tool —— 依据工具描述/应用场景，用 LLM 选择最合适的工具；
3. call_mcp_tool  —— 通过 HTTP JSON-RPC（tools/call）调用工具并解析返回内容。
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any, Awaitable, Callable

ADMIN_SERVICE_URL = os.getenv("ADMIN_SERVICE_URL", "http://localhost:10258").rstrip("/")

# 中文问法与工具描述做关键词回退时使用的停用词/弱词
_MCP_STOPWORDS = {
    "分析", "查询", "统计", "数据", "需要", "使用", "进行", "问题", "时间",
    "查看", "一下", "帮我", "关于", "调用", "工具", "结果", "内容",
}
_MCP_WEAK_KEYWORDS = {"装备", "任务", "事件", "目标", "时间", "数据", "平台", "情况"}


def _bigrams(text: str) -> set[str]:
    """中英混合 2-gram 分词，用于中文关键词回退（中文无空格）。"""
    lowered = str(text or "").lower()
    english = set(re.findall(r"[a-z0-9_]{2,}", lowered))
    chars = re.findall(r"[\u4e00-\u9fff]", lowered)
    return english | {"".join(pair) for pair in zip(chars, chars[1:])}


def _keyword_match_tool(question: str, tools: list[dict[str, Any]]) -> dict[str, Any] | None:
    """按中文 2-gram 命中工具描述/场景，作为 LLM 匹配失败后的回退。"""
    tokens = {t for t in _bigrams(question) if t not in _MCP_STOPWORDS}
    if not tokens:
        return None
    best: dict[str, Any] | None = None
    best_score = 0
    for tool in tools:
        haystack = " ".join(
            str(tool.get(key) or "") for key in ("name", "description", "scenario", "category")
        ).lower()
        specific = [t for t in tokens if t in haystack and t not in _MCP_WEAK_KEYWORDS]
        if not specific:
            continue
        score = sum(len(t) for t in specific)
        if score > best_score:
            best, best_score = tool, score
    # 至少命中两个汉字的有效词才认为匹配，避免"红方/基地"这类泛词误触发
    return best if best_score >= 4 else None


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, timeout: int = 30) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalize_mcp_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """清理 MCP 工具名并去重。

    后台历史配置可能存在前导空格/Tab、重复工具或场景描述不一致，
    路由与匹配统一使用清理后的名称，避免 toolId 精确匹配失败。
    """
    normalized: dict[str, dict[str, Any]] = {}
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "").strip()
        if not name:
            continue
        item = dict(tool)
        item["name"] = name
        existing = normalized.get(name)
        if existing is None or _tool_richness(item) > _tool_richness(existing):
            normalized[name] = item
    return list(normalized.values())


def _tool_richness(tool: dict[str, Any]) -> int:
    """衡量工具元数据完整度，用于同名工具去重时保留信息更全的一条。"""
    return sum(
        len(str(tool.get(key) or ""))
        for key in ("description", "scenario", "inputSchema", "outputSchema")
    )


def list_mcp_tools() -> list[dict[str, Any]]:
    """从 admin-service 获取已启用的 MCP 工具结构列表。"""
    try:
        payload = _http_json(f"{ADMIN_SERVICE_URL}/api/admin/mcp/enabled", timeout=15)
    except Exception:
        return []
    tools = payload.get("tools") or []
    return normalize_mcp_tools([t for t in tools if isinstance(t, dict)])


async def _llm_match_name(
    question: str,
    tools: list[dict[str, Any]],
    llm_call_fn: Callable[[str, str], Awaitable[str]],
) -> str:
    catalog = [
        {
            "name": t.get("name"),
            "description": t.get("description"),
            "scenario": t.get("scenario"),
        }
        for t in tools
    ]
    system_prompt = (
        "你是 MCP 工具匹配器。根据用户问题，从工具列表中选择最合适的一个工具。"
        "只返回工具名（name 字段），不要任何其他内容。若没有合适的工具，返回 NONE。"
    )
    user_message = json.dumps({"question": question, "tools": catalog}, ensure_ascii=False)
    return str(await llm_call_fn(system_prompt, user_message)).strip()


async def match_mcp_tool(
    question: str,
    tools: list[dict[str, Any]],
    llm_call_fn: Callable[[str, str], Awaitable[str]],
) -> dict[str, Any] | None:
    """根据用户问题，用 LLM 匹配最合适的 MCP 工具；失败时回退到关键词匹配。"""
    if not tools:
        return None
    if len(tools) == 1:
        return tools[0]
    try:
        name = _llm_match_name(question, tools, llm_call_fn)
    except Exception:
        name = ""
    if name and name != "NONE":
        for tool in tools:
            if str(tool.get("name", "")).strip() == name:
                return tool
    # 关键词回退：中文 2-gram 命中工具名/描述/场景
    matched = _keyword_match_tool(question, tools)
    if matched is not None:
        return matched
    # 英文空格分词的兜底（保留原逻辑）
    lowered = question.lower()
    for tool in tools:
        haystack = " ".join(
            str(tool.get(k) or "") for k in ("name", "description", "scenario")
        ).lower()
        if any(word in lowered and word in haystack for word in lowered.split() if len(word) >= 2):
            return tool
    return None


def call_mcp_tool(tool: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    """调用 MCP 工具（HTTP JSON-RPC tools/call），返回解析后的内容。"""
    server_url = str(tool.get("serverUrl") or "").strip()
    tool_name = str(tool.get("name") or "").strip()
    if not server_url or not tool_name:
        return {"success": False, "error": "MCP 工具缺少 serverUrl 或 name"}
    rpc_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments or {}},
    }
    try:
        payload = _http_json(server_url, method="POST", body=rpc_body, timeout=30)
    except Exception as exc:
        return {"success": False, "error": f"MCP 调用失败: {exc}"}

    if payload.get("error"):
        return {"success": False, "error": str(payload.get("error"))}

    result = payload.get("result") or {}
    content = result.get("content") or []
    text = ""
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            text += str(item.get("text") or "")
    # 尝试把文本内容解析为结构化数据，供前端可视化
    structured = None
    stripped = text.strip()
    if stripped:
        try:
            structured = json.loads(stripped)
        except json.JSONDecodeError:
            structured = None
    return {
        "success": True,
        "text": text,
        "structured": structured if structured is not None else result,
        "raw": payload,
    }
