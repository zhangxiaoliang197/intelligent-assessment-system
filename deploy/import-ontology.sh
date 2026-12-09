#!/bin/bash
set -euo pipefail

# ========================================
# 定位：内网本体导入脚本，用于把「红蓝对抗制空权评估本体」导入 ontology-service。
# 作用：
#   1. 把本体 JSON 复制到宿主机数据目录 data/ontology/user_ontologies/；
#   2. 备份并清理旧索引 ontologies_index.json，让服务启动时按磁盘文件重建索引；
#   3. 写入 qa-service 默认本体 ID（data/qa/demo_airpower/ontology_id.txt），
#      使评估分析在未手工选择本体时默认使用该本体；
#   4. 重启 assessment-ontology 容器并校验本体已加载。
# 用法（在部署包根目录执行）：
#   bash deploy/import-ontology.sh
#   ONTOLOGY_FORCE=1 bash deploy/import-ontology.sh   # 目标已存在且内容不同时强制覆盖
# 说明：默认导入包内 ontology/ontology_ont_005dad28.json（ont_005dad28）；
#       如需换文件：ONTOLOGY_FILE=/path/xxx.json ONTOLOGY_ID=ont_xxx bash deploy/import-ontology.sh
# ========================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BASE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DATA_ONTOLOGY_DIR="$BASE_DIR/data/ontology"
QA_DATA_DIR="$BASE_DIR/data/qa"

ONTOLOGY_ID="${ONTOLOGY_ID:-ont_005dad28}"
SRC_FILE="${ONTOLOGY_FILE:-$BASE_DIR/ontology/ontology_ont_$ONTOLOGY_ID.json}"
TARGET_DIR="$DATA_ONTOLOGY_DIR/user_ontologies"
TARGET_FILE="$TARGET_DIR/ontology_ont_$ONTOLOGY_ID.json"
INDEX_FILE="$DATA_ONTOLOGY_DIR/ontologies_index.json"
SET_QA_DEFAULT="${SET_QA_DEFAULT:-1}"
FORCE="${ONTOLOGY_FORCE:-0}"
ONTOLOGY_HEALTH_URL="${ONTOLOGY_HEALTH_URL:-http://127.0.0.1:10256/health}"
ONTOLOGY_LIST_URL="${ONTOLOGY_LIST_URL:-http://127.0.0.1:10256/ontology/list}"

if [ ! -s "$SRC_FILE" ]; then
    echo "ERROR: 未找到本体文件 $SRC_FILE"
    echo "  请确认部署包内存在 ontology/ontology_ont_$ONTOLOGY_ID.json"
    exit 1
fi
if ! grep -q "$ONTOLOGY_ID" "$SRC_FILE"; then
    echo "ERROR: 本体文件内容中未找到 ID $ONTOLOGY_ID，请检查文件是否匹配。"
    exit 1
fi

echo "========================================"
echo "红蓝对抗制空权评估本体 - 内网导入"
echo "========================================"
echo "  本体文件: $SRC_FILE"
echo "  本体 ID : $ONTOLOGY_ID"
echo "  数据目录: $DATA_ONTOLOGY_DIR"

mkdir -p "$TARGET_DIR"

# ─── 已存在且内容不同的保护：默认中止，避免覆盖现场修改 ───
STAMP="$(date +%Y%m%d%H%M%S)"
if [ -s "$TARGET_FILE" ]; then
    if cmp -s "$SRC_FILE" "$TARGET_FILE"; then
        echo "  目标本体已存在且内容一致，跳过复制。"
    else
        if [ "$FORCE" != "1" ]; then
            echo "ERROR: 目标本体已存在且内容不同：$TARGET_FILE"
            echo "  本体可能已被现场修改过。确认覆盖请执行："
            echo "  ONTOLOGY_FORCE=1 bash deploy/import-ontology.sh"
            exit 1
        fi
        cp -f "$TARGET_FILE" "$TARGET_FILE.bak.$STAMP"
        cp -f "$SRC_FILE" "$TARGET_FILE"
        echo "  已覆盖目标本体（原文件备份为 .bak.$STAMP）"
    fi
else
    cp -f "$SRC_FILE" "$TARGET_FILE"
    echo "  已复制本体文件到 $TARGET_FILE"
fi

# ─── 清理旧索引，触发服务启动时按磁盘重建（旧索引不会自动纳入新本体）───
if [ -s "$INDEX_FILE" ]; then
    cp -f "$INDEX_FILE" "$INDEX_FILE.bak.$STAMP"
    rm -f "$INDEX_FILE"
    echo "  已备份并清理旧索引，服务启动时将自动重建"
fi

# ─── 写入 qa-service 默认本体 ID（评估分析未指定本体时使用）───
if [ "$SET_QA_DEFAULT" = "1" ]; then
    mkdir -p "$QA_DATA_DIR/demo_airpower"
    printf '%s' "$ONTOLOGY_ID" > "$QA_DATA_DIR/demo_airpower/ontology_id.txt"
    echo "  已写入 qa 默认本体: $QA_DATA_DIR/demo_airpower/ontology_id.txt"
fi

# ─── 重启本体服务（若容器已启动）───
if docker ps --format '{{.Names}}' | grep -qx "assessment-ontology"; then
    echo "  重启 assessment-ontology ..."
    docker restart assessment-ontology >/dev/null
    READY=0
    for i in $(seq 1 60); do
        if curl -fsS "$ONTOLOGY_HEALTH_URL" >/dev/null 2>&1; then
            READY=1
            echo "  本体服务已就绪（${i}s）"
            break
        fi
        sleep 1
    done
    if [ "$READY" -ne 1 ]; then
        echo "  WARNING: 本体服务 60 秒内未就绪，请查看日志：docker logs assessment-ontology"
    else
        if curl -fsS "$ONTOLOGY_LIST_URL" 2>/dev/null | grep -q "$ONTOLOGY_ID"; then
            echo "  校验通过：本体 $ONTOLOGY_ID 已出现在本体列表"
        else
            echo "  WARNING: 本体列表中未找到 $ONTOLOGY_ID，请检查 /ontology/list 返回内容"
        fi
    fi
else
    echo "  assessment-ontology 未运行，跳过重启；启动服务后会自动加载该本体。"
fi

cat <<EOF

导入完成。使用方式：
  1. 打开问答/评估分析页面，在「动态本体」处选择「红蓝对抗制空权评估本体」
  2. 未手工选择时，评估分析默认使用 $ONTOLOGY_ID
  3. 若列表未显示，执行 docker logs assessment-ontology 查看索引重建日志
EOF
