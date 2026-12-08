"""协议级自检：只验证 MCP 外壳，不依赖具体接口口径。

用法：python selftest.py
"""
from __future__ import annotations

import json
import os
import urllib.request

BASE = os.getenv("MOCK_BASE", "http://127.0.0.1:10300").rstrip("/")


def rpc(method: str, params: dict | None = None, req_id: int = 1) -> dict:
    body = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"{BASE}/mcp", data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    health = json.loads(urllib.request.urlopen(f"{BASE}/health", timeout=10).read().decode("utf-8"))
    print(f"[health] {health['service']} v{health['version']} | {health['protocol']} | 工具 {health['tools']} 个")

    init = rpc("initialize")
    info = init["result"]["serverInfo"]
    print(f"[initialize] {info['name']} v{info['version']} | protocolVersion={init['result']['protocolVersion']}")

    print(f"[ping] {rpc('ping')['result']}")

    tools = rpc("tools/list")["result"]["tools"]
    print(f"[tools/list] {len(tools)} 个：")
    for t in tools:
        print(f"   - {t['name']:<20} {t['annotations']['title']}")

    # 用每个工具的必填参数各调一次，确认协议链路通
    for t in tools:
        name = t["name"]
        args = _minimal_args(name)
        resp = rpc("tools/call", {"name": name, "arguments": args}, 100)
        result = resp.get("result") or {}
        text = "".join(i.get("text", "") for i in result.get("content", []) if i.get("type") == "text")
        payload = json.loads(text) if text else {}
        print(f"[tools/call] {name:<20} code={payload.get('code')} isError={result.get('isError')} "
              f"data_len={len(payload.get('data') or [])}")

    bad = rpc("tools/call", {"name": "no_such_tool", "arguments": {}}, 101)
    print(f"[未知工具] error={bad.get('error', {}).get('code')} {bad.get('error', {}).get('message')}")

    bad2 = rpc("no_such_method", {}, 102)
    print(f"[未知方法] error={bad2.get('error', {}).get('code')} {bad2.get('error', {}).get('message')}")

    print("\n协议自检完成。")


def _minimal_args(tool_name: str) -> dict:
    """每个工具能跑通的最小入参。"""
    rng = [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-02 00:00:00"}]
    if tool_name == "killchain_events":
        return {"equipmentNames": ["歼击机"], "timeRanges": rng}
    return {"timeRanges": rng, "sides": ["红方"],
            "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}


if __name__ == "__main__":
    main()
