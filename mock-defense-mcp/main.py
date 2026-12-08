"""模拟作战评估支撑系统 —— MCP over HTTP 服务。

用途：作为「智能评估系统」的外部 MCP 工具提供方，复刻真实后台系统的调用契约，
内部逻辑为按入参产出确定性模拟数据，便于端到端联调。

对外接口：
  POST /mcp                 JSON-RPC 2.0（initialize / tools/list / tools/call / ping）
  GET  /tools               以「后台管理」可注册的格式返回全部工具定义
  GET  /health              健康检查
  GET  /api/killchain/events      工具一 REST 镜像（方便 curl 调试）
  GET  /api/closure-time          工具二 REST 镜像
  GET  /api/strike-platforms      工具三 REST 镜像

启动：python main.py            （默认 0.0.0.0:10300）
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import interface1_killchain
import interface2_closure
import interface3_platforms

SERVICE_NAME = "mock-defense-mcp"
SERVICE_VERSION = "1.0.0"
PORT = int(os.getenv("PORT", "10300"))
PUBLIC_URL = os.getenv("MOCK_MCP_PUBLIC_URL", f"http://127.0.0.1:{PORT}/mcp")

app = FastAPI(title="模拟作战评估支撑系统（MCP）", version=SERVICE_VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─────────────────────────── 工具定义 ───────────────────────────

TOOLS: list[dict[str, Any]] = [
    {
        "name": "killchain_events",
        "title": "杀伤链时间详情",
        "description": (
            "按装备名称集合与一个或多个时间范围，查询杀伤链事件明细："
            "事件时间、事件类型（侦察事件/打击事件/目标发射导弹）、事件内容、事件起止经纬度。"
        ),
        "scenario": (
            "需要还原某台装备在指定时间段内的杀伤链过程、在地图上复现事件轨迹、"
            "或按时间窗统计侦察/打击/目标反制事件时使用。默认一次查询一台装备。"
        ),
        "category": "装备",
        "inputSchema": {
            "type": "object",
            "properties": {
                "equipmentNames": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "装备名称集合；默认一次只查一台装备的事件详情",
                },
                "timeRanges": {
                    "type": "array",
                    "description": "时间范围集合，每个元素含 startTime 与 stopTime",
                    "items": {
                        "type": "object",
                        "properties": {
                            "startTime": {"type": "string", "description": "起始时间 yyyy-MM-dd HH:mm:ss"},
                            "stopTime": {"type": "string", "description": "结束时间 yyyy-MM-dd HH:mm:ss"},
                        },
                        "required": ["startTime", "stopTime"],
                    },
                },
            },
            "required": ["equipmentNames", "timeRanges"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "integer", "description": "200 成功；400 入参错误；500 服务错误"},
                "data": {
                    "type": "array",
                    "description": "EventVo 列表",
                    "items": {
                        "type": "object",
                        "properties": {
                            "time": {"type": "string"},
                            "eventType": {"type": "string", "enum": ["侦察事件", "打击事件", "目标发射导弹"]},
                            "content": {"type": "string"},
                            "startLng": {"type": "number"},
                            "startLat": {"type": "number"},
                            "endLng": {"type": "number"},
                            "endLat": {"type": "number"},
                            "equipmentName": {"type": "string"},
                        },
                    },
                },
            },
        },
        "handler": interface1_killchain.handle,
    },
    {
        "name": "closure_time",
        "title": "闭合时间计算结果",
        "description": (
            "按时间范围、属方、装备类型与区域，统计各类装备的杀伤链闭合时间："
            "平均闭合时间、最大闭合时间、最小闭合时间（单位：分钟）。"
        ),
        "scenario": (
            "需要评估不同装备的杀伤链时效性、比较红蓝双方闭环速度差异、"
            "或按区域分析闭合时间是否满足作战时限时使用。"
        ),
        "category": "装备",
        "inputSchema": {
            "type": "object",
            "properties": {
                "timeRanges": {
                    "type": "array",
                    "description": "时间范围集合",
                    "items": {
                        "type": "object",
                        "properties": {
                            "startTime": {"type": "string", "description": "起始时间 yyyy-MM-dd HH:mm:ss"},
                            "stopTime": {"type": "string", "description": "结束时间 yyyy-MM-dd HH:mm:ss"},
                        },
                        "required": ["startTime", "stopTime"],
                    },
                },
                "sides": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["红方", "蓝方"]},
                    "description": "属方，枚举：红方 / 蓝方",
                },
                "equipmentTypes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "各类型装备名称，如 歼击机/预警机/防空导弹",
                },
                "areaNames": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "区域名称",
                },
            },
            "required": ["timeRanges", "sides", "equipmentTypes", "areaNames"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "integer", "description": "200 成功；400 入参错误；500 服务错误"},
                "data": {
                    "type": "array",
                    "description": "CircleTimeVo 列表，每个装备类型一条",
                    "items": {
                        "type": "object",
                        "properties": {
                            "equipmentType": {"type": "string", "description": "装备类型"},
                            "avgClosureTime": {"type": "number", "description": "平均闭合时间（分钟）"},
                            "maxClosureTime": {"type": "number", "description": "最大闭合时间（分钟）"},
                            "minClosureTime": {"type": "number", "description": "最小闭合时间（分钟）"},
                        },
                    },
                },
            },
        },
        "handler": interface2_closure.handle,
    },
    {
        "name": "strike_platforms",
        "title": "目标潜在打击平台",
        "description": (
            "按时间范围、属方、装备类型与区域筛选，返回所选装备类型的潜在打击平台详情："
            "平台名称、所属属方、平台经纬度、打击范围（km）、实力值（0-100）。"
        ),
        "scenario": (
            "需要盘点某方向、某属方在指定时间段内可用于打击的平台及其位置与能力，"
            "用于打击力量规划、可达性判断与目标分配时使用。"
        ),
        "category": "目标",
        "inputSchema": {
            "type": "object",
            "properties": {
                "timeRanges": {
                    "type": "array",
                    "description": "时间范围集合",
                    "items": {
                        "type": "object",
                        "properties": {
                            "startTime": {"type": "string", "description": "起始时间 yyyy-MM-dd HH:mm:ss"},
                            "stopTime": {"type": "string", "description": "结束时间 yyyy-MM-dd HH:mm:ss"},
                        },
                        "required": ["startTime", "stopTime"],
                    },
                },
                "sides": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["红方", "蓝方"]},
                    "description": "属方，枚举：红方 / 蓝方",
                },
                "equipmentTypes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "各类型装备名称，决定返回哪些类型的平台",
                },
                "areaNames": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "区域名称，枚举：南部方向 / 中部方向 / 北部方向",
                },
            },
            "required": ["timeRanges", "sides", "equipmentTypes", "areaNames"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "integer", "description": "200 成功；400 入参错误；500 服务错误"},
                "data": {
                    "type": "array",
                    "description": "PlatVo 列表，一台平台一条，按实力值降序",
                    "items": {
                        "type": "object",
                        "properties": {
                            "time": {"type": "string"},
                            "side": {"type": "string"},
                            "platNameCh": {"type": "string"},
                            "lng": {"type": "number"},
                            "lat": {"type": "number"},
                            "strikeRange": {"type": "number", "description": "打击半径（km）"},
                            "strength": {"type": "number", "description": "平台实力值（0-100）"},
                        },
                    },
                },
            },
        },
        "handler": interface3_platforms.handle,
    },
]

TOOL_BY_NAME = {t["name"]: t for t in TOOLS}


def tool_public_view(t: dict[str, Any]) -> dict[str, Any]:
    """MCP 协议 tools/list 的返回结构。"""
    return {
        "name": t["name"],
        "description": f"{t['title']}。{t['description']}",
        "inputSchema": t["inputSchema"],
        "annotations": {"title": t["title"], "category": t["category"]},
    }


def tool_admin_view(t: dict[str, Any]) -> dict[str, Any]:
    """「后台管理 → MCP 管理」可直接注册的结构。"""
    return {
        "name": t["name"],
        "serverUrl": PUBLIC_URL,
        "description": f"{t['title']}。{t['description']}",
        "scenario": t["scenario"],
        "inputSchema": json.dumps(t["inputSchema"], ensure_ascii=False),
        "outputSchema": json.dumps(t["outputSchema"], ensure_ascii=False),
        "category": t["category"],
        "enabled": True,
    }


# ─────────────────────────── JSON-RPC ───────────────────────────

def _rpc_result(req_id: Any, result: Any) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})


def _rpc_error(req_id: Any, code: int, message: str, data: Any = None) -> JSONResponse:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "error": err})


@app.post("/mcp")
async def mcp_endpoint(request: Request):
    try:
        body = await request.json()
    except Exception:
        return _rpc_error(None, -32700, "Parse error: 请求体不是合法 JSON")

    if not isinstance(body, dict):
        return _rpc_error(None, -32600, "Invalid Request: 需要单个 JSON-RPC 对象")

    req_id = body.get("id")
    method = str(body.get("method") or "")
    params = body.get("params") or {}

    if method == "initialize":
        return _rpc_result(req_id, {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVICE_NAME, "version": SERVICE_VERSION},
        })

    if method == "ping":
        return _rpc_result(req_id, {})

    if method in ("tools/list", "tools/list_tools"):
        return _rpc_result(req_id, {"tools": [tool_public_view(t) for t in TOOLS]})

    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        tool = TOOL_BY_NAME.get(name)
        if tool is None:
            return _rpc_error(req_id, -32602, f"Unknown tool: {name}",
                              {"available": list(TOOL_BY_NAME)})
        if not isinstance(arguments, dict):
            return _rpc_error(req_id, -32602, "arguments 必须是对象")
        try:
            payload = tool["handler"](arguments)
        except Exception as exc:  # 工具内部异常：按 MCP 约定用 isError 表达
            return _rpc_result(req_id, {
                "content": [{"type": "text", "text": f"工具执行异常: {exc}"}],
                "isError": True,
            })
        code = payload.get("code")
        is_error = bool(payload.get("meta", {}).get("error")) or (code not in (None, 200))
        return _rpc_result(req_id, {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "isError": is_error,
            "_meta": {
                "tool": name,
                "mock": True,
                "durationMs": round((time.time() % 1) * 0 + 12.0, 1),
                "requestId": uuid.uuid4().hex[:8],
            },
        })

    return _rpc_error(req_id, -32601, f"Method not found: {method}")


# ─────────────────────────── 辅助接口 ───────────────────────────

@app.get("/health")
async def health():
    return {
        "success": True,
        "service": SERVICE_NAME,
        "version": SERVICE_VERSION,
        "mock": True,
        "tools": len(TOOLS),
        "protocol": "MCP over HTTP (JSON-RPC 2.0)",
        "endpoint": "/mcp",
    }


@app.get("/tools")
async def list_tools():
    """返回可直接注册到「后台管理 → MCP 管理」的工具清单。"""
    return {
        "success": True,
        "total": len(TOOLS),
        "serverUrl": PUBLIC_URL,
        "tools": [tool_admin_view(t) for t in TOOLS],
    }


@app.post("/api/killchain/events")
async def api_killchain(body: dict):
    """接口 1 的 REST 镜像（body 结构同 MCP arguments）。"""
    return interface1_killchain.handle(body)


@app.post("/api/closure-time")
async def api_closure(body: dict):
    """接口 2 的 REST 镜像（body 结构同 MCP arguments）。"""
    return interface2_closure.handle(body)


@app.post("/api/strike-platforms")
async def api_strike(body: dict):
    """接口 3 的 REST 镜像（body 结构同 MCP arguments）。"""
    return interface3_platforms.handle(body)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=PORT)
