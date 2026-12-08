# 快速开始指南

## 环境检查

在开始之前，请确保已安装以下软件：

- Docker & Docker Compose
- Node.js 18+
- Python 3.11+
- Java 17+
- Maven 3.6+

检查版本：

```bash
docker --version
docker-compose --version
node --version
python --version
java -version
mvn --version
```

## 环境变量配置（重要）

本系统通过 `.env` 文件集中管理所有配置（数据库连接、服务地址、大模型密钥等）。

### 1. 创建 .env 文件

项目根目录下已提供模板 `.env.example`，复制一份即可：

```bash
# Linux / macOS
cp .env.example .env

# Windows PowerShell / CMD
copy .env.example .env
```

### 2. 填写必填项

打开 `.env`，至少需要配置以下内容：

| 变量 | 用途 | 是否必填 |
|------|------|---------|
| `MYSQL_PASSWORD` | MySQL 数据库密码 | **必填**（如无密码则保持为空） |
| `LLM_API_KEY` | 大模型 API 密钥 | **必填** |
| `MYSQL_HOST` | MySQL 主机地址 | 默认 `localhost`，按需修改 |

如果使用远程 MySQL，还需要修改 `MYSQL_HOST`、`MYSQL_PORT` 等连接参数。

### 3. 注意事项

- `.env` 已被 `.gitignore` 忽略，**不会提交到 Git**，避免密码泄露
- 修改 `.env` 后需要**重新启动**对应服务才能生效
- 如果通过 Docker 部署，`start-docker-run.sh` 会自动读取 `.env` 并注入容器
- 其他所有变量保持默认值即可，无需修改

---

## 方式一：Docker快速启动（推荐）

### 1. 克隆项目

```bash
cd /path/to/projects
git clone <repository-url> intelligent-assessment-system
cd intelligent-assessment-system
```

### 2. 构建镜像

Linux / macOS：

```bash
bash deploy/build-images.sh
```

Windows PowerShell：

```powershell
.\build-all.ps1
```

### 3. 启动服务

```bash
bash scripts/start.sh
```

### 4. 验证服务

```bash
curl -fsS http://127.0.0.1:10253/health
curl -fsS http://127.0.0.1:10253/evaluation/skills
```

所有服务启动后，访问：

- 前端界面: http://localhost:10086
- Skill 目录接口: http://localhost:10253/evaluation/skills

> `docker compose restart` 只会重启旧容器，不会应用刚加载或刚构建的
> 新镜像。更新后请运行 `bash scripts/start.sh`，脚本会强制重建容器并
> 校验 30 个内置 Skill。

### 换机部署验收

- 构建机先准备知识库的本地 BGE 模型文件，再生成并导出镜像。目标机只负责 `docker load` 和启动，不需要装 Node.js、Maven 或重新下载嵌入模型；两台机器的容器平台（如 Linux x86-64）需匹配。使用 `deploy/package.sh` 得到的是**构建输入包**，不是可直接 `docker load` 的镜像包。
- 镜像不带运行数据和密码。使用空卷会得到空知识库。需要原库时，先备份再恢复 MySQL、Qdrant、知识库数据和上传原件、本体和其他要保留的持久化数据。PDF 全文在知识库数据目录里，Qdrant 只保存向量；两者都要迁移。首次升级到带上传卷的版本前，从仍在运行的旧知识库容器备份 `/app/uploads`，再恢复到新挂载目录，随后重建容器。
- 目标机单独配置 `.env`（从 `.env.example` 开始）、MySQL 地址和大模型端点。容器里 `localhost` 指容器自身；MySQL 或 GeoServer 如果装在 Docker 宿主机上，使用可从容器访问的地址，例如 `host.docker.internal`。离线地图需要带数据的 GeoServer，线上高德瓦片和外部大模型不会因打包而变为离线服务。
- 在运行 Docker 的那台电脑浏览器打开 `http://localhost:10086`，即可使用完整 OWL 推理。其他电脑通过局域网 IP 明文访问时只执行规则推理。要从其他电脑运行完整 OWL 2 DL，使用受客户端信任的 HTTPS，证书的 SAN 必须包含访问的域名或 IP。

Compose 部署可选的 HTTPS 配置（只在可信内网使用；配置中现有管理接口没有登录网关，不要暴露到公网）：

```dotenv
ASSESSMENT_TLS_CERT_FILE=./local-certs/assessment-fullchain.pem
ASSESSMENT_TLS_KEY_FILE=./local-certs/assessment-key.pem
ASSESSMENT_HTTPS_PORT=10443
```

把这些值放到**目标机**的 `.env`，证书及私钥单独部署，不要放进镜像或构建输入包。使用 `docker compose -f docker-compose.yml -f docker-compose.https.yml up -d` 启动，然后访问 `https://证书中的域名:10443`。已有受信任的 HTTPS 反向代理也可以继续使用，须保留页面和 Worker 的跨源隔离响应头。

镜像启动后，在能访问目标地址的电脑运行：

```sh
python deploy/verify-portable.py https://assessment.example.net:10443 --require-dl
```

如需确认离线地图及已迁移的 100 份 PDF 全文原件，再加 `--require-map --min-fulltext 100`。脚本验证真实 API 响应、N3 规则和 WASM、BGE 编码、Qdrant 索引数量及服务连通性，不向业务库写入数据。最后用目标电脑浏览器打开动态本体，执行一次「OWL 推理」及「约束验证」，并用已配置的模型做一次实际问答；HTTP 健康检查不能替代这两项。

## 方式二：本地开发模式

### 前端开发

```bash
cd frontend
npm install
npm run dev
```

### 前置准备：下载 BGE 嵌入模型与安装 Qdrant（knowledge-service 必需）

knowledge-service 依赖 BGE 中文嵌入模型和 Qdrant 向量数据库，两者均不入版本库，需手动准备。仅当需要运行 knowledge-service 时才需完成本节；若只跑其他服务可跳过。

#### 1. 下载 BGE 嵌入模型

模型路径由 `python/knowledge-service/main.py` 硬编码为 `python/knowledge-service/models/bge-small-zh-v1.5/`，务必按此路径放置（不可通过环境变量覆盖）。

1. 安装下载工具：
   ```bash
   pip install huggingface_hub
   ```
2. 通过国内镜像下载（直连 huggingface.co 不可达，必须用 hf-mirror；并禁用 Xet 协议避免 401）：

   Windows PowerShell：
   ```powershell
   $env:HF_ENDPOINT="https://hf-mirror.com"
   $env:HF_HUB_DISABLE_XET=1
   huggingface-cli download BAAI/bge-small-zh-v1.5 `
     --local-dir python/knowledge-service/models/bge-small-zh-v1.5 `
     --local-dir-use-symlinks=False
   ```

   Linux/macOS：
   ```bash
   HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 \
   huggingface-cli download BAAI/bge-small-zh-v1.5 \
     --local-dir python/knowledge-service/models/bge-small-zh-v1.5 \
     --local-dir-use-symlinks=False
   ```
3. 验证：目录 `python/knowledge-service/models/bge-small-zh-v1.5/` 下应含 `pytorch_model.bin`、`config.json`、`tokenizer.json` 等文件。

> 注意：huggingface_hub 1.26+ 已移除 `local_dir_use_symlinks` 与 `resume_download` 参数，若报参数错误请去掉 `--local-dir-use-symlinks=False` 后重试。

#### 2. 安装 Qdrant 向量数据库

knowledge-service 通过 REST API 连接 Qdrant（默认 `http://localhost:6333`）。Qdrant 二进制不入版本库，需自行下载。

1. 从 [Qdrant Releases](https://github.com/qdrant/qdrant/releases) 下载 Windows 版 `qdrant.exe`。直连 GitHub 不可达时走代理：
   `https://ghfast.top/https://github.com/qdrant/qdrant/releases/download/vX.Y.Z/qdrant-x86_64-pc-windows-msvc.zip`
2. 解压到任意目录（如 `D:\qdrant\`）。
3. 推荐设置环境变量 `QDRANT_HOME` 指向 `qdrant.exe` 所在目录；或将其目录加入系统 PATH。`start.ps1` 会按 `QDRANT_HOME` → PATH → 项目内兜底的顺序自动发现。
4. 验证：`.\start.ps1` 启动时应输出 `Started Qdrant (:6333)`；也可直接 `qdrant.exe` 手动启动后访问 http://localhost:6333/dashboard。

#### 3. 安装 GeoServer 地图服务（地图底图，可选）

前端地图底图由 GeoServer 提供（端口 9090，6 个中国地图图层：省界/市界/道路/水系/湖泊/铁路），不入版本库，需单独分发安装。未安装时其他服务正常运行，仅地图底图不可用。

1. 获取 `geo.zip`（含 GeoServer 2.27 + 完整数据与瓦片缓存，约 5.3GB，由同事分发）。
2. 解压到任意目录（如 `D:\geo\`），确保存在 `bin\startup.bat`、`start.jar`、`data_dir`。
3. 推荐设置环境变量 `GEOSERVER_HOME` 指向解压目录；`start.ps1` 会按 `GEOSERVER_HOME` → 项目内 `geo` → 项目同级 `geo` 的顺序自动发现。
4. 首次启动前请确认解压完整；`data_dir` 数据源已使用 `${GEOSERVER_DATA_DIR}` 占位符，任何机器解压即可用，无需修改配置。
5. 验证：`.\start.ps1` 启动时应输出 `Started GeoServer (:9090)`；也可手动运行 `bin\startup.bat` 后访问 http://localhost:9090/geowebcache/web/（admin/geoserver）。
6. 单独启动/停止本机地图服务：
   ```powershell
   $env:GEOSERVER_HOME = "D:\geo"        # 指向你的解压目录
   & "$env:GEOSERVER_HOME\bin\startup.bat"   # 启动（保持窗口运行）
   # 停止：Ctrl+C 或关闭该窗口
   ```

### Python服务开发

在不同的终端窗口中启动各个Python服务：

```bash
# 终端1: 知识库服务
cd python/knowledge-service
pip install -r requirements.txt
python main.py

# 终端2: 智能问答服务
cd python/qa-service
pip install -r requirements.txt
python main.py

# 终端3: 指标分析服务
cd python/indicator-service
pip install -r requirements.txt
python main.py

# 终端4: 评估分析服务
cd python/evaluation-service
pip install -r requirements.txt
python main.py

# 终端5: 本体模型服务
cd python/ontology-service
pip install -r requirements.txt
python main.py
```

### Java服务开发

```bash
# 终端6: 基础管理服务
cd java/admin-service
mvn spring-boot:run
```

## 首次使用

### 1. 访问前端

打开浏览器访问 http://localhost:10086

### 2. 配置大模型

1. 进入"基础管理"页面
2. 选择"大模型配置"标签
3. 填写API地址和密钥
4. 保存配置

### 3. 上传知识

1. 进入"知识库"页面
2. 点击"上传知识"按钮
3. 选择要上传的文档
4. 等待解析完成

### 4. 开始使用

- 在门户页面选择工具
- 使用智能问答功能
- 分析指标体系
- 构建评估方案

## 常见问题

### Q: 服务启动失败怎么办？

A: 检查端口占用情况：

```bash
# 检查 Python 服务端口（示例：knowledge-service 10252）
lsof -i :10252
# 检查 Java 服务端口（admin-service 10258）
lsof -i :10258
# 检查前端端口
lsof -i :10086
```

关闭占用端口的进程，或修改 `docker-compose.yml` 中的端口映射。

### Q: 前端无法访问API？

A: 检查后端服务是否正常运行：

```bash
# 检查 admin-service 健康状态
curl http://localhost:10258/actuator/health
# 检查 qa-service 是否响应
curl -fsS http://127.0.0.1:10253/health
```

### Q: 如何查看日志？

系统采用统一日志体系，所有服务输出 JSON 结构化日志，区分开发/生产环境。

#### 日志环境变量

在 `.env` 文件中配置（参见 `.env.example` 的"统一日志配置"部分）：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `LOG_ENV` | `dev` | `dev`=彩色控制台+DEBUG 文件；`prod`=JSON+INFO 按日轮转 |
| `LOG_LEVEL` | `INFO` | 日志级别（DEBUG/INFO/WARN/ERROR） |
| `LOG_RETENTION_DAYS` | `14` | 生产环境日志保留天数 |
| `LOG_MAX_SIZE_MB` | `100` | 单文件最大体积（按大小轮转时生效） |

#### 日志文件位置

**本地开发**（`LOG_ENV=dev`，默认）：

```
项目根/logs/
├── knowledge-service/app.log
├── qa-service/app.log
├── indicator-service/app.log
├── evaluation-service/app.log
├── ontology-service/app.log
└── admin-service/app.log
```

> qa-service 的 SQL 调试日志仍在 `python/qa-service/logs/sql_gen.log`。

**Docker 生产**（`LOG_ENV=prod`）：

```
/opt/intelligent-assessment/logs/{service}/app.log
```

#### 查看日志

```bash
# Docker模式 - 实时查看容器日志（JSON 格式）
docker compose logs -f qa-service

# Docker模式 - 查看持久化日志文件
tail -f /opt/intelligent-assessment/logs/qa-service/app.log

# 本地模式 - 实时查看日志文件
tail -f logs/qa-service/app.log

# 本地开发 - 终端直接显示彩色输出（LOG_ENV=dev 时）

# Java admin-service - 指定生产 profile 启动查看 JSON 日志
$env:SPRING_PROFILES_ACTIVE="prod"; mvn spring-boot:run
```

#### 日志格式说明

生产环境每行日志为 JSON 对象，字段包括：

```json
{
  "timestamp": "2026-08-03 10:00:00,000",
  "level": "INFO",
  "service": "qa-service",
  "logger": "qa-service",
  "message": "统一日志已初始化",
  "module": "main",
  "line": 23,
  "thread": "MainThread",
  "process": 1234
}
```

> 此 JSON 格式可直接被 ELK/Loki 等集中式日志系统解析，未来升级无需改代码。

### Q: 如何重启服务？

```bash
bash scripts/start.sh
```

## 下一步

- 阅读完整的 [README.md](README.md)
- 查看 [PRD.md](PRD.md) 了解系统设计
- 根据需要修改配置
- 开始使用系统

---

**有问题？查看文档或联系开发团队！**
