"""接口 3（目标潜在打击平台）验收脚本：走 MCP JSON-RPC 全链路。"""
from __future__ import annotations

import json
import urllib.request

BASE = "http://127.0.0.1:10300"


def rpc_call(args: dict) -> tuple[dict, bool]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "strike_platforms", "arguments": args}}
    req = urllib.request.Request(f"{BASE}/mcp", data=json.dumps(body, ensure_ascii=False).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode())
    result = payload.get("result") or {}
    text = "".join(i.get("text", "") for i in result.get("content", []) if i.get("type") == "text")
    return json.loads(text), bool(result.get("isError"))


def case(title: str, args: dict, expect: int = 200) -> dict | None:
    data, is_err = rpc_call(args)
    code = data.get("code")
    rows = data.get("data")
    flag = "OK " if code == expect else "!!! "
    print(f"\n{flag}[{title}] code={code} isError={is_err} rows={len(rows) if rows else 0}")
    if code == 200 and rows:
        ok_range = all(r["strength"] is not None and 0 <= r["strength"] <= 100 for r in rows)
        ok_geo = all(112 <= r["lng"] <= 124 and 20 <= r["lat"] <= 32 for r in rows)
        ok_sort = [r["strength"] for r in rows] == sorted((r["strength"] for r in rows), reverse=True)
        sides = sorted({r["side"] for r in rows})
        print(f"     属方={sides} 实力值合法={ok_range} 坐标在范围内={ok_geo} 实力降序={ok_sort}")
        for r in rows[:2]:
            print("     " + json.dumps(r, ensure_ascii=False))
    elif code != 200:
        print(f"     data={rows}")
    return data


def main() -> None:
    rng1 = [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-02 00:00:00"}]
    rng2 = [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-01 12:00:00"},
            {"startTime": "2026-12-03 00:00:00", "stopTime": "2026-12-03 12:00:00"}]

    a = case("红方 + 歼击机/水面舰艇 + 南部方向",
             {"timeRanges": rng1, "sides": ["红方"],
              "equipmentTypes": ["歼击机", "水面舰艇"], "areaNames": ["南部方向"]})

    b = case("红蓝双方 + 歼击机",
             {"timeRanges": rng1, "sides": ["红方", "蓝方"],
              "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]})

    c = case("两区域 × 两时间段 × 三类装备",
             {"timeRanges": rng2, "sides": ["蓝方"],
              "equipmentTypes": ["轰炸机", "无人机", "潜艇"], "areaNames": ["中部方向", "北部方向"]})

    d = case("未知装备名（走兜底编成）",
             {"timeRanges": rng1, "sides": ["红方"],
              "equipmentTypes": ["某新型无人艇"], "areaNames": ["南部方向"]})

    print("\n[筛选校验] 属方/装备类型/区域是否被正确用于筛选：", end=" ")
    if b:
        print(sorted({r["side"] for r in b["data"]}) == ["红方", "蓝方"],
              "| 平台名:", sorted({r["platNameCh"] for r in b["data"]}))

    print("\n--- 错误分支（期望 code=400, data=null）---")
    case("空装备类型", {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": [], "areaNames": ["南部方向"]}, 400)
    case("非法属方（绿方）", {"timeRanges": rng1, "sides": ["绿方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}, 400)
    case("非法区域（东海方向）", {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["东海方向"]}, 400)
    case("时间倒置", {"timeRanges": [{"startTime": "2026-12-02 00:00:00", "stopTime": "2026-12-01 00:00:00"}],
                    "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}, 400)
    case("缺 timeRanges", {"sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}, 400)

    print("\n同一入参两次调用结果是否一致：", end=" ")
    q = {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}
    r1, _ = rpc_call(q)
    r2, _ = rpc_call(q)
    print(r1 == r2)


if __name__ == "__main__":
    main()
