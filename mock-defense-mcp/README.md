# 模拟作战评估支撑系统（独立服务）

一个**完全独立**的后台接口模拟系统：单进程 Python 服务，不依赖数据库、不依赖任何外部系统、不需要注册到任何平台。对外以 **MCP over HTTP（JSON-RPC 2.0）** 暴露 3 个接口，内部按入参**确定性生成**模拟数据（同参数永远同结果）。

适合：给别人联调时当"后端假数据源"、演示时当稳定数据源、压测时当地址固定的靶子。

---

## 1. 三个接口

| 工具名 | 能力 | 入参 | `data` |
|---|---|---|---|
| `killchain_events` | 杀伤链时间详情 | `equipmentNames`、`timeRanges` | `EventVo[]` |
| `closure_time` | 闭合时间计算结果 | `timeRanges`、`sides`、`equipmentTypes`、`areaNames` | `CircleTimeVo[]` |
| `strike_platforms` | 目标潜在打击平台 | 同上 | `PlatVo[]` |

统一返回业务模板 `{ "code": 200, "data": <本接口类型> }`，失败时 `code=400/500`、`data=null`。

详细字段、枚举、示例见 **[docs/接口文档.md](docs/接口文档.md)**；如何注册成 MCP 工具见 **[docs/MCP注册文档.md](docs/MCP注册文档.md)**。

---

## 2. 运行

### 方式一：Python 直接跑

```bash
pip install -r requirements.txt
python main.py                 # 0.0.0.0:10300
PORT=10301 python main.py      # 换端口
```

Windows 上也可以用 `run.ps1`（优先用模块内 `.venv` / `venv`，否则用 PATH 上的 `python`）。

### 验证

```bash
curl http://127.0.0.1:10300/health
curl http://127.0.0.1:10300/tools
```

---

## 3. 对外端点

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/mcp` | JSON-RPC 2.0：`initialize` / `tools/list` / `tools/call` / `ping` |
| GET | `/tools` | 工具清单（含注册用字段，可直接落库） |
| GET | `/health` | 健康检查 |
| POST | `/api/killchain/events` | 接口 1 REST 镜像（body 同 arguments） |
| POST | `/api/closure-time` | 接口 2 REST 镜像 |
| POST | `/api/strike-platforms` | 接口 3 REST 镜像 |

调用示例：

```bash
curl -X POST http://127.0.0.1:10300/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"closure_time","arguments":{
        "timeRanges":[{"startTime":"2026-12-01 00:00:00","stopTime":"2026-12-02 00:00:00"}],
        "sides":["红方"],"equipmentTypes":["歼击机"],"areaNames":["南部方向"]}}}'
```

业务结果在 `result.content[0].text`（JSON 字符串），再解析一次得到 `{code, data}`。

---

## 4. 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `PORT` | `10300` | 监听端口 |
| `HOST` | `0.0.0.0` | 监听地址 |
| `MOCK_MCP_PUBLIC_URL` | `http://127.0.0.1:<PORT>/mcp` | `GET /tools` 返回的 `serverUrl`，注册给其他系统时改成实际对外地址 |

> 换端口后记得同步 `MOCK_MCP_PUBLIC_URL`，否则导出的注册信息里地址还是旧的。

---

## 5. 目录结构

```
mock-defense-mcp/
├── main.py                    # FastAPI 应用：JSON-RPC 入口、工具定义、REST 镜像
├── interface1_killchain.py    # 接口 1：杀伤链时间详情
├── interface2_closure.py      # 接口 2：闭合时间计算结果（含 SIDES / AREA_NAMES 枚举）
├── interface3_platforms.py    # 接口 3：目标潜在打击平台（含 PLATFORM_SPECS 编成）
├── mock_data.py               # 公共画像库：装备类型画像 + 名称归一
├── docs/
│   ├── 接口文档.md             # ★ 接口口径（字段、枚举、示例、错误码）
│   ├── MCP注册文档.md          # ★ 如何注册成 MCP 工具（给接入方）
│   └── mcp-tools.json         # 机器可读的工具定义（由 GET /tools 导出）
├── selftest.py                # 协议级自检（initialize/tools/list/tools/call/ping）
├── test_interface1.py         # 接口 1 验收脚本
├── test_interface2.py         # 接口 2 验收脚本
├── test_interface3.py         # 接口 3 验收脚本
├── requirements.txt
└── run.ps1
```

## 6. 自检

```bash
python selftest.py         # 协议链路 + 三个工具各调一次
python test_interface1.py  # 8 项
python test_interface2.py  # 12 项
python test_interface3.py  # 9 项
```

全部脚本只依赖标准库，不需要额外装包。

---

## 7. 扩展

| 需求 | 改哪里 |
|---|---|
| 加区域 | `interface2_closure.AREA_NAMES`（接口 3 复用同一常量） |
| 加属方 | `interface2_closure.SIDES` |
| 加装备类型的平台编成 | `interface3_platforms.PLATFORM_SPECS` |
| 加装备画像（叙事用平台/武器/目标） | `mock_data.EQUIPMENT_PROFILES` |
| 加第 4 个接口 | 新建 `interface4_xxx.py` 实现 `handle(arguments) -> {code,data}`，在 `main.py` 的 `TOOLS` 追加一项，重启；再按 `docs/MCP注册文档.md` 的格式补一节 |

改完重启服务即生效。

---

## 8. 说明与限制

- **全部为模拟数据**，装备番号、平台型号、坐标均为虚构，仅用于演示与联调，不含任何真实情报
- **确定性**：随机数由 `sha256(工具+入参)` 派生，同参数结果稳定，便于回归
- **无鉴权**：设计为内网联调；对外暴露前请自行加网关鉴权
- **无持久化**：纯内存计算，重启不保留状态
- **400 无 message**：业务模板只有 `code`/`data`，具体原因看服务端日志
