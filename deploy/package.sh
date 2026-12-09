#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PACKAGE_NAME="assessment-centos7-deploy-$(date +%Y%m%d-%H%M)"

echo "========================================"
echo "智能评估系统 - 完整部署包打包"
echo "========================================"
echo ""
echo "此脚本将创建完整的离线部署包，包含："
echo "  - Docker 镜像构建所需文件和已编译的前端"
echo "  - 所有 Dockerfile"
echo "  - 构建和部署脚本"
echo "  - CentOS 7.9 部署配置"
echo ""

cd "$PROJECT_DIR"

echo "[1] 构建前端与动态本体..."
if [[ "${SKIP_FRONTEND_BUILD:-0}" != "1" ]]; then
    ( cd frontend && npm ci && npm --prefix ontosphere ci && npm run build )
fi
if [[ ! -s "frontend/dist/index.html" ]]; then
    echo "前端产物缺少 frontend/dist/index.html" >&2
    exit 1
fi
for asset in index.html rdf-reasoner-konclude/{worker.js,konclude.mjs,konclude.wasm} reasoning-rules/{best-practice.n3,owl-rl.n3}; do
    if [[ ! -s "frontend/dist/ontosphere/$asset" ]]; then
        echo "前端产物缺少动态本体资源: $asset" >&2
        exit 1
    fi
done
echo "  前端 dist 和动态本体资源就绪"

echo ""
echo "[2] 检查并打包项目文件..."
for file in drivers/jar.md tests/fixtures/semantic_cases.json .env.example; do
    if [[ ! -s "$file" ]]; then
        echo "缺少 Docker 构建或部署文件: $file" >&2
        exit 1
    fi
done
PACKAGE_FILES=(
    ".dockerignore"
    ".env.example"
    "frontend/dist"
    "frontend/package.json"
    "frontend/vite.config.ts"
    "frontend/tsconfig.json"
    "frontend/tsconfig.node.json"
    "frontend/index.html"
    "frontend/src"
    "python"
    "java"
    "docker"
    "drivers"
    "deploy"
    "docker-compose.yml"
    "docker-compose.https.yml"
    "init-mysql.sql"
    "sql/red-blue-case"
    "tests/fixtures/semantic_cases.json"
    "docs/ontology-workbench.md"
    "QUICKSTART.md"
    "PRD.md"
    "README.md"
)

TAR_ARGS=()
for f in "${PACKAGE_FILES[@]}"; do
    if [[ -e "$f" ]]; then
        TAR_ARGS+=("$f")
    fi
done

tar -czf "${PACKAGE_NAME}.tar.gz" \
    --exclude='*/.env' --exclude='*/.env.*' \
    --exclude='*/data' --exclude='*/data_backup_*' --exclude='*/uploads' \
    --exclude='*/logs' --exclude='*/__pycache__' --exclude='*/.pytest_cache' \
    --exclude='*/target' --exclude='*/.venv' --exclude='*/venv' \
    "${TAR_ARGS[@]}"
PACKAGE_SIZE=$(du -h "${PACKAGE_NAME}.tar.gz" | cut -f1)

echo ""
echo "========================================"
echo "打包完成!"
echo "========================================"
echo ""
echo "包名: ${PACKAGE_NAME}.tar.gz"
echo "大小: ${PACKAGE_SIZE}"
echo "位置: $PROJECT_DIR/${PACKAGE_NAME}.tar.gz"
echo ""
echo "========================================"
echo "部署流程:"
echo "========================================"
echo ""
echo "┌─ 步骤1: 在联网机器上构建 Docker 镜像 ─────────────────┐"
echo "│                                                       │"
echo "│  mkdir -p assessment-release                          │"
echo "│  tar -xzf ${PACKAGE_NAME}.tar.gz -C assessment-release"
echo "│  cd assessment-release                                │"
echo "│  SKIP_FRONTEND_BUILD=1 bash deploy/build-images.sh    │"
echo "│                                                       │"
echo "│  这将在 docker-images/ 目录生成所有 .tar 镜像文件      │"
echo "│                                                       │"
echo "└───────────────────────────────────────────────────────┘"
echo "                          │"
echo "                          ▼"
echo "┌─ 步骤2: 传输到 CentOS 7.9 内网服务器 ────────────────┐"
echo "│                                                       │"
echo "│  cd .. && tar -czf assessment-final.tar.gz \\         │"
echo "│    intelligent-assessment-system/docker-images/ \\     │"
echo "│    intelligent-assessment-system/deploy/               │"
echo "│                                                       │"
echo "│  scp assessment-final.tar.gz root@<IP>:/opt/          │"
echo "│                                                       │"
echo "└───────────────────────────────────────────────────────┘"
echo "                          │"
echo "                          ▼"
echo "┌─ 步骤3: 在 CentOS 7.9 上部署 ────────────────────────┐"
echo "│                                                       │"
echo "│  ssh root@<IP>                                        │"
echo "│  cd /opt && tar -xzf assessment-final.tar.gz          │"
echo "│  cd intelligent-assessment-system                     │"
echo "│  bash deploy/deploy-centos7.sh                        │"
echo "│  cd /opt/intelligent-assessment && bash start.sh      │"
echo "│                                                       │"
echo "└───────────────────────────────────────────────────────┘"
echo ""
echo "========================================"
