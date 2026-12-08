"""接口 1（杀伤链时间详情）验收脚本：走 MCP JSON-RPC 全链路。"""
from __future__ import annotations

import json
import urllib.request

BASE = "http://127.0.0.1:10300"
EVENT_TYPES = {"侦察事件", "打击事件", "目标发射导弹"}


def rpc_call(args: dict) -> tuple[dict, bool]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "killchain_events", "arguments": args}}
    req = urllib.request.Request(f"{BASE}/mcp", data=json.dumps(body, ensure_ascii=False).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode())
    result = payload.get("result") or {}
    text = "".join(i.get("text", "") for i in result.get("content", []) if i.get("type") == "text")
    return json.loads(text), bool(result.get("isError"))


def case(title: str, args: dict) -> dict | None:
    data, is_err = rpc_call(args)
    code = data.get("code")
    rows = data.get("data")
    if code == 200:
        types = {r["eventType"] for r in rows}
        ok_type = types <= EVENT_TYPES
        ok_geo = all(isinstance(r["startLng"], (int, float)) and isinstance(r["endLat"], (int, float)) for r in rows)
        ok_sorted = [r["time"] for r in rows] == sorted(r["time"] for r in rows)
        print(f"\n[{title}] code=200 事件={len(rows)} isError={is_err}")
        print(f"   类型集合={sorted(types)} 全部合法={ok_type} | 含经纬度={ok_geo} | 时间升序={ok_sorted}")
        if rows:
            first = rows[0]
            print("   首条:", json.dumps({k: first[k] for k in
                  ("time", "eventType", "content", "startLng", "startLat", "endLng", "endLat", "equipmentName")},
                  ensure_ascii=False))
        return data
    print(f"\n[{title}] code={code} data={rows} isError={is_err}")
    return data


def main() -> None:
    a = case("单装备 + 单时间段",
             {"equipmentNames": ["歼击机"],
              "timeRanges": [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-01 12:00:00"}]})

    b = case("单装备 + 两个时间段",
             {"equipmentNames": ["预警机"],
              "timeRanges": [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-01 06:00:00"},
                             {"startTime": "2026-12-02 00:00:00", "stopTime": "2026-12-02 03:00:00"}]})

    c = case("两台装备混合",
             {"equipmentNames": ["歼击机", "无人机"],
              "timeRanges": [{"startTime": "2026-12-01 08:00:00", "stopTime": "2026-12-01 20:00:00"}]})
    if c and c.get("data"):
        names = {}
        for r in c["data"]:
            names[r["equipmentName"]] = names.get(r["equipmentName"], 0) + 1
        print("   按装备归属统计:", names)

    print("\n--- 错误分支（期望 code=400, data=null）---")
    case("空装备集合", {"equipmentNames": [], "timeRanges": [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-01 01:00:00"}]})
    case("缺 timeRanges", {"equipmentNames": ["歼击机"]})
    case("stopTime 早于 startTime",
         {"equipmentNames": ["歼击机"], "timeRanges": [{"startTime": "2026-12-01 12:00:00", "stopTime": "2026-12-01 08:00:00"}]})
    case("时间格式错误",
         {"equipmentNames": ["歼击机"], "timeRanges": [{"startTime": "2026/12/01", "stopTime": "2026-12-01 08:00"}]})

    print("\n同一入参两次调用结果是否一致：", end=" ")
    r1, _ = rpc_call({"equipmentNames": ["歼击机"], "timeRanges": [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-01 12:00:00"}]})
    r2, _ = rpc_call({"equipmentNames": ["歼击机"], "timeRanges": [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-01 12:00:00"}]})
    print(r1 == r2)


if __name__ == "__main__":
    main()
