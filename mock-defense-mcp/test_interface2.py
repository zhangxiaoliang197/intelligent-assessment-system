"""接口 2（闭合时间计算结果）验收脚本：走 MCP JSON-RPC 全链路。"""
from __future__ import annotations

import json
import urllib.request

BASE = "http://127.0.0.1:10300"


def rpc_call(args: dict) -> tuple[dict, bool]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "closure_time", "arguments": args}}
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
    print(f"{flag}[{title}] code={code} isError={is_err}")
    if code == 200 and rows:
        for r in rows:
            ok_order = r["minClosureTime"] < r["avgClosureTime"] < r["maxClosureTime"]
            print(f"     {r['equipmentType']:<8} 平均={r['avgClosureTime']:>5} 最大={r['maxClosureTime']:>5} "
                  f"最小={r['minClosureTime']:>5} 分钟  区间合法={ok_order}")
    elif code != 200:
        print(f"     data={rows}")
    return data


def main() -> None:
    rng1 = [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-02 00:00:00"}]
    rng2 = [{"startTime": "2026-12-01 00:00:00", "stopTime": "2026-12-02 00:00:00"},
            {"startTime": "2026-12-03 00:00:00", "stopTime": "2026-12-04 00:00:00"}]

    a = case("单属方 + 2 类装备 + 1 区域",
             {"timeRanges": rng1, "sides": ["红方"],
              "equipmentTypes": ["歼击机", "预警机"], "areaNames": ["南部方向"]})

    b = case("红蓝双方对比（同一批装备）",
             {"timeRanges": rng1, "sides": ["红方", "蓝方"],
              "equipmentTypes": ["歼击机", "水面舰艇", "潜艇"], "areaNames": ["南部方向"]})

    c = case("多区域 + 多时间段 + 全部已知装备",
             {"timeRanges": rng2, "sides": ["蓝方"],
              "equipmentTypes": ["预警机", "防空导弹", "歼击机", "电子战飞机", "水面舰艇", "无人机", "轰炸机", "潜艇"],
              "areaNames": ["南部方向", "中部方向"]})

    d = case("未知装备名（不做受控校验，给默认基准值）",
             {"timeRanges": rng1, "sides": ["红方"],
              "equipmentTypes": ["某新型无人艇"], "areaNames": ["南部方向"]})

    print("\n[顺序校验] 返回顺序应与入参一致：", end=" ")
    if c:
        expected = ["预警机", "防空导弹", "歼击机", "电子战飞机", "水面舰艇", "无人机", "轰炸机", "潜艇"]
        actual = [r["equipmentType"] for r in c["data"]]
        print(actual == expected, actual)

    print("\n--- 错误分支（期望 code=400, data=null）---")
    case("空装备类型", {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": [], "areaNames": ["南部方向"]}, 400)
    case("非法属方（绿方）", {"timeRanges": rng1, "sides": ["绿方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}, 400)
    case("空区域", {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": []}, 400)
    case("非法区域（东海方向，不在枚举内）",
         {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["东海方向"]}, 400)
    case("合法区域：北部方向",
         {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["北部方向"]}, 200)
    case("时间倒置", {"timeRanges": [{"startTime": "2026-12-02 00:00:00", "stopTime": "2026-12-01 00:00:00"}],
                    "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}, 400)
    case("时间格式错误", {"timeRanges": [{"startTime": "2026/12/01", "stopTime": "2026-12-02 00:00:00"}],
                    "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}, 400)

    print("\n同一入参两次调用结果是否一致：", end=" ")
    q = {"timeRanges": rng1, "sides": ["红方"], "equipmentTypes": ["歼击机"], "areaNames": ["南部方向"]}
    r1, _ = rpc_call(q)
    r2, _ = rpc_call(q)
    print(r1 == r2)

    print("\n不同区域/属方是否产生不同数值：", end=" ")
    x, _ = rpc_call({**q, "areaNames": ["南部方向"]})
    y, _ = rpc_call({**q, "areaNames": ["中部方向"]})
    z, _ = rpc_call({**q, "sides": ["蓝方"]})
    print(f"南部={x['data'][0]['avgClosureTime']} 中部={y['data'][0]['avgClosureTime']} "
          f"红方={x['data'][0]['avgClosureTime']} 蓝方={z['data'][0]['avgClosureTime']}")


if __name__ == "__main__":
    main()
