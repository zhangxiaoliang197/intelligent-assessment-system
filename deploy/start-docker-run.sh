#!/bin/bash
set -euo pipefail

# ========================================
# 智能评估系统 - Docker run 启动脚本
# 适用于: Docker 无 docker compose 插件的环境
# 用法: bash start-docker-run.sh [MYSQL_HOST] [MYSQL_USER] [MYSQL_PASSWORD]
#   bash start-docker-run.sh 192.168.1.100             # 指定远程MySQL IP
#   bash start-docker-run.sh 192.168.1.100 root mypass # 指定全部
#   或通过环境变量：MYSQL_HOST=192.168.1.100 MYSQL_PASSWORD=xxx bash start-docker-run.sh
# 注意: MYSQL_HOST 无默认值，必须通过参数或环境变量显式配置。
# ========================================

NET_NAME="assessment-net"
BASE_DIR="/opt/intelligent-assessment"

# ─── MySQL 连接参数 ───
MYSQL_HOST="${1:-${MYSQL_HOST:-}}"
MYSQL_USER="${2:-${MYSQL_USER:-root}}"
MYSQL_PASSWORD="${3:-${MYSQL_PASSWORD:-}}"
MYSQL_PORT="${MYSQL_PORT:-3306}"
MYSQL_DATABASE="${MYSQL_DATABASE:-assessment}"
DB_TYPE="${DB_TYPE:-mysql}"

# ─── Qdrant 连接参数 ───
QDRANT_HOST="${QDRANT_HOST:-assessment-qdrant}"
QDRANT_PORT="${QDRANT_PORT:-6333}"

# 校验：MYSQL_HOST 必须显式配置
if [ -z "$MYSQL_HOST" ]; then
    echo "ERROR: MYSQL_HOST 未配置。请通过参数或环境变量指定元数据库地址。"
    echo "  用法: bash start-docker-run.sh <MYSQL_HOST> [MYSQL_USER] [MYSQL_PASSWORD]"
    echo "  示例: bash start-docker-run.sh 192.168.1.100 root mypass"
    echo "  或:   MYSQL_HOST=192.168.1.100 bash start-docker-run.sh"
    exit 1
fi

echo "========================================"
echo "智能评估系统 - Docker 启动脚本"
echo "========================================"
echo "  MySQL: ${MYSQL_USER}@${MYSQL_HOST}:${MYSQL_PORT}/${MYSQL_DATABASE}"
# ─── 宿主机数据目录 (重启不丢失) ───
DATA_DIR="$BASE_DIR/data"
# drivers 使用 Docker 命名卷（首次自动从镜像内 /app/drivers 复制，无需宿主机目录）
mkdir -p "$DATA_DIR/knowledge"
mkdir -p "$DATA_DIR/knowledge-uploads"
mkdir -p "$DATA_DIR/qdrant"
mkdir -p "$DATA_DIR/qa"
mkdir -p "$DATA_DIR/ontology"
mkdir -p "$DATA_DIR/evaluation"
mkdir -p "$DATA_DIR/ipage"
mkdir -p "$DATA_DIR/config"

# ─── 日志目录（统一日志持久化）───
LOG_DIR_HOST="$BASE_DIR/logs"
mkdir -p "$LOG_DIR_HOST"/{knowledge,qa,indicator,evaluation,ontology,ipage,admin}

# ─── 日志环境变量（可被外部环境变量覆盖）───
LOG_ENV="${LOG_ENV:-prod}"
LOG_LEVEL="${LOG_LEVEL:-INFO}"
LOG_RETENTION_DAYS="${LOG_RETENTION_DAYS:-14}"
LOG_MAX_SIZE_MB="${LOG_MAX_SIZE_MB:-100}"
INTERNAL_SERVICE_TOKEN="${INTERNAL_SERVICE_TOKEN:-}"
# 内网 HTTP 大模型端点：开启后允许任意 http 地址（大模型地址由管理后台配置）
LLM_ALLOW_INSECURE_HTTP="${LLM_ALLOW_INSECURE_HTTP:-false}"
# ─── 内网地图服务上游（协议+主机+端口，不含结尾斜杠）───
# 前端 nginx 的 /geowebcache/、/tiles/ 反向代理会转发到该地址。
MAP_TILE_UPSTREAM="${MAP_TILE_UPSTREAM:-http://host.docker.internal:9090}"
MAP_TILE_UPSTREAM="${MAP_TILE_UPSTREAM%/}"
# 只认"协议+主机+端口"。带路径会与 nginx 的 /geowebcache/ 前缀重复拼接，
# 例如 http://1.2.3.4:9090/gwc 会拼成 /gwc/geowebcache/...，现场表现为地图 404 且极难定位。
case "$MAP_TILE_UPSTREAM" in
    http://*/*|https://*/*)
        echo "ERROR: MAP_TILE_UPSTREAM 只能填协议+主机+端口，不能带路径"
        echo "  正确: MAP_TILE_UPSTREAM=http://192.168.100.190:8084"
        echo "  错误: MAP_TILE_UPSTREAM=http://192.168.100.190:8084/geowebcache"
        exit 1
        ;;
    http://*|https://*) ;;
    *)
        echo "ERROR: MAP_TILE_UPSTREAM 必须以 http:// 或 https:// 开头"
        exit 1
        ;;
esac
if [ "$MAP_TILE_UPSTREAM" = "http://host.docker.internal:9090" ]; then
    echo "WARNING: MAP_TILE_UPSTREAM 未显式设置，正在使用开发默认值 http://host.docker.internal:9090"
    echo "         内网部署请改为实际 GeoWebCache 地址；若地图黑图/404，先检查这一项。"
fi
echo "  地图服务上游: $MAP_TILE_UPSTREAM"
# 内网 OpenAI 兼容服务不接受 thinking 字段时保持 false（默认关闭，避免网关 400）
LLM_SEND_THINKING="${LLM_SEND_THINKING:-false}"

# ─── 评估分析意图识别与功能路由（默认开启）───
EVALUATION_ROUTER_ENABLED="${EVALUATION_ROUTER_ENABLED:-true}"
EVALUATION_ROUTER_TIMEOUT="${EVALUATION_ROUTER_TIMEOUT:-600}"
EVALUATION_ROUTER_MAX_STEPS="${EVALUATION_ROUTER_MAX_STEPS:-4}"
EVALUATION_ROUTER_SKILL_MODE="${EVALUATION_ROUTER_SKILL_MODE:-auto}"
EVALUATION_ROUTER_SKILL_MIN_SCORE="${EVALUATION_ROUTER_SKILL_MIN_SCORE:-80}"
EVALUATION_ROUTER_DEFAULT_ONTOLOGY="${EVALUATION_ROUTER_DEFAULT_ONTOLOGY:-allow}"
EVALUATION_ROUTER_MCP_MODE="${EVALUATION_ROUTER_MCP_MODE:-all}"
EVALUATION_ROUTER_MAX_RETRIES="${EVALUATION_ROUTER_MAX_RETRIES:-1}"
EVALUATION_ROUTER_PLAN_TIMEOUT="${EVALUATION_ROUTER_PLAN_TIMEOUT:-60}"
EVALUATION_SCHEMA_BRIEF_MAX_TABLES="${EVALUATION_SCHEMA_BRIEF_MAX_TABLES:-8}"
EVALUATION_SCHEMA_BRIEF_MAX_FIELDS_PER_TABLE="${EVALUATION_SCHEMA_BRIEF_MAX_FIELDS_PER_TABLE:-25}"
EVALUATION_SCHEMA_BRIEF_MAX_CHARS="${EVALUATION_SCHEMA_BRIEF_MAX_CHARS:-6000}"
EVALUATION_SCHEMA_BRIEF_TTL="${EVALUATION_SCHEMA_BRIEF_TTL:-300}"
if [ ${#INTERNAL_SERVICE_TOKEN} -lt 24 ] || [ "$INTERNAL_SERVICE_TOKEN" = "local-development-token" ]; then
    echo "ERROR: INTERNAL_SERVICE_TOKEN 必须显式配置为至少 24 位随机值"
    exit 1
fi
# 管理面登录认证已按要求移除，不再校验/注入 ADMIN_API_TOKEN、ADMIN_UI_PASSWORD。

export INTERNAL_SERVICE_TOKEN

echo "  数据目录: $DATA_DIR"
echo "  日志目录: $LOG_DIR_HOST"

# 从待启动镜像导出并校验同一份内置 Skill 目录，随后以只读目录
# 挂载。这样即使历史容器或错误的整目录挂载曾污染 /app/config，
# 新容器也会得到确定、可审计的 Markdown 文件。
SKILLS_DIR="$DATA_DIR/config/skills"
SKILLS_TMP_DIR="$DATA_DIR/config/skills.tmp.$$"
CATALOG_EXPORT_CONTAINER="assessment-qa-catalog-export-$$"
echo "  校验 QA 镜像内置 Skill 目录..."
docker run --rm --entrypoint python assessment-qa:latest \
    -c "from agents.skill_catalog import load_catalog; catalog=load_catalog(); assert len(catalog['skills']) == 30; print('  Skill catalog OK:', len(catalog['skills']))"
docker rm -f "$CATALOG_EXPORT_CONTAINER" >/dev/null 2>&1 || true
docker create --name "$CATALOG_EXPORT_CONTAINER" assessment-qa:latest >/dev/null
rm -rf "$SKILLS_TMP_DIR"
mkdir -p "$SKILLS_TMP_DIR"
if ! docker cp "$CATALOG_EXPORT_CONTAINER:/app/config/skills/." "$SKILLS_TMP_DIR"; then
    docker rm -f "$CATALOG_EXPORT_CONTAINER" >/dev/null 2>&1 || true
    rm -rf "$SKILLS_TMP_DIR"
    echo "ERROR: 无法从 assessment-qa:latest 导出 /app/config/skills"
    exit 1
fi
docker rm "$CATALOG_EXPORT_CONTAINER" >/dev/null
rm -rf "$SKILLS_DIR"
mv "$SKILLS_TMP_DIR" "$SKILLS_DIR"
test -s "$SKILLS_DIR/README.md"
test "$(find "$SKILLS_DIR" -mindepth 2 -maxdepth 2 -name SKILL.md -type f | wc -l)" -eq 30

QUERIES_FILE="$DATA_DIR/config/queries.json"
if [ ! -f "$QUERIES_FILE" ]; then
    echo "  首次部署: 复制 queries.json 模板到 $QUERIES_FILE"
    cp "$BASE_DIR/deploy/queries.json" "$QUERIES_FILE" 2>/dev/null || \
        cp "/opt/intelligent-assessment/deploy/queries.json" "$QUERIES_FILE" 2>/dev/null || \
        echo '[]' > "$QUERIES_FILE"
fi

AIR_QUERIES_FILE="$DATA_DIR/config/air_queries.json"
if [ ! -f "$AIR_QUERIES_FILE" ]; then
    echo "  首次部署: 复制 air_queries.json 模板到 $AIR_QUERIES_FILE"
    cp "$BASE_DIR/deploy/air_queries.json" "$AIR_QUERIES_FILE" 2>/dev/null || \
        cp "/opt/intelligent-assessment/deploy/air_queries.json" "$AIR_QUERIES_FILE" 2>/dev/null || \
        echo '{"regionRules":{"patterns":[],"placeholder":"{region}","defaultValue":"全部区域"},"groups":[]}' > "$AIR_QUERIES_FILE"
fi

# docker run 不会自动替换同名容器。部署新镜像前精确删除本系统的
# 旧容器，避免名称冲突后继续由旧 QA 容器提供服务。
SERVICE_CONTAINERS=(
    assessment-frontend
    assessment-admin
    assessment-ipage
    assessment-ontology
    assessment-evaluation
    assessment-indicator
    assessment-qa
    assessment-knowledge
    assessment-qdrant
)
for container_name in "${SERVICE_CONTAINERS[@]}"; do
    if docker ps -a --format '{{.Names}}' | grep -qx "$container_name"; then
        echo "  替换旧容器: $container_name"
        docker rm -f "$container_name" >/dev/null
    fi
done

# ─── 创建网络 ───
docker network inspect "$NET_NAME" >/dev/null 2>&1 || \
    docker network create "$NET_NAME"

# ─── 0. Qdrant 向量数据库 ───
echo ""
echo "========================================"
echo "[0/9] 启动 Qdrant 向量数据库..."
echo "========================================"

echo "[启动] Qdrant (6333)..."
docker run -d --name assessment-qdrant \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 6333:6333 \
    -v "$DATA_DIR/qdrant:/qdrant/storage" \
    --restart always \
    qdrant/qdrant:latest

# ─── 1. 等待 MySQL 就绪 ───
echo ""
echo "========================================"
echo "[1/9] 等待 MySQL 就绪..."
echo "========================================"
echo "  MySQL: ${MYSQL_USER}@${MYSQL_HOST}:${MYSQL_PORT}"

# 简单 TCP 端口探测，不需要 mysql 客户端
for i in $(seq 1 30); do
    if timeout 2 bash -c "echo >/dev/tcp/${MYSQL_HOST}/${MYSQL_PORT}" 2>/dev/null; then
        echo "  MySQL 端口已开放 (${i}s)"
        break
    fi
    # 兜底：用 docker run 一个临时 mysql 客户端检测
    if [ $i -eq 10 ]; then
        docker run --rm --network "$NET_NAME" \
            mysql:5.7 \
            mysqladmin ping -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER" -p"$MYSQL_PASSWORD" 2>/dev/null && \
            echo "  MySQL 可连接" && break
    fi
    if [ $i -eq 30 ]; then
        echo "  WARNING: MySQL 未就绪，admin 服务启动可能失败"
    fi
    sleep 1
done
echo "  (admin 服务启动后将自动建库建表)"

# ─── 2. 先启动 Java 管理服务（Python 服务启动后会立即读取受保护配置）───
echo ""
echo "========================================"
echo "[2/9] 启动基础管理服务..."
echo "========================================"

echo "[启动] 基础管理服务 (10258)..."
docker run -d --name assessment-admin \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 127.0.0.1:10258:10258 \
    -v drivers-data:/app/drivers \
    -e MYSQL_HOST="$MYSQL_HOST" \
    -e MYSQL_PORT="$MYSQL_PORT" \
    -e MYSQL_DATABASE="$MYSQL_DATABASE" \
    -e MYSQL_USER="$MYSQL_USER" \
    -e MYSQL_PASSWORD="$MYSQL_PASSWORD" \
    -e DB_TYPE="$DB_TYPE" \
    -e SPRING_PROFILES_ACTIVE="$LOG_ENV" \
    -e INTERNAL_SERVICE_TOKEN="$INTERNAL_SERVICE_TOKEN" \
    -e IPAGE_SERVICE_URL="http://assessment-ipage:10257" \
    -e ANNOTATION_DRAFT_ENABLED="${ANNOTATION_DRAFT_ENABLED:-true}" \
    -e ANNOTATION_DRAFT_MAX_COLUMNS="${ANNOTATION_DRAFT_MAX_COLUMNS:-40}" \
    -e LOG_PATH="/app/logs" \
    -e LOG_LEVEL="$LOG_LEVEL" \
    -v "$LOG_DIR_HOST/admin:/app/logs" \
    --log-driver json-file \
    --log-opt max-size=50m \
    --log-opt max-file=5 \
    --restart always \
    assessment-admin:latest

ADMIN_READY=0
for i in $(seq 1 90); do
    if curl -fsS http://127.0.0.1:10258/actuator/health >/dev/null 2>&1; then
        ADMIN_READY=1
        echo "  管理服务健康检查通过 (${i}s)"
        break
    fi
    sleep 1
done
if [ "$ADMIN_READY" -ne 1 ]; then
    echo "ERROR: 管理服务未通过健康检查"
    docker logs --tail 100 assessment-admin
    exit 1
fi

# ─── 3. Python 服务 ───
echo ""
echo "========================================"
echo "[3/9] 启动 Python 服务..."
echo "========================================"

echo "[启动] 知识库服务 (10252)..."
docker run -d --name assessment-knowledge \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 10252:10252 \
    -e QDRANT_URL="http://${QDRANT_HOST}:${QDRANT_PORT}" \
    -e LOG_ENV="$LOG_ENV" \
    -e LOG_LEVEL="$LOG_LEVEL" \
    -e LOG_DIR="/app/logs" \
    -e LOG_RETENTION_DAYS="$LOG_RETENTION_DAYS" \
    -e LOG_MAX_SIZE_MB="$LOG_MAX_SIZE_MB" \
    -v "$DATA_DIR/knowledge:/app/data" \
    -v "$DATA_DIR/knowledge-uploads:/app/uploads" \
    -v "$LOG_DIR_HOST/knowledge:/app/logs" \
    --log-driver json-file \
    --log-opt max-size=50m \
    --log-opt max-file=5 \
    --restart always \
    assessment-knowledge:latest

echo "[启动] 智能问答服务 (10253)..."
docker run -d --name assessment-qa \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 10253:10253 \
    -e ADMIN_SERVICE_URL="http://assessment-admin:10258" \
    -e KNOWLEDGE_SERVICE_URL="http://assessment-knowledge:10252" \
    -e ONTOLOGY_SERVICE_URL="http://assessment-ontology:10256" \
    -e INTERNAL_SERVICE_TOKEN="$INTERNAL_SERVICE_TOKEN" \
    -e EVALUATION_SKILLS_DIR="/app/config/skills" \
    -e EVALUATION_SKILL_MD_OVERRIDE_DIR="/app/data/skill-markdown-overrides" \
    -e EVALUATION_ROUTER_ENABLED="$EVALUATION_ROUTER_ENABLED" \
    -e EVALUATION_ROUTER_TIMEOUT="$EVALUATION_ROUTER_TIMEOUT" \
    -e EVALUATION_ROUTER_MAX_STEPS="$EVALUATION_ROUTER_MAX_STEPS" \
    -e EVALUATION_ROUTER_SKILL_MODE="$EVALUATION_ROUTER_SKILL_MODE" \
    -e EVALUATION_ROUTER_SKILL_MIN_SCORE="$EVALUATION_ROUTER_SKILL_MIN_SCORE" \
    -e EVALUATION_ROUTER_DEFAULT_ONTOLOGY="$EVALUATION_ROUTER_DEFAULT_ONTOLOGY" \
    -e EVALUATION_ROUTER_MCP_MODE="$EVALUATION_ROUTER_MCP_MODE" \
    -e EVALUATION_ROUTER_MAX_RETRIES="$EVALUATION_ROUTER_MAX_RETRIES" \
    -e EVALUATION_ROUTER_PLAN_TIMEOUT="$EVALUATION_ROUTER_PLAN_TIMEOUT" \
    -e EVALUATION_SCHEMA_BRIEF_MAX_TABLES="$EVALUATION_SCHEMA_BRIEF_MAX_TABLES" \
    -e EVALUATION_SCHEMA_BRIEF_MAX_FIELDS_PER_TABLE="$EVALUATION_SCHEMA_BRIEF_MAX_FIELDS_PER_TABLE" \
    -e EVALUATION_SCHEMA_BRIEF_MAX_CHARS="$EVALUATION_SCHEMA_BRIEF_MAX_CHARS" \
    -e EVALUATION_SCHEMA_BRIEF_TTL="$EVALUATION_SCHEMA_BRIEF_TTL" \
    -e LOG_ENV="$LOG_ENV" \
    -e LOG_LEVEL="$LOG_LEVEL" \
    -e LOG_DIR="/app/logs" \
    -e LOG_RETENTION_DAYS="$LOG_RETENTION_DAYS" \
    -e LOG_MAX_SIZE_MB="$LOG_MAX_SIZE_MB" \
    -e LOG_ROTATION_MODE="size" \
    -v "$DATA_DIR/qa:/app/data" \
    -v "$SKILLS_DIR:/app/config/skills:ro" \
    -v "$LOG_DIR_HOST/qa:/app/logs" \
    --log-driver json-file \
    --log-opt max-size=50m \
    --log-opt max-file=5 \
    --restart always \
    assessment-qa:latest

echo "[启动] 指标分析服务 (10254)..."
docker run -d --name assessment-indicator \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 10254:10254 \
    -e QA_SERVICE_URL="http://assessment-qa:10253" \
    -e ADMIN_SERVICE_URL="http://assessment-admin:10258" \
    -e KNOWLEDGE_SERVICE_URL="http://assessment-knowledge:10252" \
    -e EVALUATION_API_URL="http://assessment-qa:10253" \
    -e ONTOLOGY_SERVICE_URL="http://assessment-ontology:10256" \
    -e INTERNAL_SERVICE_TOKEN="$INTERNAL_SERVICE_TOKEN" \
    -e LOG_ENV="$LOG_ENV" \
    -e LOG_LEVEL="$LOG_LEVEL" \
    -e LOG_DIR="/app/logs" \
    -e LOG_RETENTION_DAYS="$LOG_RETENTION_DAYS" \
    -e LOG_MAX_SIZE_MB="$LOG_MAX_SIZE_MB" \
    -v "$LOG_DIR_HOST/indicator:/app/logs" \
    --log-driver json-file \
    --log-opt max-size=50m \
    --log-opt max-file=5 \
    --restart always \
    assessment-indicator:latest

echo "[启动] 评估分析服务 (10255)..."
docker run -d --name assessment-evaluation \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 10255:10255 \
    -e LOG_ENV="$LOG_ENV" \
    -e LOG_LEVEL="$LOG_LEVEL" \
    -e LOG_DIR="/app/logs" \
    -e LOG_RETENTION_DAYS="$LOG_RETENTION_DAYS" \
    -e LOG_MAX_SIZE_MB="$LOG_MAX_SIZE_MB" \
    -v "$DATA_DIR/evaluation:/app/data" \
    -v "$LOG_DIR_HOST/evaluation:/app/logs" \
    --log-driver json-file \
    --log-opt max-size=50m \
    --log-opt max-file=5 \
    --restart always \
    assessment-evaluation:latest

echo "[启动] 本体模型服务 (10256)..."
docker run -d --name assessment-ontology \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 10256:10256 \
    -e ADMIN_SERVICE_URL="http://assessment-admin:10258" \
    -e INTERNAL_SERVICE_TOKEN="$INTERNAL_SERVICE_TOKEN" \
    -e LLM_SEND_THINKING="$LLM_SEND_THINKING" \
    -e LLM_ALLOW_INSECURE_HTTP="$LLM_ALLOW_INSECURE_HTTP" \
    -e LOG_ENV="$LOG_ENV" \
    -e LOG_LEVEL="$LOG_LEVEL" \
    -e LOG_DIR="/app/logs" \
    -e LOG_RETENTION_DAYS="$LOG_RETENTION_DAYS" \
    -e LOG_MAX_SIZE_MB="$LOG_MAX_SIZE_MB" \
    -v "$DATA_DIR/ontology:/app/data" \
    -v "$LOG_DIR_HOST/ontology:/app/logs" \
    --log-driver json-file \
    --log-opt max-size=50m \
    --log-opt max-file=5 \
    --restart always \
    assessment-ontology:latest

echo "[启动] 态势页面服务 (10257)..."
docker run -d --name assessment-ipage \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 127.0.0.1:10257:10257 \
    -e ADMIN_SERVICE_URL="http://assessment-admin:10258" \
    -e KNOWLEDGE_SERVICE_URL="http://assessment-knowledge:10252" \
    -e IPAGE_SERVICE_PORT="10257" \
    -e IPAGE_SKILL_MATCH_ENABLED="${IPAGE_SKILL_MATCH_ENABLED:-true}" \
    -e IPAGE_SKILL_MATCH_HIGH="${IPAGE_SKILL_MATCH_HIGH:-0.62}" \
    -e IPAGE_SKILL_MATCH_LOW="${IPAGE_SKILL_MATCH_LOW:-0.50}" \
    -e IPAGE_SKILL_DEFAULT_MODE="${IPAGE_SKILL_DEFAULT_MODE:-off}" \
    -e IPAGE_DB="/app/data/ipage_pages.sqlite3" \
    -e IPAGE_MAX_INFLIGHT="${IPAGE_MAX_INFLIGHT:-8}" \
    -e IPAGE_MAX_CONCURRENT="${IPAGE_MAX_CONCURRENT:-2}" \
    -e IPAGE_MAX_PER_USER="${IPAGE_MAX_PER_USER:-2}" \
    -e IPAGE_GENERATION_TIMEOUT="${IPAGE_GENERATION_TIMEOUT:-480}" \
    -e IPAGE_STREAM_REPLAY_TTL="300" \
    -e IPAGE_TEMPLATE_FALLBACK="${IPAGE_TEMPLATE_FALLBACK:-true}" \
    -e LLM_ALLOW_INSECURE_HTTP="$LLM_ALLOW_INSECURE_HTTP" \
    -e IPAGE_CORS_ORIGINS="${IPAGE_CORS_ORIGINS:-http://localhost:10086,http://127.0.0.1:10086}" \
    -e INTERNAL_SERVICE_TOKEN="$INTERNAL_SERVICE_TOKEN" \
    -e LLM_MAX_TOKENS="24000" \
    -e LLM_SEND_THINKING="$LLM_SEND_THINKING" \
    -e LOG_ENV="$LOG_ENV" \
    -e LOG_LEVEL="$LOG_LEVEL" \
    -e LOG_DIR="/app/logs" \
    -e LOG_RETENTION_DAYS="$LOG_RETENTION_DAYS" \
    -e LOG_MAX_SIZE_MB="$LOG_MAX_SIZE_MB" \
    -v "$DATA_DIR/ipage:/app/data" \
    -v "$LOG_DIR_HOST/ipage:/app/logs" \
    --log-driver json-file \
    --log-opt max-size=50m \
    --log-opt max-file=5 \
    --restart always \
    assessment-ipage:latest

# ─── 4. 启动前端 ───
echo ""
echo "========================================"
echo "[4/9] 启动前端..."
echo "========================================"
echo "[启动] 前端界面 (10086)..."
docker run -d --name assessment-frontend \
    --network "$NET_NAME" \
    -e TZ=Asia/Shanghai \
    -p 10086:80 \
    -e MAP_TILE_UPSTREAM="$MAP_TILE_UPSTREAM" \
    --add-host host.docker.internal:host-gateway \
    --log-driver json-file \
    --log-opt max-size=20m \
    --log-opt max-file=3 \
    --restart always \
    assessment-frontend:latest

# ─── 4. 真实容器与 HTTP 冒烟校验 ───
echo ""
echo "========================================"
echo "[5/9] 校验 QA 容器和 Skill 目录接口..."
echo "========================================"
EXPECTED_IMAGE_ID="$(docker image inspect assessment-qa:latest --format '{{.Id}}')"
ACTUAL_IMAGE_ID="$(docker inspect assessment-qa --format '{{.Image}}')"
if [ "$EXPECTED_IMAGE_ID" != "$ACTUAL_IMAGE_ID" ]; then
    echo "ERROR: QA 容器没有使用 assessment-qa:latest"
    echo "  expected=$EXPECTED_IMAGE_ID"
    echo "  actual=$ACTUAL_IMAGE_ID"
    exit 1
fi
docker exec assessment-qa test -s /app/config/skills/README.md

QA_READY=0
for i in $(seq 1 60); do
    if curl -fsS http://127.0.0.1:10253/health >/dev/null 2>&1; then
        QA_READY=1
        echo "  QA 健康检查通过 (${i}s)"
        break
    fi
    sleep 1
done
if [ "$QA_READY" -ne 1 ]; then
    echo "ERROR: QA 服务未通过健康检查"
    docker logs --tail 100 assessment-qa
    exit 1
fi

SKILL_RESPONSE="$(curl -fsS http://127.0.0.1:10253/evaluation/skills)"
if ! echo "$SKILL_RESPONSE" | grep -Eq '"builtInTotal"[[:space:]]*:[[:space:]]*30'; then
    echo "ERROR: Skill 目录接口未返回 30 个内置 Skill"
    echo "$SKILL_RESPONSE"
    exit 1
fi
echo "  Skill 目录接口校验通过: 30 个内置 Skill"

IPAGE_READY=0
for i in $(seq 1 60); do
    if curl -fsS http://127.0.0.1:10257/ipage/health >/dev/null 2>&1; then
        IPAGE_READY=1
        echo "  态势页面服务健康检查通过 (${i}s)"
        break
    fi
    sleep 1
done
if [ "$IPAGE_READY" -ne 1 ]; then
    echo "ERROR: 态势页面服务未通过健康检查"
    docker logs --tail 100 assessment-ipage
    exit 1
fi
IPAGE_HEALTH="$(curl -fsS http://127.0.0.1:10257/ipage/health)"
if ! echo "$IPAGE_HEALTH" | grep -Eq '"skills"[[:space:]]*:[[:space:]]*9'; then
    echo "ERROR: 技能目录未加载到 9 个技能"
    echo "$IPAGE_HEALTH"
    exit 1
fi
echo "  技能目录校验通过: 9 个技能"

# ─── 状态汇总 ───
echo ""
echo "========================================"
echo "  服务状态"
echo "========================================"
docker ps --filter "name=assessment" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
echo ""
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
[ -z "$IP" ] && IP="<服务器IP>"
echo "  访问地址: http://${IP}:10086"
echo "  MySQL:    ${MYSQL_USER}@${MYSQL_HOST}:${MYSQL_PORT}/${MYSQL_DATABASE}"
echo "  共启动 9 个服务"
echo "  SECURITY: 生产环境必须在 10086 前配置 TLS，Basic Auth 禁止经明文 HTTP 跨网传输"
echo "========================================"
