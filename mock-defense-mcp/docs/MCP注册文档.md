# MCP 工具注册文档

> 本文档面向**接入方**：告诉你怎么把本服务的 3 个接口注册成 MCP 工具。
> 本服务**完全独立**，不会主动注册到任何系统，也不需要接入方以外的任何依赖。

---

## 1. 服务端信息

| 项 | 值 |
|---|---|
| 业务端点（`serverUrl`） | `http://<host>:10300/mcp` |
| 协议 | JSON-RPC 2.0 over HTTP，方法：`initialize` / `tools/list` / `tools/call` / `ping` |
| 鉴权 | 无（内网联调用） |
| 健康检查 | `GET http://<host>:10300/health` |
| 工具清单导出 | `GET http://<host>:10300/tools`（等价于 `docs/mcp-tools.json`） |

> `<host>` 按部署位置替换：本机 `127.0.0.1`；容器访问宿主机 `host.docker.internal`；跨机填实际 IP。

---

## 2. 注册字段说明

大多数 MCP 管理界面/表结构使用下面这组字段（字段名可能略有差异，语义一致）：

| 字段 | 必填 | 取值来源 | 说明 |
|---|---|---|---|
| `name` | 是 | 本文第 3 节 | 工具名，**必须与 `tools/list` 返回的 `name` 完全一致**，否则调用返回 `-32602 Unknown tool` |
| `serverUrl` | 是 | 第 1 节 | 完整 URL，**必须带 `/mcp` 路径**（不是根路径） |
| `description` | 否 | 第 3 节 | 功能描述，供 LLM 匹配用 |
| `scenario` | 否 | 第 3 节 | 适用场景，供 LLM 匹配用 |
| `inputSchema` | 否 | 第 3 节 | 入参 JSON Schema（**字符串**，非对象） |
| `outputSchema` | 否 | 第 3 节 | 出参 JSON Schema（**字符串**，非对象） |
| `category` | 否 | 第 3 节 | 分类标签：`装备` / `目标` |
| `enabled` | 否 | `true` | 是否启用 |

> 若平台没有 `scenario` / `outputSchema` 字段，只填 `name` + `serverUrl` + `description` 即可，不影响调用。

---

## 3. 三个工具的注册信息

### 3.1 `killchain_events` — 杀伤链时间详情

| 字段 | 值 |
|---|---|
| `name` | `killchain_events` |
| `category` | `装备` |
| `serverUrl` | `http://127.0.0.1:10300/mcp` |
| `description` | 杀伤链时间详情。按装备名称集合与一个或多个时间范围，查询杀伤链事件明细：事件时间、事件类型（侦察事件/打击事件/目标发射导弹）、事件内容、事件起止经纬度。 |
| `scenario` | 需要还原某台装备在指定时间段内的杀伤链过程、在地图上复现事件轨迹、或按时间窗统计侦察/打击/目标反制事件时使用。默认一次查询一台装备。 |

`inputSchema`（字符串）：

```json
{"type":"object","properties":{"equipmentNames":{"type":"array","items":{"type":"string"},"description":"装备名称集合；默认一次只查一台装备的事件详情"},"timeRanges":{"type":"array","description":"时间范围集合，每个元素含 startTime 与 stopTime","items":{"type":"object","properties":{"startTime":{"type":"string","description":"起始时间 yyyy-MM-dd HH:mm:ss"},"stopTime":{"type":"string","description":"结束时间 yyyy-MM-dd HH:mm:ss"}},"required":["startTime","stopTime"]}}},"required":["equipmentNames","timeRanges"]}
```

`outputSchema`（字符串）：

```json
{"type":"object","properties":{"code":{"type":"integer","description":"200 成功；400 入参错误；500 服务错误"},"data":{"type":"array","description":"EventVo 列表","items":{"type":"object","properties":{"time":{"type":"string"},"eventType":{"type":"string","enum":["侦察事件","打击事件","目标发射导弹"]},"content":{"type":"string"},"startLng":{"type":"number"},"startLat":{"type":"number"},"endLng":{"type":"number"},"endLat":{"type":"number"},"equipmentName":{"type":"string"}}}}}}
```

---

### 3.2 `closure_time` — 闭合时间计算结果

| 字段 | 值 |
|---|---|
| `name` | `closure_time` |
| `category` | `装备` |
| `serverUrl` | `http://127.0.0.1:10300/mcp` |
| `description` | 闭合时间计算结果。按时间范围、属方、装备类型与区域，统计各类装备的杀伤链闭合时间：平均闭合时间、最大闭合时间、最小闭合时间（单位：分钟）。 |
| `scenario` | 需要评估不同装备的杀伤链时效性、比较红蓝双方闭环速度差异、或按区域分析闭合时间是否满足作战时限时使用。 |

`inputSchema`（字符串）：

```json
{"type":"object","properties":{"timeRanges":{"type":"array","description":"时间范围集合","items":{"type":"object","properties":{"startTime":{"type":"string","description":"起始时间 yyyy-MM-dd HH:mm:ss"},"stopTime":{"type":"string","description":"结束时间 yyyy-MM-dd HH:mm:ss"}},"required":["startTime","stopTime"]}},"sides":{"type":"array","items":{"type":"string","enum":["红方","蓝方"]},"description":"属方，枚举：红方 / 蓝方"},"equipmentTypes":{"type":"array","items":{"type":"string"},"description":"各类型装备名称，如 歼击机/预警机/防空导弹"},"areaNames":{"type":"array","items":{"type":"string"},"description":"区域名称，枚举：南部方向 / 中部方向 / 北部方向"}},"required":["timeRanges","sides","equipmentTypes","areaNames"]}
```

`outputSchema`（字符串）：

```json
{"type":"object","properties":{"code":{"type":"integer","description":"200 成功；400 入参错误；500 服务错误"},"data":{"type":"array","description":"CircleTimeVo 列表，每个装备类型一条","items":{"type":"object","properties":{"equipmentType":{"type":"string","description":"装备类型"},"avgClosureTime":{"type":"number","description":"平均闭合时间（分钟）"},"maxClosureTime":{"type":"number","description":"最大闭合时间（分钟）"},"minClosureTime":{"type":"number","description":"最小闭合时间（分钟）"}}}}}}
```

---

### 3.3 `strike_platforms` — 目标潜在打击平台

| 字段 | 值 |
|---|---|
| `name` | `strike_platforms` |
| `category` | `目标` |
| `serverUrl` | `http://127.0.0.1:10300/mcp` |
| `description` | 目标潜在打击平台。按时间范围、属方、装备类型与区域筛选，返回所选装备类型的潜在打击平台详情：平台名称、所属属方、平台经纬度、打击范围（km）、实力值（0-100）。 |
| `scenario` | 需要盘点某方向、某属方在指定时间段内可用于打击的平台及其位置与能力，用于打击力量规划、可达性判断与目标分配时使用。 |

`inputSchema`（字符串）：

```json
{"type":"object","properties":{"timeRanges":{"type":"array","description":"时间范围集合","items":{"type":"object","properties":{"startTime":{"type":"string","description":"起始时间 yyyy-MM-dd HH:mm:ss"},"stopTime":{"type":"string","description":"结束时间 yyyy-MM-dd HH:mm:ss"}},"required":["startTime","stopTime"]}},"sides":{"type":"array","items":{"type":"string","enum":["红方","蓝方"]},"description":"属方，枚举：红方 / 蓝方"},"equipmentTypes":{"type":"array","items":{"type":"string"},"description":"各类型装备名称，决定返回哪些类型的平台"},"areaNames":{"type":"array","items":{"type":"string"},"description":"区域名称，枚举：南部方向 / 中部方向 / 北部方向"}},"required":["timeRanges","sides","equipmentTypes","areaNames"]}
```

`outputSchema`（字符串）：

```json
{"type":"object","properties":{"code":{"type":"integer","description":"200 成功；400 入参错误；500 服务错误"},"data":{"type":"array","description":"PlatVo 列表，一台平台一条，按实力值降序","items":{"type":"object","properties":{"time":{"type":"string"},"side":{"type":"string"},"platNameCh":{"type":"string"},"lng":{"type":"number"},"lat":{"type":"number"},"strikeRange":{"type":"number","description":"打击半径（km）"},"strength":{"type":"number","description":"平台实力值（0-100）"}}}}}}
```

---

### 3.4 批量获取

```bash
curl http://127.0.0.1:10300/tools
```

返回结构就是「可直接落库」的字段集合：

```json
{
  "success": true,
  "total": 3,
  "serverUrl": "http://127.0.0.1:10300/mcp",
  "tools": [ { "name": "...", "serverUrl": "...", "description": "...",
               "scenario": "...", "inputSchema": "<字符串>", "outputSchema": "<字符串>",
               "category": "...", "enabled": true } ]
}
```

也可以直接读仓库里的 `docs/mcp-tools.json`（内容相同）。

---

## 4. 注册后的自检

### 4.1 协议层：拉工具清单

```bash
curl -X POST http://127.0.0.1:10300/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

期望：`result.tools` 中出现三个 `name`，且与本文件第 3 节完全一致。

### 4.2 业务层：调一次工具

```bash
curl -X POST http://127.0.0.1:10300/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"closure_time","arguments":{"timeRanges":[{"startTime":"2026-12-01 00:00:00","stopTime":"2026-12-02 00:00:00"}],"sides":["红方"],"equipmentTypes":["歼击机"],"areaNames":["南部方向"]}}}'
```

期望：

```json
{"jsonrpc":"2.0","id":2,"result":{
  "content":[{"type":"text","text":"{\"code\":200,\"data\":[{\"equipmentType\":\"歼击机\",\"avgClosureTime\":12.3,\"maxClosureTime\":18.8,\"minClosureTime\":7.9}]}"}],
  "isError":false}}
```

> 业务结果在 `result.content[0].text` 里，是**字符串**，需要再解析一次才是 `{code, data}`。

### 4.3 注册到平台后

在接入系统里触发一次工具调用，确认能拿到上面的 `text`。若平台展示的是 `title/kpis/rows` 这类可视化结构，由于本服务返回的是业务模板 `{code,data}`，会退化为 JSON 原文展示——这是预期行为。

---

## 5. 三种常见注册方式

### 方式 A：平台提供 HTTP 注册接口

对每个工具发一次 `POST`（新建）或 `PUT`（更新），body 为第 3 节的字段集合：

```bash
curl -X POST http://<platform>:<port>/api/admin/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "name": "closure_time",
    "serverUrl": "http://127.0.0.1:10300/mcp",
    "description": "闭合时间计算结果。…",
    "scenario": "需要评估不同装备的杀伤链时效性…",
    "inputSchema": "{\"type\":\"object\",…}",
    "outputSchema": "{\"type\":\"object\",…}",
    "category": "装备",
    "enabled": true
  }'
```

> 注意 `inputSchema` / `outputSchema` 是**字符串**，需要转义；若平台接收对象，则传对象。

### 方式 B：管理界面手工新增

在「MCP 管理 → 新增」逐条填写，字段对照：

| 界面字段 | 填什么 |
|---|---|
| 工具名称 / name | `killchain_events`、`closure_time`、`strike_platforms` |
| 服务地址 / serverUrl | `http://127.0.0.1:10300/mcp` |
| 功能描述 | 第 3 节 `description` |
| 应用场景 | 第 3 节 `scenario` |
| 输入 Schema | 第 3 节 `inputSchema`（整段 JSON 粘进去） |
| 输出 Schema | 第 3 节 `outputSchema` |
| 分类 | `装备` 或 `目标` |
| 启用 | 开 |

### 方式 C：MCP 客户端配置文件

许多 MCP 客户端支持以 URL 方式声明 HTTP 服务器：

```json
{
  "mcpServers": {
    "mock-defense": {
      "url": "http://127.0.0.1:10300/mcp",
      "transport": "http"
    }
  }
}
```

具体键名以客户端文档为准（有的用 `serverUrl`，有的用 `url` + `transport`）。

---

## 6. 地址与部署

本服务为**单进程 Python 服务**，直接 `python main.py` 启动即可，无需容器、无需数据库。

| 场景 | `serverUrl` 应填 |
|---|---|
| 本机进程直连 | `http://127.0.0.1:10300/mcp` |
| 接入方在 Docker 容器内，服务跑在宿主机 | `http://host.docker.internal:10300/mcp` |
| 跨机器 | `http://<服务所在IP>:10300/mcp` |

自定义端口：

```bash
PORT=10301 python main.py
```

> 换端口后 `GET /tools` 返回的 `serverUrl` 默认值仍是 `http://127.0.0.1:10300/mcp`，可用环境变量 `MOCK_MCP_PUBLIC_URL` 覆盖为实际对外地址，再去注册。

---

## 7. 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| `Connection refused` | 服务未启动 / 端口不对 | `curl /health` 确认；检查 `PORT` |
| 返回 404 或 HTML | `serverUrl` 少了 `/mcp`（打到了根路径） | 补成 `http://host:10300/mcp` |
| `-32601 Method not found` | 方法名不匹配 | 只支持 `initialize` / `tools/list` / `tools/call` / `ping` |
| `-32602 Unknown tool: xxx` | 注册的 `name` 与 `tools/list` 不一致 | 大小写、下划线逐字核对（`killchain_events` / `closure_time` / `strike_platforms`） |
| `isError: true` 且 `code=400` | 入参不合法（空集合、时间格式、枚举越界） | 看服务端日志，会打印具体原因与允许值 |
| 接入方在容器里调不通 `127.0.0.1` | 容器内回环指向容器自身 | 改用 `host.docker.internal` 或宿主机 IP |
| 中文乱码 | 客户端未按 UTF-8 解析 | 响应头是 `application/json; charset=utf-8`，按 UTF-8 解析 |

查看服务端日志（400 的具体原因）：前台运行 `python main.py`，日志直接打印到控制台。
