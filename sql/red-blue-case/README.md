<!--
定位：sql/red-blue-case 下演示数据库脚本与元数据迁移脚本的统一使用说明。
作用：说明各 SQL 脚本对应的目标数据库、数据范围、导入顺序、导入/重新导出方法及注意事项，
      供新环境搭建、内网部署与日常数据维护时查阅。
-->

# 演示数据库脚本与元数据迁移脚本说明

> 目录：`sql/red-blue-case/`
> 适用对象：新环境搭建、内网演示部署、数据库变更后的脚本同步
> 所有命令均在仓库根目录执行，路径均为相对路径。

---

## 一、涉及的三个数据库

| 数据库 | 类型 / 位置 | 系统内对应数据源 | 作用 | 对应脚本 |
|---|---|---|---|---|
| `airpower_assessment` | MySQL | 「对抗数据库」`db_62da60ee` | 红蓝对抗案例库：案例评估、毁伤任务/记录、mock 态势表 | `01`、`02`、`03` |
| `assessment` | MySQL | 系统元数据库（admin-service 使用） | 数据源、驱动、数据集、指标、字段注解、同义词、MCP、地图服务配置 | `04` |
| `MOCK_COMBAT`（schema） | 达梦 V8 | 「演示数据源」`db_34e4302f` | 演示页面/智能问答/专题定制实际取数的演示数据 | `05`、`06` |

> 重要：`04` 元数据中登记了 20 个指向达梦「演示数据源」`MOCK_COMBAT` 的数据集，因此只恢复 MySQL 业务库并不能完整还原演示效果，需同时恢复达梦 `MOCK_COMBAT`。

---

## 二、脚本清单

| 文件 | 定位 | 目标库 | 数据范围 | 是否含删表 |
|---|---|---|---|---|
| `01-schema.sql` | 建库建表脚本 | MySQL `airpower_assessment` | 29 张表结构（8 张 `airpower_*` + 21 张 `mock_*`）及注释，不含数据 | 是（`DROP TABLE IF EXISTS`） |
| `02-data-airpower.sql` | 案例业务数据脚本 | MySQL `airpower_assessment` | 8 张 `airpower_*` 表数据（基地/日度事实/雷达保障/毁伤任务/毁伤记录/体系、区域、部队维度） | 否（仅 INSERT） |
| `03-data-mock-situation.sql` | 态势演示数据脚本 | MySQL `airpower_assessment` | 21 张 `mock_*` 表数据（飞机、机型、航迹、任务、侦察、打击、战损、舰船、雷达、目标、投送部队等） | 否（仅 INSERT） |
| `04-data-admin-config.sql` | **元数据迁移脚本** | MySQL `assessment` | 自包含：`CREATE DATABASE` + 8 张配置表建表 + 全量数据（当前 64 个数据集、41 个指标、812 条字段语义、3 个 MCP 工具） | 是（DROP 并重建 8 张配置表） |
| `05-dameng-mock-combat-schema.sql` | 达梦建表脚本 | 达梦 `MOCK_COMBAT` | 20 张表结构、主键、自定义索引与注释（5 张 `AIRPOWER_*` + 15 张 `MOCK_*`） | 是（`DROP TABLE IF EXISTS ... CASCADE`） |
| `06-dameng-mock-combat-data.sql` | 达梦演示数据脚本 | 达梦 `MOCK_COMBAT` | 20 张表全部数据（13,331 行，含 12-25 修正后的设施/部队/事件坐标、毁伤与投送部队数据） | 否（仅 INSERT） |
| `export-sql.ps1` | MySQL 一键导出工具 | MySQL | 从当前库重新导出 `01`～`04` 四个脚本 | — |
| `export-dameng-sql.ps1` | 达梦一键导出工具 | 达梦 | 从当前库重新导出 `05`、`06` 两个脚本 | — |
| `import-dameng-sql.ps1` | 达梦一键导入工具 | 达梦 | 按顺序执行 `05`、`06` 重建 `MOCK_COMBAT` | 是 |
| `tools/DmExportSql.java`、`tools/DmImportSql.java` | 达梦导出/导入执行器源码 | 达梦 | 由上述 PowerShell 脚本调用（需 JDK 11+ 与 `drivers/DmJdbcDriver11.jar`） | — |
| `generate_damage_data.py`、`generate_delivery_force_data.py` | 造数辅助脚本 | MySQL | 生成/补充毁伤与投送部队演示数据的来源脚本，非导入必需 | — |
| `rename-military-subtypes.sql` | 历史数据改名脚本 | MySQL | 历史一次性数据修正，非新环境导入必需 | — |

> `04-data-admin-config.sql` 覆盖的 8 张表：`ass_database_config`、`ass_driver`、`ass_dataset`、`ass_indicator`、`ass_field_annotation`、`ass_field_synonym`、`ass_mcp_tool`、`ass_map_service_config`。

---

## 三、新环境导入步骤

### 3.1 MySQL 部分（`01` → `02` → `03` → `04`）

**方式 A：部署脚本一键导入（Linux / Git Bash）**

```bash
bash deploy/import-demo-db.sh <MYSQL_HOST> [MYSQL_USER] [MYSQL_PASSWORD]
# 目标库已有表时默认中止，确认覆盖需追加：
FORCE=1 bash deploy/import-demo-db.sh <MYSQL_HOST> root '密码'
```

说明：`deploy/import-demo-db.sh` 会自动处理 MySQL 5.7 的排序规则降级（`utf8mb4_0900_ai_ci` → `utf8mb4_general_ci`）。
注意：当 `assessment` 库已存在且有数据集时，该脚本会跳过 `04` 的导入；需要重建元数据时请按方式 B 单独执行 `04`。

**方式 B：手动按顺序执行**

```bash
# 1) 业务库：01 内含 CREATE DATABASE / USE airpower_assessment
mysql -h <HOST> -P 3306 -u root -p --default-character-set=utf8mb4 < sql/red-blue-case/01-schema.sql
mysql -h <HOST> -P 3306 -u root -p --default-character-set=utf8mb4 -D airpower_assessment < sql/red-blue-case/02-data-airpower.sql
mysql -h <HOST> -P 3306 -u root -p --default-character-set=utf8mb4 -D airpower_assessment < sql/red-blue-case/03-data-mock-situation.sql

# 2) 元数据迁移：04 自包含建库建表与数据，直接执行即可，无需先启动 admin-service
mysql -h <HOST> -P 3306 -u root -p --default-character-set=utf8mb4 < sql/red-blue-case/04-data-admin-config.sql
```

### 3.2 达梦部分（`05` → `06`）

前提：目标达梦实例上已存在 `MOCK_COMBAT` 账号/schema，且具有建表权限；本机需安装 JDK 11+（`java`、`javac` 在 PATH 中）。

```powershell
# 方式 A：一键导入（密码未设置 DM_PASSWORD 时会交互提示）
powershell -ExecutionPolicy Bypass -File sql/red-blue-case/import-dameng-sql.ps1
# 指定连接参数
powershell -ExecutionPolicy Bypass -File sql/red-blue-case/import-dameng-sql.ps1 -DbHost 127.0.0.1 -Port 5236 -User MOCK_COMBAT
```

```powershell
# 方式 B：直接执行 SQL（DIsql 等达梦客户端），必须先执行结构脚本再执行数据脚本
# 文件开头已含 SET SCHEMA MOCK_COMBAT;
sql/red-blue-case/05-dameng-mock-combat-schema.sql
sql/red-blue-case/06-dameng-mock-combat-data.sql
```

### 3.3 导入后检查

1. MySQL：`airpower_assessment` 应有 29 张表；`assessment` 应有上述 8 张配置表及数据集/指标/字段注解数据。
2. 达梦：`MOCK_COMBAT` 下应有 20 张表，数据共 13,331 行（其中 `MOCK_SITUATION_TARGET` 2395、`MOCK_SITUATION_UNIT` 660、`MOCK_SITUATION_SHIP` 3041、`MOCK_SITUATION_AIRMISSION` 5300、`MOCK_EVENT_DETECT` 794、`MOCK_EVENT_HIT` 65、`MOCK_EVENT_AIR` 42）。
3. 启动服务后，若管理后台未看到新导入的数据集/字段注解，重启 `admin-service` 与 `interactive-page-service` 以刷新元数据缓存。
4. `04` 不包含大模型配置 `ass_llm_config`，导入后需在管理后台重新配置大模型密钥。

---

## 四、数据库改动后重新导出脚本

**约定：修改演示库后必须重新导出脚本，数据库改动与脚本改动在同一次提交中提交；`sql/red-blue-case/` 禁止加入 `.gitignore`。**

### 4.1 MySQL（导出 `01`～`04`）

```powershell
powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-sql.ps1
# 本机没有 mysql/mysqldump 时自动改用 Docker，也可显式指定：
powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-sql.ps1 -UseDocker -Container assessment-mysql
```

连接参数优先级：命令行参数 > 环境变量 > 默认值。

| 参数 | 环境变量 | 默认值 |
|---|---|---|
| `-DbHost` | `MYSQL_HOST` | `127.0.0.1` |
| `-Port` | `MYSQL_PORT` | `3306` |
| `-User` | `MYSQL_USER` | `root` |
| `-Password` | `MYSQL_PASSWORD` | 未设置时交互输入 |
| `-DbName` | `AIRPOWER_DB_NAME` | `airpower_assessment` |
| `-AdminDbName` | — | `assessment` |

说明：`02` 导出表名为 `airpower_*` 的表，`03` 导出其余表（`mock_*`）；`04` 仅导出上述 8 张配置表并自动拼装建库语句与建表语句。

### 4.2 达梦（导出 `05`、`06`）

```powershell
powershell -ExecutionPolicy Bypass -File sql/red-blue-case/export-dameng-sql.ps1
```

| 参数 | 环境变量 | 默认值 |
|---|---|---|
| `-DbHost` | `DM_HOST` | `127.0.0.1` |
| `-Port` | `DM_PORT` | `5236` |
| `-User` | `DM_USER` | `MOCK_COMBAT` |
| `-DbName` | `DM_DB` | 同 `-User` |
| `-Schema` | `DM_SCHEMA` | 同 `-User` |
| `-Password` | `DM_PASSWORD` | 未设置时交互输入 |

---

## 五、注意事项与已知情况

1. **破坏性**：`01`、`04`、`05` 都包含 DROP 语句，会覆盖目标库同名表/配置，禁止对生产库或已有业务数据的库随意执行。
2. **密码与密钥**：`04` 不包含 `ass_llm_config`（大模型密钥）和 `ass_chat_*`（会话数据），但包含 `ass_database_config` 中演示数据源的连接密码，请控制脚本分发范围。
3. **两库配合**：`04` 中的「演示数据源」`db_34e4302f` 指向达梦 `MOCK_COMBAT`，仅导入 MySQL 脚本时该数据源的 20 个数据集无法取数。
4. **达梦字符集**：`05`/`06` 为 UTF-8 编码；目标达梦实例需使用 UTF-8 字符集（本机 `SF_GET_UNICODE_FLAG()=1`）。
5. **注释乱码**：源库中 `MOCK_DELIVERY_FORCE*` 等部分表的表/字段注释为历史遗留乱码，导出脚本按原样保留，不影响表结构与数据。
6. **MySQL 5.7**：`01`～`03` 导出自 MySQL 8.0，若目标为 5.7，需将 `utf8mb4_0900_ai_ci` 替换为 `utf8mb4_general_ci`（`deploy/import-demo-db.sh` 已自动处理）。
7. **部署脚本提示文案**：`deploy/import-demo-db.sh` 中的表数量/行数提示文案为旧版，实际以导入结果为准。
