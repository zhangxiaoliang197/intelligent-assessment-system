"""统一问答入口。

门户输入问题后进入统一问答界面，由本接口做意图识别并分发到对应场景：
- knowledge_qa        知识问答（知识库 RAG + LLM 回答，含引用）
- indicator_analysis  指标分析（转发 indicator-service 状态机）
- evaluation          评估分析（转发 evaluation 的 ReAct/指标计算/溯源归因）
- general_chat        通用聊天（LLM 直答）

旧入口（/qa、/indicator、/evaluation）保持不变，本接口只做统一调度。
"""
from __future__ import annotations

import json
import os
import uuid
import urllib.request
from typing import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from chat_client import (
    create_session,
    add_message,
    get_last_seq,
    update_session,
    list_sessions,
    get_messages,
    get_session,
    delete_session,
)

router = APIRouter(prefix="/unified", tags=["统一问答"])

QA_SERVICE_URL = os.getenv("QA_SERVICE_URL", "http://localhost:10253").rstrip("/")
INDICATOR_SERVICE_URL = os.getenv("INDICATOR_SERVICE_URL", "http://localhost:10254").rstrip("/")

# 场景分类关键词（兜底）
_KNOWLEDGE_KEYWORDS = ["什么是", "什么叫", "解释", "定义", "含义", "概念", "什么意思", "如何理解", "是什么"]
_INDICATOR_KEYWORDS = ["指标体系", "构建指标", "指标树", "设计指标", "评估指标框架"]
_EVALUATION_KEYWORDS = ["制空权", "战损", "战备", "出动", "架次", "完成率", "完好率", "交换比",
                       "对比", "统计", "查询", "评估", "分析", "雷达", "保障"]


def _load_llm() -> dict:
    try:
        import main as _main
        return _main.load_llm_config()
    except Exception:
        return {}


def _llm_classify(query: str) -> str:
    """LLM 四分类：knowledge_qa / indicator_analysis / evaluation / general_chat。"""
    config = _load_llm()
    api_key = config.get("apiKey", "")
    api_url = config.get("apiUrl", "https://api.deepseek.com/v1").rstrip("/")
    model = config.get("model", "deepseek-chat")
    prompt = (
        "把用户问题分类为以下四类之一，只返回类别名，不要解释：\n"
        "knowledge_qa（知识概念问答，问定义/含义/概念，与数据查询无关）\n"
        "indicator_analysis（要求构建/设计指标体系）\n"
        "evaluation（数据查询、指标计算、制空权/战损/战备等作战评估分析）\n"
        "general_chat（打招呼、闲聊、其他）\n\n"
        f"问题：{query}"
    )
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 20,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(f"{api_url}/chat/completions", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "").strip().lower()
        for scene in ("knowledge_qa", "indicator_analysis", "evaluation", "general_chat"):
            if scene in text:
                return scene
    except Exception:
        pass
    return ""


def classify_unified(query: str) -> str:
    """意图识别：关键词兜底 → LLM 分类。"""
    q = query or ""
    if any(kw in q for kw in _INDICATOR_KEYWORDS):
        return "indicator_analysis"
    if any(kw in q for kw in _KNOWLEDGE_KEYWORDS):
        return "knowledge_qa"
    if any(kw in q for kw in _EVALUATION_KEYWORDS):
        return "evaluation"
    llm_scene = _llm_classify(q)
    if llm_scene:
        return llm_scene
    return "general_chat"


class UnifiedRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    query: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(default="", alias="sessionId")
    database_id: str = Field(default="", alias="dataSourceId")
    database_name: str = Field(default="", alias="databaseName")
    ontology_id: str = Field(default="", alias="ontologyId")


def _forward(url: str, payload: dict, headers: dict, timeout: int = 180):
    """流式转发上游接口，逐行 yield 原始文本行。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    for key, value in headers.items():
        req.add_header(key, value)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw in resp:
            yield raw.decode("utf-8")


async def _rag_qa(query: str, top_k: int = 5):
    """知识问答：知识库检索 + LLM 回答，返回 (references, answer)。"""
    import main as _main
    from evaluation_api import async_llm_call

    hits = []
    try:
        hits = _main.search_knowledge(query, top_k=top_k) or []
    except Exception:
        hits = []

    context_parts = []
    references = []
    for i, h in enumerate(hits[:top_k], start=1):
        title = h.get("title") or f"文档{i}"
        content = str(h.get("content") or h.get("text") or "")[:800]
        context_parts.append(f"[{i}] {title}\n{content}")
        references.append({"index": i, "title": title})
    context = "\n\n".join(context_parts) if context_parts else "（未检索到相关文档）"

    system_prompt = (
        "你是智能评估系统的知识问答助手。请依据提供的知识库资料回答问题，"
        "在引用处标注资料编号 [n]；若资料不足以回答，请明确说明并基于通用知识补充。"
    )
    user_message = f"知识库资料：\n{context}\n\n问题：{query}"

    answer = await async_llm_call(system_prompt, user_message)
    return references, answer


def _save_message(session_id: str, role: str, content: str, scene: str = ""):
    """保存一条消息到统一问答会话（复用 chat_client → admin-service 的 MySQL 会话）。"""
    if not session_id:
        return
    try:
        last_seq = get_last_seq(session_id)
        if last_seq == -1:
            create_session(session_id, "unified")
            last_seq = 0
        metadata = json.dumps({"scene": scene}, ensure_ascii=False) if role == "assistant" else ""
        add_message(session_id, role, content[:50000], last_seq + 1, metadata=metadata)
    except Exception:
        pass


def _ensure_session(session_id: str, query: str) -> str:
    if not session_id:
        session_id = uuid.uuid4().hex
    try:
        if get_last_seq(session_id) == -1:
            create_session(session_id, "unified")
            title = query[:30] + ("..." if len(query) > 30 else "")
            update_session(session_id, title=title)
    except Exception:
        pass
    return session_id


@router.post("/classify")
async def classify(payload: UnifiedRequest, request: Request):
    """意图识别（供前端预判场景）。"""
    scene = classify_unified(payload.query)
    return {"success": True, "scene": scene}


@router.post("/chat/stream")
async def unified_chat_stream(payload: UnifiedRequest, request: Request):
    """统一问答流式接口：意图识别 + 分发到对应场景，并持久化会话。"""
    scene = classify_unified(payload.query)
    session_id = _ensure_session(payload.session_id, payload.query)
    _save_message(session_id, "user", payload.query)

    if scene in ("knowledge_qa", "general_chat"):
        references, answer = await _rag_qa(payload.query)
        _save_message(session_id, "assistant", answer, scene)

        def gen():
            yield f"data: {json.dumps({'type': 'meta', 'scene': scene, 'references': references, 'sessionId': session_id}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'delta', 'content': answer}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done', 'sessionId': session_id}, ensure_ascii=False)}\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    headers = {"X-User-Id": "local-admin", "X-User-Role": "admin"}

    if scene == "indicator_analysis":
        target = f"{INDICATOR_SERVICE_URL}/indicator/analyze/stream"
        body = {"query": payload.query, "session_id": None,
                "database_id": payload.database_id or None, "database_name": payload.database_name or ""}
    else:  # evaluation
        target = f"{QA_SERVICE_URL}/evaluation/analyze/stream"
        body = {
            "query": payload.query,
            "session_id": None,
            "dataSourceId": payload.database_id or "",
            "database_name": payload.database_name or "",
            "ontologyId": payload.ontology_id or None,
        }

    # 转发流式响应，同时把最终回答落库到统一问答会话。
    # 注意：下游服务用自己的会话（session_id=None），避免重复写入统一会话；
    # 统一会话只由本层维护，保证历史记录干净、无重复轮次。
    def gen():
        # 先发 meta，让前端拿到会话 ID 与场景标签
        yield json.dumps({"type": "meta", "scene": scene, "references": [], "sessionId": session_id}, ensure_ascii=False) + "\n"
        captured = ""
        downstream_sid = ""
        for line in _forward(target, body, headers):
            yield line
            try:
                obj = json.loads(line.strip())
            except Exception:
                continue
            # 记录下游自建会话 ID（评估/指标服务会为同一问题另建会话）
            sid = obj.get("session_id") or (obj.get("result") or {}).get("session_id")
            if sid and not downstream_sid:
                downstream_sid = str(sid)
            if obj.get("type") == "result":
                captured = str(obj.get("final_answer") or (obj.get("result") or {}).get("final_answer") or "")[:50000]
            elif obj.get("type") == "delta" and obj.get("content"):
                captured += str(obj.get("content"))
        # 下游为同一问题另建的会话不保留，否则该问题会同时出现在
        # “统一问答”和“评估分析/指标分析”的历史里
        if downstream_sid and downstream_sid != session_id:
            try:
                delete_session(downstream_sid)
            except Exception:
                pass
        if captured:
            _save_message(session_id, "assistant", captured, scene)
        else:
            _save_message(session_id, "assistant", f"已完成{scene}分析，请在对话中查看结果", scene)
        # 结束事件，携带会话 ID 供前端持久化
        yield json.dumps({"type": "done", "sessionId": session_id}, ensure_ascii=False) + "\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.post("/session/new")
async def unified_new_session():
    """新建统一问答会话。"""
    return {"success": True, "session_id": uuid.uuid4().hex}


@router.get("/history")
async def unified_history():
    """统一问答历史列表。"""
    try:
        resp = list_sessions("unified")
        items = resp.get("items", []) if resp.get("success") else []
    except Exception:
        items = []
    history = []
    for item in items:
        title = (item.get("title") or "").strip()
        if not title:
            continue
        ct = item.get("createTime", "") or item.get("updateTime", "")
        if "T" in ct:
            ct = ct.replace("T", " ")[:19]
        history.append({"id": item.get("sessionId", ""), "title": title[:30], "time": ct})
    return {"success": True, "history": history}


@router.get("/session/{session_id}")
async def unified_get_session(session_id: str):
    """读取统一问答会话。"""
    try:
        resp = get_session(session_id)
        data = resp.get("data") if resp.get("success") else None
    except Exception:
        data = None
    if not data:
        return {"success": False, "message": "会话不存在"}
    turns = []
    question = ""
    scene = ""
    for msg in data.get("messages", []):
        role = msg.get("role")
        content = msg.get("content", "")
        if role == "user":
            question = content
        elif role == "assistant":
            try:
                meta = json.loads(msg.get("metadata") or "")
                scene = meta.get("scene", "")
            except Exception:
                scene = ""
            turns.append({"question": question, "answer": content, "scene": scene})
            question = ""
    return {"success": True, "session": {"session_id": session_id, "turns": turns}}


@router.delete("/session/{session_id}")
async def unified_delete_session(session_id: str):
    """删除统一问答会话。"""
    try:
        delete_session(session_id)
    except Exception:
        pass
    return {"success": True, "message": "已删除"}
