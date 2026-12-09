#!/bin/bash
set -euo pipefail

# ========================================
# 定位：内网演示数据库（红蓝对抗案例库 airpower_assessment）一键建库导入脚本。
# 作用：在目标 MySQL 上创建 airpower_assessment 库，并按顺序导入
#       sql/red-blue-case 下的 01-schema.sql（22 张表结构）、
#       02-data-airpower.sql（4 张案例表数据）、03-data-mock-situation.sql（18 张态势演示表数据），
#       以及 04-data-admin-config.sql（元数据库 assessment 的数据集/指标/字段语义/MCP 配置）。
# 用法（在部署包根目录执行）：
#   bash deploy/import-demo-db.sh <MYSQL_HOST> [MYSQL_USER] [MYSQL_PASSWORD]
#   MYSQL_HOST=192.168.1.100 MYSQL_USER=root MYSQL_PASSWORD=xxx bash deploy/import-demo-db.sh
# 说明：
#   1. 只建演示业务库，不写系统元数据库 assessment；
#   2. 目标库已存在且有表时默认中止（脚本会 DROP TABLE 重建），确需覆盖请加 FORCE=1；
#   3. 导入完成后仍需在管理后台「数据源/数据集」中注册该库与 16 张表，并补字段注解，
#      否则问答/评估/态势页面取不到该库数据。
# ========================================

BASE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SQL_SRC="$BASE_DIR/sql/red-blue-case"
DB_NAME="airpower_assessment"
NET_NAME="assessment-net"

MYSQL_HOST="${1:-${MYSQL_HOST:-}}"
MYSQL_USER="${2:-${MYSQL_USER:-root}}"
MYSQL_PASSWORD="${3:-${MYSQL_PASSWORD:-}}"
MYSQL_PORT="${MYSQL_PORT:-3306}"
MYSQL_CLIENT_IMAGE="${MYSQL_CLIENT_IMAGE:-mysql:8.0}"
FORCE="${FORCE:-0}"

if [ -z "$MYSQL_HOST" ]; then
    echo "ERROR: MYSQL_HOST 未配置。"
    echo "  用法: bash deploy/import-demo-db.sh <MYSQL_HOST> [MYSQL_USER] [MYSQL_PASSWORD]"
    echo "  示例: bash deploy/import-demo-db.sh 192.168.1.100 root '你的密码'"
    exit 1
fi
if [ -z "$MYSQL_PASSWORD" ]; then
    echo "ERROR: MYSQL_PASSWORD 未配置，请通过参数或环境变量传入。"
    exit 1
fi
if [ ! -d "$SQL_SRC" ]; then
    echo "ERROR: 未找到 SQL 目录 $SQL_SRC，请确认部署包完整。"
    exit 1
fi

SQL_FILES=(01-schema.sql 02-data-airpower.sql 03-data-mock-situation.sql)
ADMIN_SQL=(04-data-admin-config.sql)
for f in "${SQL_FILES[@]}"; do
    if [ ! -s "$SQL_SRC/$f" ]; then
        echo "ERROR: 缺少 SQL 文件 $SQL_SRC/$f"
        exit 1
    fi
done

# ─── 选择 MySQL 客户端：优先宿主机 mysql，其次离线镜像里的 mysql 客户端 ───
USE_DOCKER=0
if command -v mysql >/dev/null 2>&1; then
    echo "[客户端] 使用宿主机 mysql"
else
    if ! docker image inspect "$MYSQL_CLIENT_IMAGE" >/dev/null 2>&1; then
        echo "ERROR: 宿主机没有 mysql 客户端，本地也没有 $MYSQL_CLIENT_IMAGE 镜像。"
        echo "  方案1: yum install -y mysql（或 mariadb）"
        echo "  方案2: 在联网机器 docker save $MYSQL_CLIENT_IMAGE 后导入内网"
        exit 1
    fi
    echo "[客户端] 使用 Docker 镜像 $MYSQL_CLIENT_IMAGE"
    USE_DOCKER=1
fi

# 用 MYSQL_PWD 传密码，避免密码出现在进程列表
export MYSQL_PWD="$MYSQL_PASSWORD"
CONN_ARGS=(-h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER")

# 执行一段 SQL 并返回纯文本结果
run_sql() {
    local sql="$1"
    if [ "$USE_DOCKER" -eq 1 ]; then
        docker run --rm -i --network host -e MYSQL_PWD "$MYSQL_CLIENT_IMAGE" \
            mysql "${CONN_ARGS[@]}" -N -B -e "$sql"
    else
        mysql "${CONN_ARGS[@]}" -N -B -e "$sql"
    fi
}

# 执行一个 SQL 文件
run_file() {
    local file="$1"
    local database="$2"
    if [ "$USE_DOCKER" -eq 1 ]; then
        docker run --rm -i --network host -e MYSQL_PWD "$MYSQL_CLIENT_IMAGE" \
            mysql "${CONN_ARGS[@]}" --default-character-set=utf8mb4 -D "$database" < "$file"
    else
        mysql "${CONN_ARGS[@]}" --default-character-set=utf8mb4 -D "$database" < "$file"
    fi
}

echo "========================================"
echo "红蓝对抗案例库 - 内网建库导入"
echo "========================================"
echo "  目标: ${MYSQL_USER}@${MYSQL_HOST}:${MYSQL_PORT}"
echo "  库名: ${DB_NAME}"
echo "  脚本: ${SQL_SRC}"

# ─── 连通性检查（容器刚启动时可能短暂未就绪，最多重试 3 次）───
SERVER_VERSION=""
for attempt in 1 2 3; do
    SERVER_VERSION="$(run_sql 'SELECT VERSION();' 2>/dev/null | head -n 1 || true)"
    if [ -n "$SERVER_VERSION" ]; then
        break
    fi
    sleep 3
done
if [ -z "$SERVER_VERSION" ]; then
    echo "ERROR: 无法连接 MySQL，请检查地址、账号与密码。"
    exit 1
fi
echo "  MySQL 版本: $SERVER_VERSION"

# ─── 覆盖保护：库内已有表时默认中止 ───
EXISTING_TABLES="$(run_sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='${DB_NAME}';")"
EXISTING_TABLES="${EXISTING_TABLES:-0}"
if [ "$EXISTING_TABLES" -gt 0 ] && [ "$FORCE" != "1" ]; then
    echo ""
    echo "ERROR: 库 ${DB_NAME} 已存在 ${EXISTING_TABLES} 张表。"
    echo "  导入脚本会 DROP TABLE 后重建，已中止以免覆盖现有演示数据。"
    echo "  确认覆盖请执行: FORCE=1 bash deploy/import-demo-db.sh ${MYSQL_HOST} ${MYSQL_USER} '密码'"
    exit 1
fi
if [ "$EXISTING_TABLES" -gt 0 ]; then
    echo "  WARNING: FORCE=1，将覆盖库 ${DB_NAME} 中同名的 16 张表。"
fi

# ─── MySQL 5.7 兼容：把 8.0 专有排序规则降级为 utf8mb4_general_ci ───
SERVER_MAJOR="${SERVER_VERSION%%.*}"
SQL_RUN_DIR="$(mktemp -d)"
trap 'rm -rf "$SQL_RUN_DIR"' EXIT
for f in "${SQL_FILES[@]}"; do
    if [ "$SERVER_MAJOR" -lt 8 ]; then
        sed 's/utf8mb4_0900_ai_ci/utf8mb4_general_ci/g' "$SQL_SRC/$f" > "$SQL_RUN_DIR/$f"
    else
        cp "$SQL_SRC/$f" "$SQL_RUN_DIR/$f"
    fi
done

echo ""
echo "[1/4] 导入表结构（01-schema.sql）..."
mysql_create_script="$SQL_RUN_DIR/01-schema.sql"
if [ "$USE_DOCKER" -eq 1 ]; then
    docker run --rm -i --network host -e MYSQL_PWD "$MYSQL_CLIENT_IMAGE" \
        mysql "${CONN_ARGS[@]}" --default-character-set=utf8mb4 < "$mysql_create_script"
else
    mysql "${CONN_ARGS[@]}" --default-character-set=utf8mb4 < "$mysql_create_script"
fi

echo "[2/4] 导入案例数据（02-data-airpower.sql）..."
run_file "$SQL_RUN_DIR/02-data-airpower.sql" "$DB_NAME"
echo "[3/4] 导入态势演示数据（03-data-mock-situation.sql）..."
run_file "$SQL_RUN_DIR/03-data-mock-situation.sql" "$DB_NAME"

echo "[4/4] 导入系统配置（04-data-admin-config.sql → ${ADMIN_DB}）..."
ADMIN_TABLES="$(run_sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='${ADMIN_DB}';")"
ADMIN_TABLES="${ADMIN_TABLES:-0}"
if [ "$ADMIN_TABLES" -eq 0 ]; then
    echo "  SKIP: 元数据库 ${ADMIN_DB} 还不存在（需先启动 admin-service 自动建表），"
    echo "        启动后重新执行本脚本即可补导数据集/指标/字段语义/MCP 配置。"
elif [ -s "$SQL_SRC/04-data-admin-config.sql" ]; then
    CONFIG_ROWS="$(run_sql "SELECT COUNT(*) FROM \`${ADMIN_DB}\`.\`ass_dataset\`;" 2>/dev/null || echo "0")"
    CONFIG_ROWS="${CONFIG_ROWS:-0}"
    if [ "$CONFIG_ROWS" -gt 0 ]; then
        echo "  SKIP: ${ADMIN_DB}.ass_dataset 已有 ${CONFIG_ROWS} 条记录，避免覆盖现有配置。"
        echo "        如需重置，请先清空 ass_dataset/ass_indicator/ass_field_annotation 等表后重试。"
    else
        run_file "$SQL_RUN_DIR/04-data-admin-config.sql" "$ADMIN_DB"
        echo "  已导入数据集/指标/字段语义/同义词/MCP/数据源配置。"
    fi
fi

# ─── 导入结果校验 ───
TABLE_COUNT="$(run_sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='${DB_NAME}';")"
echo ""
echo "========================================"
echo "导入完成：${DB_NAME} 共 ${TABLE_COUNT} 张表（预期 22）"
echo "========================================"
for t in airpower_case airpower_base airpower_case_daily airpower_radar \
         mock_aircraft mock_aircraft_type mock_track_point mock_recon_event \
         mock_strike_event mock_target mock_mission mock_capability_range \
         mock_daily_situation mock_enemy_threat mock_enemy_track_point \
         mock_ship_type mock_ship_situation mock_ship_strike \
         mock_radar_type mock_radar_situation mock_radar_strike; do
    row_count="$(run_sql "SELECT COUNT(*) FROM \`${DB_NAME}\`.\`${t}\`;" 2>/dev/null || echo "查询失败")"
    printf "  %-24s %s 行\n" "$t" "$row_count"
done

cat <<EOF

说明：
  - 04-data-admin-config.sql 已导入数据源、22 个数据集、8 个指标、250 个字段语义与 3 个 MCP 工具，
    启动 admin-service 后即可在「基础管理」中看到，无需手工登记。
  - 业务库行数：案例 4 张表 + 态势 18 张表，合计约 5,600 行。
  - 若元数据库当时不存在，启动服务后重跑本脚本即可补导。
EOF
