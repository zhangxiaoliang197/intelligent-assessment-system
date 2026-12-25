-- ============================================================
-- 智能评估系统 - MySQL 初始化脚本
-- 用途：在新机器上自动建立数据库、表及初始数据
-- 用法：mysql -u root -p < init-mysql.sql
-- ============================================================

-- 变量（可在此修改默认值）
-- 数据库名、用户、密码
SET @db_name = 'assessment';
SET @db_user = 'root';
SET @db_password = 'root';

-- ============================================================
-- 1. 创建数据库
-- ============================================================
CREATE DATABASE IF NOT EXISTS `assessment`
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE `assessment`;

-- ============================================================
-- 2. 创建表结构
-- ============================================================

-- 2.1 数据库连接配置
CREATE TABLE IF NOT EXISTS `ass_database_config` (
    `id`            VARCHAR(32)   NOT NULL,
    `name`          VARCHAR(100)  NOT NULL,
    `type`          VARCHAR(50)   NOT NULL,
    `host`          VARCHAR(255)  DEFAULT NULL,
    `port`          INT           DEFAULT NULL,
    `db_name`       VARCHAR(100)  DEFAULT NULL,
    `username`      VARCHAR(100)  DEFAULT NULL,
    `password`      VARCHAR(255)  DEFAULT NULL,
    `status`        VARCHAR(20)   DEFAULT '未连接',
    `db_version`    VARCHAR(200)  DEFAULT NULL,
    `latency`       VARCHAR(20)   DEFAULT NULL,
    `error_msg`     VARCHAR(500)  DEFAULT NULL,
    `create_time`   DATETIME      DEFAULT NULL,
    `update_time`   DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.2 数据集
CREATE TABLE IF NOT EXISTS `ass_dataset` (
    `id`            VARCHAR(32)   NOT NULL,
    `name`          VARCHAR(200)  NOT NULL,
    `description`   TEXT          DEFAULT NULL,
    `database_id`   VARCHAR(32)   DEFAULT NULL,
    `table_name`    VARCHAR(200)  DEFAULT NULL,
    `sql_text`      TEXT          DEFAULT NULL,
    `allowed_user_ids` TEXT       DEFAULT NULL,
    `allowed_team_ids` TEXT       DEFAULT NULL,
    `allowed_columns` TEXT        DEFAULT NULL,
    `sensitive_columns` TEXT      DEFAULT NULL,
    `schema_version` INT          DEFAULT 1,
    `semantic_json` TEXT          DEFAULT NULL,
    `annotation_validated_at`        DATETIME     DEFAULT NULL,
    `annotation_structure_fingerprint` VARCHAR(64) DEFAULT NULL,
    `records`       INT           DEFAULT 0,
    `last_executed` DATETIME      DEFAULT NULL,
    `create_time`   DATETIME      DEFAULT NULL,
    `update_time`   DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.3 字段标注
CREATE TABLE IF NOT EXISTS `ass_field_annotation` (
    `id`               VARCHAR(32)   NOT NULL,
    `dataset_id`       VARCHAR(32)   NOT NULL,
    `table_name`       VARCHAR(200)  NOT NULL,
    `column_name`      VARCHAR(200)  NOT NULL,
    `column_type`      VARCHAR(100)  DEFAULT NULL,
    `is_primary_key`   TINYINT(1)    DEFAULT NULL,
    `is_nullable`      TINYINT(1)    DEFAULT NULL,
    `column_comment`   VARCHAR(500)  DEFAULT NULL,
    `annotation`       TEXT          DEFAULT NULL,
    `business_meaning` TEXT          DEFAULT NULL,
    `data_category`    VARCHAR(100)  DEFAULT NULL,
    `value_range`      TEXT          DEFAULT NULL,
    `data_sample`      TEXT          DEFAULT NULL,
    `provenance_json`  TEXT          DEFAULT NULL,
    `semantic_json`    TEXT          DEFAULT NULL,
    `create_time`      DATETIME      DEFAULT NULL,
    `update_time`      DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`),
    INDEX `idx_fa_dataset` (`dataset_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.4 语义注解草稿（LLM 生成 + 人工审核；未通过审核前对运行期不可见）
CREATE TABLE IF NOT EXISTS `ass_annotation_draft` (
    `id`              VARCHAR(32)   NOT NULL,
    `dataset_id`      VARCHAR(32)   NOT NULL,
    `table_name`      VARCHAR(200)  DEFAULT NULL,
    `batch_id`        VARCHAR(32)   DEFAULT NULL,
    `scope`           VARCHAR(16)   DEFAULT 'field',
    `column_name`     VARCHAR(200)  DEFAULT NULL,
    `draft_json`      TEXT          DEFAULT NULL,
    `status`          VARCHAR(16)   DEFAULT 'draft',
    `source`          VARCHAR(16)   DEFAULT 'llm',
    `model`           VARCHAR(100)  DEFAULT NULL,
    `prompt_hash`     VARCHAR(64)   DEFAULT NULL,
    `tokens`          INT           DEFAULT NULL,
    `issues_json`     TEXT          DEFAULT NULL,
    `warnings_json`   TEXT          DEFAULT NULL,
    `sampled_json`    TEXT          DEFAULT NULL,
    `created_by`      VARCHAR(64)   DEFAULT NULL,
    `create_time`     DATETIME      DEFAULT NULL,
    `update_time`     DATETIME      DEFAULT NULL,
    `reviewed_by`     VARCHAR(64)   DEFAULT NULL,
    `reviewed_at`     DATETIME      DEFAULT NULL,
    `review_remark`   VARCHAR(500)  DEFAULT NULL,
    PRIMARY KEY (`id`),
    INDEX `idx_ad_dataset` (`dataset_id`),
    INDEX `idx_ad_batch` (`batch_id`),
    INDEX `idx_ad_status` (`dataset_id`, `status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.5 指标
CREATE TABLE IF NOT EXISTS `ass_indicator` (
    `id`                 VARCHAR(32)   NOT NULL,
    `name`               VARCHAR(200)  NOT NULL,
    `category`           VARCHAR(100)  DEFAULT NULL,
    `formula`            TEXT          DEFAULT NULL,
    `description`        TEXT          DEFAULT NULL,
    `weight`             DOUBLE        DEFAULT NULL,
    `dataset_id`         VARCHAR(32)   DEFAULT NULL,
    `field_mapping`      TEXT          DEFAULT NULL,
    `calculation_method` TEXT          DEFAULT NULL,
    `create_time`        DATETIME      DEFAULT NULL,
    `update_time`        DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`),
    INDEX `idx_ind_dataset` (`dataset_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.5 大模型配置
CREATE TABLE IF NOT EXISTS `ass_llm_config` (
    `id`          VARCHAR(32)   NOT NULL,
    `name`        VARCHAR(100)  NOT NULL,
    `llm_type`    VARCHAR(50)   NOT NULL,
    `api_url`     VARCHAR(500)  DEFAULT NULL,
    `api_key`     VARCHAR(500)  DEFAULT NULL,
    `model`       VARCHAR(100)  DEFAULT NULL,
    `temperature` DOUBLE        DEFAULT NULL,
    `max_tokens`  INT           DEFAULT NULL,
    `top_p`       DOUBLE        DEFAULT NULL,
    `is_active`   TINYINT(1)    NOT NULL DEFAULT 0,
    `create_time` DATETIME      DEFAULT NULL,
    `update_time` DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.6 数据库驱动
CREATE TABLE IF NOT EXISTS `ass_driver` (
    `id`             VARCHAR(32)   NOT NULL,
    `name`           VARCHAR(100)  NOT NULL,
    `driver_class`   VARCHAR(200)  DEFAULT NULL,
    `url_template`   VARCHAR(500)  DEFAULT NULL,
    `jar_file_name`  VARCHAR(200)  DEFAULT NULL,
    `jar_file_path`  VARCHAR(500)  DEFAULT NULL,
    `create_time`    DATETIME      DEFAULT NULL,
    `update_time`    DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.7 地图服务配置
CREATE TABLE IF NOT EXISTS `ass_map_service_config` (
    `id`          VARCHAR(32)   NOT NULL,
    `name`        VARCHAR(100)  NOT NULL,
    `map_type`    VARCHAR(50)   NOT NULL,
    `base_url`    VARCHAR(500)  DEFAULT NULL,
    `is_active`   TINYINT(1)    NOT NULL DEFAULT 0,
    `create_time` DATETIME      DEFAULT NULL,
    `update_time` DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2.8 历史态势图产物表（留底保留，已无服务读写；原由 situation-service 经 admin-service CRUD）
CREATE TABLE IF NOT EXISTS `situation_report` (
    `id`            VARCHAR(40)   NOT NULL,
    `title`         VARCHAR(200)  NOT NULL,
    `query`         TEXT          DEFAULT NULL,
    `source`        VARCHAR(20)   DEFAULT NULL,
    `user_id`       VARCHAR(64)   DEFAULT NULL,
    `team_ids`      VARCHAR(255)  DEFAULT NULL,
    `status`        VARCHAR(20)   NOT NULL DEFAULT 'generating',
    `snapshot_json` LONGTEXT      DEFAULT NULL,
    `share_token`   VARCHAR(64)   DEFAULT NULL,
    `share_expires_at` DATETIME   DEFAULT NULL,
    `created_at`    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `updated_at`    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (`id`),
    INDEX `idx_user` (`user_id`),
    INDEX `idx_team` (`team_ids`),
    INDEX `idx_share` (`share_token`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='态势图产物';

-- Existing deployments may already have situation_report. Keep this migration idempotent.
SET @share_expiry_exists = (
    SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'situation_report'
      AND COLUMN_NAME = 'share_expires_at'
);
SET @share_expiry_sql = IF(
    @share_expiry_exists = 0,
    'ALTER TABLE situation_report ADD COLUMN share_expires_at DATETIME DEFAULT NULL AFTER share_token',
    'SELECT 1'
);
PREPARE share_expiry_stmt FROM @share_expiry_sql;
EXECUTE share_expiry_stmt;
DEALLOCATE PREPARE share_expiry_stmt;

-- 2.9 聊天会话主表
CREATE TABLE IF NOT EXISTS `ass_chat_session` (
    `id`              VARCHAR(50)   NOT NULL,
    `user_id`         VARCHAR(64)   NOT NULL DEFAULT '',
    `type`            VARCHAR(20)   NOT NULL COMMENT 'qa|indicator|evaluation',
    `title`           VARCHAR(200)  NOT NULL DEFAULT '' COMMENT '会话标题',
    `stage`           VARCHAR(30)   DEFAULT NULL COMMENT 'indicator专用阶段',
    `extra_data`      MEDIUMTEXT    DEFAULT NULL COMMENT '画布布局/板块刷新快照/数据源绑定等扩展数据',
    `message_count`   INT           NOT NULL DEFAULT 0,
    `last_active_at`  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `create_time`     DATETIME      DEFAULT NULL,
    `update_time`     DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`),
    INDEX `idx_cs_type` (`user_id`, `type`, `last_active_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='聊天会话';

-- 2.10 聊天消息
CREATE TABLE IF NOT EXISTS `ass_chat_message` (
    `id`              VARCHAR(32)   NOT NULL,
    `session_id`      VARCHAR(50)   NOT NULL,
    `role`            VARCHAR(16)   NOT NULL COMMENT 'user|assistant|system',
    `content`         TEXT          DEFAULT NULL COMMENT '消息正文',
    `sequence_num`    INT           NOT NULL COMMENT '消息序号',
    `metadata`        MEDIUMTEXT    DEFAULT NULL COMMENT 'JSON: 三类对话的结构化差异数据',
    `create_time`     DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`),
    INDEX `idx_cm_session` (`session_id`),
    INDEX `idx_cm_seq` (`session_id`, `sequence_num`),
    CONSTRAINT `fk_cm_session` FOREIGN KEY (`session_id`) REFERENCES `ass_chat_session`(`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='聊天消息';

-- 2.11 LLM 上下文
CREATE TABLE IF NOT EXISTS `ass_chat_context` (
    `session_id`      VARCHAR(50)   NOT NULL,
    `context_type`    VARCHAR(20)   NOT NULL DEFAULT 'full' COMMENT 'full|summary',
    `content`         TEXT          DEFAULT NULL COMMENT '拼接好的上下文文本',
    `message_range`   VARCHAR(50)   DEFAULT NULL COMMENT '如 seq:3-12',
    `token_estimate`  INT           DEFAULT NULL,
    `create_time`     DATETIME      DEFAULT NULL,
    PRIMARY KEY (`session_id`, `context_type`),
    CONSTRAINT `fk_cc_session` FOREIGN KEY (`session_id`) REFERENCES `ass_chat_session`(`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='LLM上下文';

-- 2.12 聊天历史索引（列表快照）
CREATE TABLE IF NOT EXISTS `ass_chat_history` (
    `id`              VARCHAR(32)   NOT NULL,
    `session_id`      VARCHAR(50)   NOT NULL,
    `user_id`         VARCHAR(64)   NOT NULL,
    `type`            VARCHAR(20)   NOT NULL,
    `title`           VARCHAR(200)  NOT NULL,
    `summary`         VARCHAR(500)  NOT NULL DEFAULT '',
    `skill_id`        VARCHAR(50)   DEFAULT NULL COMMENT 'evaluation专用',
    `create_time`     DATETIME      DEFAULT NULL,
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_ch_session` (`session_id`),
    INDEX `idx_ch_user_type` (`user_id`, `type`, `create_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='聊天历史索引';

-- ============================================================
-- 3. 插入初始数据（仅当表为空时）
-- ============================================================

-- 3.1 数据库驱动（JAR 包需放在项目 drivers/ 目录下）
INSERT IGNORE INTO `ass_driver` (`id`, `name`, `driver_class`, `url_template`, `jar_file_name`, `jar_file_path`, `create_time`, `update_time`)
VALUES
('driver_mysql',      'MySQL',           'com.mysql.cj.jdbc.Driver',               'jdbc:mysql://{host}:{port}/{database}?useSSL=false&serverTimezone=Asia/Shanghai&connectionCollation=utf8mb4_unicode_ci&sessionVariables=character_set_client=utf8mb4,character_set_connection=utf8mb4,character_set_results=utf8mb4', 'mysql-connector-j.jar',  'drivers/mysql-connector-j.jar',  NOW(), NOW()),
('driver_postgresql', 'PostgreSQL',      'org.postgresql.Driver',                  'jdbc:postgresql://{host}:{port}/{database}', 'postgresql.jar', 'drivers/postgresql.jar', NOW(), NOW()),
('driver_sqlserver',  'SQL Server',      'com.microsoft.sqlserver.jdbc.SQLServerDriver', 'jdbc:sqlserver://{host}:{port};databaseName={database}', 'mssql-jdbc.jar', 'drivers/mssql-jdbc.jar', NOW(), NOW()),
('driver_oracle',     'Oracle',          'oracle.jdbc.OracleDriver',               'jdbc:oracle:thin:@//{host}:{port}/{database}', NULL, NULL, NOW(), NOW()),
('driver_dameng',     '达梦数据库V8.1',    'dm.jdbc.driver.DmDriver',                'jdbc:dm://{host}:{port}/{database}', NULL, NULL, NOW(), NOW());

-- 3.2 默认大模型配置（DeepSeek）
INSERT IGNORE INTO `ass_llm_config` (`id`, `name`, `llm_type`, `api_url`, `api_key`, `model`, `temperature`, `max_tokens`, `top_p`, `is_active`, `create_time`, `update_time`)
VALUES ('llm_001', 'DeepSeek 默认', 'deepseek', 'https://api.deepseek.com/v1', '', 'deepseek-chat', 0.7, 2000, 0.9, 1, NOW(), NOW());

-- 3.3 默认地图服务配置：高德在线底图（启用）+ GeoWebCache（备用）
INSERT IGNORE INTO `ass_map_service_config` (`id`, `name`, `map_type`, `base_url`, `is_active`, `create_time`, `update_time`)
VALUES ('map_001', 'GeoWebCache 内网地图（默认）', 'geowebcache', '/geowebcache', 1, NOW(), NOW());
INSERT IGNORE INTO `ass_map_service_config` (`id`, `name`, `map_type`, `base_url`, `is_active`, `create_time`, `update_time`)
VALUES ('map_amap_001', '高德在线底图（备用）', 'amap', '/amap-tiles', 0, NOW(), NOW());

-- ============================================================
-- 完成
-- ============================================================
SELECT '========================================' AS '';
SELECT '  MySQL 初始化完成！' AS '';
SELECT '  数据库: assessment' AS '';
SELECT '  表: ass_database_config, ass_dataset, ass_field_annotation, ass_indicator, ass_llm_config, ass_driver, ass_map_service_config, situation_report, ass_chat_session, ass_chat_message, ass_chat_context, ass_chat_history' AS '';
SELECT '  默认 LLM: DeepSeek (llm_001, 已激活)' AS '';
SELECT '  默认地图: GeoWebCache 内网地图 (map_001, 已启用)，高德底图作为备用' AS '';
SELECT '========================================' AS '';
