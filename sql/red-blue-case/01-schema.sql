-- 定位：红蓝对抗案例库（物理库 airpower_assessment）的完整建库脚本，含 16 张表的表结构与注释。
-- 作用：在空 MySQL 实例上重建业务库；不含业务数据，不涉及系统元数据库 assessment。
-- 执行顺序：01-schema.sql → 02-data-airpower.sql → 03-data-mock-situation.sql
-- 生成时间：2026-12-08 14:34（由 export-sql.ps1 从当前库导出，排序规则统一为 utf8mb4_0900_ai_ci）。

-- MySQL dump 10.13  Distrib 8.0.46, for Win64 (x86_64)
--
-- Host: 127.0.0.1    Database: airpower_assessment
-- ------------------------------------------------------
-- Server version	8.0.46

/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!50503 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;

--
-- Current Database: `airpower_assessment`
--

CREATE DATABASE /*!32312 IF NOT EXISTS*/ `airpower_assessment` /*!40100 DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci */ /*!80016 DEFAULT ENCRYPTION='N' */;

USE `airpower_assessment`;

--
-- Table structure for table `airpower_base`
--

DROP TABLE IF EXISTS `airpower_base`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `airpower_base` (
  `base_id` varchar(64) NOT NULL,
  `case_id` varchar(32) NOT NULL,
  `side` varchar(10) NOT NULL,
  `base_name` varchar(100) NOT NULL,
  `aircraft_type` varchar(50) DEFAULT NULL,
  `runway_status` varchar(20) DEFAULT NULL,
  `fuel_days` decimal(6,2) DEFAULT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`base_id`),
  UNIQUE KEY `uk_case_base` (`case_id`,`base_name`),
  KEY `idx_base_case` (`case_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `airpower_case`
--

DROP TABLE IF EXISTS `airpower_case`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `airpower_case` (
  `case_id` varchar(32) NOT NULL,
  `case_name` varchar(200) NOT NULL,
  `description` text,
  `region` varchar(100) DEFAULT NULL,
  `start_date` date DEFAULT NULL,
  `end_date` date DEFAULT NULL,
  `profile_version` varchar(20) DEFAULT NULL,
  `source` varchar(200) DEFAULT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`case_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `airpower_case_daily`
--

DROP TABLE IF EXISTS `airpower_case_daily`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `airpower_case_daily` (
  `record_id` bigint NOT NULL AUTO_INCREMENT,
  `case_id` varchar(32) NOT NULL,
  `stat_date` date NOT NULL,
  `side` varchar(10) NOT NULL,
  `airbase` varchar(100) NOT NULL,
  `aircraft_type` varchar(50) DEFAULT NULL,
  `sorties` int DEFAULT '0',
  `mission_success_rate` decimal(6,4) DEFAULT NULL,
  `losses` int DEFAULT '0',
  `ready_rate` decimal(6,4) DEFAULT NULL,
  `radar_hours` decimal(6,2) DEFAULT NULL,
  `fuel_days` decimal(6,2) DEFAULT NULL,
  `runway_status` varchar(20) DEFAULT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`record_id`),
  UNIQUE KEY `uk_daily` (`case_id`,`stat_date`,`side`,`airbase`,`aircraft_type`),
  KEY `idx_daily_case` (`case_id`),
  KEY `idx_daily_date` (`stat_date`)
) ENGINE=InnoDB AUTO_INCREMENT=51 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `airpower_radar`
--

DROP TABLE IF EXISTS `airpower_radar`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `airpower_radar` (
  `radar_id` varchar(64) NOT NULL,
  `case_id` varchar(32) NOT NULL,
  `radar_name` varchar(100) NOT NULL,
  `base_name` varchar(100) DEFAULT NULL,
  `side` varchar(10) DEFAULT NULL,
  `coverage_km` int DEFAULT NULL,
  `uptime_hours` decimal(6,2) DEFAULT NULL,
  `created_at` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`radar_id`),
  UNIQUE KEY `uk_case_radar` (`case_id`,`radar_name`),
  KEY `idx_radar_case` (`case_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_aircraft`
--

DROP TABLE IF EXISTS `mock_aircraft`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_aircraft` (
  `aircraft_id` varchar(32) NOT NULL COMMENT '飞机编号',
  `callsign` varchar(64) NOT NULL COMMENT '呼号，如 侦察机01',
  `type_id` varchar(32) NOT NULL COMMENT '机型编号',
  `faction` varchar(8) NOT NULL COMMENT '阵营（红方/蓝方）；我方即红方（大陆方），蓝方为敌方',
  `squadron` varchar(64) DEFAULT NULL COMMENT '所属中队',
  `base_name` varchar(64) DEFAULT NULL COMMENT '驻扎基地',
  `home_lng` decimal(10,6) DEFAULT NULL COMMENT '驻场经度',
  `home_lat` decimal(10,6) DEFAULT NULL COMMENT '驻场纬度',
  `status` varchar(16) NOT NULL DEFAULT '在役' COMMENT '状态：在役/战损/维修',
  `commission_date` date DEFAULT NULL COMMENT '列装日期',
  PRIMARY KEY (`aircraft_id`),
  KEY `idx_ac_type` (`type_id`),
  KEY `idx_ac_faction` (`faction`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='飞机档案';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_aircraft_type`
--

DROP TABLE IF EXISTS `mock_aircraft_type`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_aircraft_type` (
  `type_id` varchar(32) NOT NULL COMMENT '机型编号',
  `type_name` varchar(64) NOT NULL COMMENT '机型名称（模糊命名）',
  `faction` varchar(8) NOT NULL COMMENT '阵营（红方/蓝方）；我方即红方（大陆方），蓝方为敌方',
  `category` varchar(32) NOT NULL COMMENT '类别：侦察机/预警机/无人攻击机/无人侦察机',
  `max_speed_kmh` int NOT NULL COMMENT '最大速度 km/h',
  `cruise_speed_kmh` int NOT NULL COMMENT '巡航速度 km/h',
  `max_altitude_m` int NOT NULL COMMENT '最大升限 m',
  `max_range_km` int NOT NULL COMMENT '最大航程 km',
  `recon_radius_km` int DEFAULT '0' COMMENT '侦察半径 km',
  `strike_radius_km` int DEFAULT '0' COMMENT '打击半径 km',
  `combat_load_kg` int DEFAULT '0' COMMENT '最大载弹量 kg',
  `crew` int DEFAULT '1' COMMENT '机组人数',
  PRIMARY KEY (`type_id`),
  KEY `idx_type_faction` (`faction`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='机型档案（虚构模糊命名）';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_battle_damage`
--

DROP TABLE IF EXISTS `mock_battle_damage`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_battle_damage` (
  `damage_id` varchar(32) NOT NULL COMMENT '战损编号',
  `aircraft_id` varchar(32) NOT NULL COMMENT '飞机编号',
  `aircraft_name` varchar(64) NOT NULL COMMENT '飞机呼号',
  `faction` varchar(8) NOT NULL COMMENT '阵营（红方/蓝方）；我方即红方（大陆方），蓝方为敌方',
  `mission_id` varchar(32) DEFAULT NULL COMMENT '所属任务编号',
  `event_time` datetime NOT NULL COMMENT '战损时间',
  `event_lng` decimal(10,6) NOT NULL COMMENT '事件地点经度',
  `event_lat` decimal(10,6) NOT NULL COMMENT '事件地点纬度',
  `damage_type` varchar(16) NOT NULL COMMENT '类型：击伤/击落/迫降/事故',
  `severity` varchar(16) NOT NULL COMMENT '程度：轻损/中损/重损/坠毁',
  `caused_by` varchar(32) NOT NULL COMMENT '原因：敌防空火力/空战/机械故障',
  `confirmed` tinyint NOT NULL DEFAULT '1' COMMENT '是否确认 0/1',
  PRIMARY KEY (`damage_id`),
  KEY `idx_damage_time` (`event_time`),
  KEY `idx_damage_faction` (`faction`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='战损记录（含我方红方与敌方蓝方）';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_capability_range`
--

DROP TABLE IF EXISTS `mock_capability_range`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_capability_range` (
  `range_id` varchar(32) NOT NULL COMMENT '范围编号',
  `name` varchar(64) NOT NULL COMMENT '范围名称',
  `faction` varchar(8) NOT NULL DEFAULT '红方' COMMENT '阵营（红方/蓝方）；我方即红方（大陆方），蓝方为敌方',
  `range_type` varchar(16) NOT NULL COMMENT '类型：侦察范围/打击范围/manual',
  `lng` decimal(10,6) NOT NULL COMMENT '圆心经度',
  `lat` decimal(10,6) NOT NULL COMMENT '圆心纬度',
  `radius_km` decimal(8,1) NOT NULL COMMENT '半径 km',
  `owner_type` varchar(16) DEFAULT NULL COMMENT '归属类型：飞机/机型/基地',
  `owner_id` varchar(32) DEFAULT NULL COMMENT '归属编号',
  `aircraft_id` varchar(32) DEFAULT NULL COMMENT '关联飞机编号（legacy）',
  `mission_id` varchar(32) DEFAULT NULL COMMENT '关联任务编号（legacy）',
  `snapshot_time` datetime DEFAULT NULL COMMENT '快照时间（legacy）',
  PRIMARY KEY (`range_id`),
  KEY `idx_cr_aircraft` (`aircraft_id`),
  KEY `idx_cr_mission` (`mission_id`),
  KEY `idx_cr_time` (`snapshot_time`),
  KEY `idx_cr_type` (`range_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='[LEGACY] 作战能力范围圈（运行时由 map_builder 动态生成，本表仅供手动覆盖）';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_daily_situation`
--

DROP TABLE IF EXISTS `mock_daily_situation`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_daily_situation` (
  `stat_date` date NOT NULL COMMENT '统计日期',
  `campaign_phase` varchar(16) NOT NULL COMMENT '当日活动类型（动态派生）：低烈度日/前出日/侦察日/摩擦日/对抗日/打击日',
  `blue_sortie_count` int NOT NULL DEFAULT '0' COMMENT '蓝方（敌方）当日架次',
  `red_sortie_count` int NOT NULL DEFAULT '0' COMMENT '红方（我方）当日架次',
  `recon_event_count` int NOT NULL DEFAULT '0' COMMENT '当日侦察发现次数',
  `strike_event_count` int NOT NULL DEFAULT '0' COMMENT '当日打击次数',
  `blue_loss_today` int NOT NULL DEFAULT '0' COMMENT '蓝方（敌方）当日战损',
  `red_loss_today` int NOT NULL DEFAULT '0' COMMENT '红方（我方）当日战损',
  `blue_loss_total` int NOT NULL DEFAULT '0' COMMENT '蓝方（敌方）累计战损',
  `red_loss_total` int NOT NULL DEFAULT '0' COMMENT '红方（我方）累计战损',
  `max_threat_level` tinyint NOT NULL DEFAULT '0' COMMENT '当日最高威胁等级 0-4',
  `threat_index` tinyint NOT NULL DEFAULT '0' COMMENT '当日威胁指数 0-100',
  `enemy_patrol_active` tinyint NOT NULL DEFAULT '0' COMMENT '敌机是否出动 0/1',
  PRIMARY KEY (`stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='每日态势汇总（时间轴切片核心表）';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_enemy_threat`
--

DROP TABLE IF EXISTS `mock_enemy_threat`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_enemy_threat` (
  `threat_id` varchar(32) NOT NULL COMMENT '威胁单元编号',
  `threat_name` varchar(64) NOT NULL COMMENT '名称（圈标注名）',
  `threat_type` varchar(32) NOT NULL COMMENT '类型：远程防空阵地/中程防空阵地/预警雷达站/岸舰导弹阵地',
  `lng` decimal(10,6) NOT NULL COMMENT '经度',
  `lat` decimal(10,6) NOT NULL COMMENT '纬度',
  `detect_radius_km` int NOT NULL DEFAULT '0' COMMENT '探测半径 km',
  `strike_radius_km` int NOT NULL DEFAULT '0' COMMENT '打击半径 km',
  `threat_level` tinyint NOT NULL DEFAULT '2' COMMENT '威胁等级 1-4',
  `status` varchar(16) NOT NULL DEFAULT '活跃' COMMENT '状态：活跃/压制/摧毁',
  `note` varchar(255) DEFAULT NULL COMMENT '备注',
  PRIMARY KEY (`threat_id`),
  KEY `idx_threat_type` (`threat_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='敌方（蓝方）静态威胁单元';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_enemy_track_point`
--

DROP TABLE IF EXISTS `mock_enemy_track_point`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_enemy_track_point` (
  `id` bigint NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `enemy_aircraft_id` varchar(32) NOT NULL COMMENT '敌机编号（关联 mock_aircraft.aircraft_id 取机型/阵营）',
  `enemy_aircraft_name` varchar(64) NOT NULL COMMENT '敌机呼号',
  `mission_id` varchar(32) DEFAULT NULL COMMENT '所属任务编号',
  `seq` int NOT NULL COMMENT '航迹点序号',
  `record_time` datetime NOT NULL COMMENT '记录时间',
  `track_lng` decimal(10,6) NOT NULL COMMENT '经度',
  `track_lat` decimal(10,6) NOT NULL COMMENT '纬度',
  `altitude_m` int DEFAULT NULL COMMENT '高度 m',
  `speed_kmh` int DEFAULT NULL COMMENT '速度 km/h',
  `heading_deg` int DEFAULT NULL COMMENT '航向 角度',
  `coverage_overlap_count` int DEFAULT '0' COMMENT '与友机火力圈重叠数（预计算，按机型定值半径）',
  PRIMARY KEY (`id`),
  KEY `idx_et_aircraft` (`enemy_aircraft_id`,`seq`),
  KEY `idx_et_time` (`record_time`),
  KEY `idx_et_mission` (`mission_id`)
) ENGINE=InnoDB AUTO_INCREMENT=59 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='敌方（蓝方）航迹点（火力覆盖随飞机位置移动）';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_mission`
--

DROP TABLE IF EXISTS `mock_mission`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_mission` (
  `mission_id` varchar(32) NOT NULL COMMENT '任务编号',
  `mission_name` varchar(128) NOT NULL COMMENT '任务名称',
  `mission_type` varchar(16) NOT NULL COMMENT '类型：侦察/打击/预警/护航/巡逻',
  `aircraft_id` varchar(32) NOT NULL COMMENT '执行飞机编号',
  `aircraft_name` varchar(64) NOT NULL COMMENT '执行飞机呼号',
  `faction` varchar(8) NOT NULL DEFAULT '红方' COMMENT '阵营（红方/蓝方）；我方即红方（大陆方），蓝方为敌方',
  `target_id` varchar(32) DEFAULT NULL COMMENT '关联目标编号（打击/侦察任务）',
  `start_time` datetime NOT NULL COMMENT '开始时间',
  `end_time` datetime NOT NULL COMMENT '结束时间',
  `status` varchar(16) NOT NULL DEFAULT '完成' COMMENT '状态：完成/中止/进行中',
  `result_summary` varchar(255) DEFAULT NULL COMMENT '结果概述',
  PRIMARY KEY (`mission_id`),
  KEY `idx_mission_time` (`start_time`),
  KEY `idx_mission_type` (`mission_type`),
  KEY `idx_mission_aircraft` (`aircraft_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='飞行任务';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_recon_event`
--

DROP TABLE IF EXISTS `mock_recon_event`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_recon_event` (
  `event_id` varchar(32) NOT NULL COMMENT '事件编号',
  `aircraft_id` varchar(32) NOT NULL COMMENT '侦察机编号',
  `aircraft_name` varchar(64) NOT NULL COMMENT '侦察机呼号',
  `target_id` varchar(32) DEFAULT NULL COMMENT '发现目标编号',
  `target_name` varchar(64) DEFAULT NULL COMMENT '发现目标名称',
  `mission_id` varchar(32) DEFAULT NULL COMMENT '所属任务编号',
  `event_time` datetime NOT NULL COMMENT '发现时间',
  `event_lng` decimal(10,6) NOT NULL COMMENT '发现地点经度',
  `event_lat` decimal(10,6) NOT NULL COMMENT '发现地点纬度',
  `confidence` tinyint NOT NULL DEFAULT '80' COMMENT '置信度 0-100',
  `intel_summary` varchar(255) DEFAULT NULL COMMENT '情报摘要',
  PRIMARY KEY (`event_id`),
  KEY `idx_recon_time` (`event_time`),
  KEY `idx_recon_target` (`target_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='侦察发现事件';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_strike_event`
--

DROP TABLE IF EXISTS `mock_strike_event`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_strike_event` (
  `event_id` varchar(32) NOT NULL COMMENT '事件编号',
  `mission_id` varchar(32) NOT NULL COMMENT '所属任务编号',
  `aircraft_id` varchar(32) NOT NULL COMMENT '执行飞机编号',
  `aircraft_name` varchar(64) NOT NULL COMMENT '执行飞机呼号',
  `target_id` varchar(32) NOT NULL COMMENT '目标编号',
  `target_name` varchar(64) NOT NULL COMMENT '目标名称',
  `event_time` datetime NOT NULL COMMENT '打击时间',
  `event_lng` decimal(10,6) NOT NULL COMMENT '打击点经度（目标坐标附近）',
  `event_lat` decimal(10,6) NOT NULL COMMENT '打击点纬度',
  `weapon_type` varchar(32) NOT NULL COMMENT '弹药类型：精确制导炸弹/防区外导弹/反辐射导弹',
  `hit_result` varchar(16) NOT NULL COMMENT '结果：摧毁/受损/未命中',
  `collateral_note` varchar(255) DEFAULT NULL COMMENT '毁伤评估备注',
  PRIMARY KEY (`event_id`),
  KEY `idx_strike_time` (`event_time`),
  KEY `idx_strike_target` (`target_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='打击事件与效果评估';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_target`
--

DROP TABLE IF EXISTS `mock_target`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_target` (
  `target_id` varchar(32) NOT NULL COMMENT '目标编号',
  `target_name` varchar(64) NOT NULL COMMENT '目标名称',
  `category` varchar(32) NOT NULL COMMENT '类别：预警雷达站/指挥所/弹药库/港口设施/机场跑道/防空阵地/通信中继站/燃油储备库',
  `importance` tinyint NOT NULL DEFAULT '3' COMMENT '重要度 1-5 星',
  `lng` decimal(10,6) NOT NULL COMMENT '经度',
  `lat` decimal(10,6) NOT NULL COMMENT '纬度',
  `defense_level` tinyint NOT NULL DEFAULT '2' COMMENT '防御等级 1-5',
  `status` varchar(16) NOT NULL DEFAULT '完好' COMMENT '状态：完好/受损/摧毁',
  `destroyed_time` datetime DEFAULT NULL COMMENT '摧毁/受损时间',
  PRIMARY KEY (`target_id`),
  KEY `idx_target_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='打击目标（敌方/蓝方目标）';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_track_point`
--

DROP TABLE IF EXISTS `mock_track_point`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_track_point` (
  `id` bigint NOT NULL AUTO_INCREMENT COMMENT '自增主键',
  `aircraft_id` varchar(32) NOT NULL COMMENT '飞机编号',
  `aircraft_name` varchar(64) NOT NULL COMMENT '飞机呼号',
  `faction` varchar(8) NOT NULL DEFAULT '红方' COMMENT '阵营（红方/蓝方）；我方即红方（大陆方），蓝方为敌方',
  `mission_id` varchar(32) DEFAULT NULL COMMENT '所属任务编号',
  `seq` int NOT NULL COMMENT '航迹点序号（升序连线）',
  `record_time` datetime NOT NULL COMMENT '记录时间',
  `track_lng` decimal(10,6) NOT NULL COMMENT '经度',
  `track_lat` decimal(10,6) NOT NULL COMMENT '纬度',
  `altitude_m` int DEFAULT NULL COMMENT '高度 m',
  `speed_kmh` int DEFAULT NULL COMMENT '速度 km/h',
  `heading_deg` int DEFAULT NULL COMMENT '航向 角度',
  `vertical_rate_mps` decimal(5,1) DEFAULT NULL COMMENT '垂直速率 m/s',
  `overlap_count` int DEFAULT '0' COMMENT '处于敌方（蓝方）火力圈数量（预计算）',
  `threat_level` tinyint DEFAULT '0' COMMENT '威胁等级 0-4（预计算：0无/1低/2中/3高/4极高）',
  PRIMARY KEY (`id`),
  KEY `idx_tp_aircraft` (`aircraft_id`,`seq`),
  KEY `idx_tp_time` (`record_time`),
  KEY `idx_tp_mission` (`mission_id`)
) ENGINE=InnoDB AUTO_INCREMENT=418 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='我方（红方）航迹点（时间序列）';
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Dumping routines for database 'airpower_assessment'
--
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

-- Dump completed on 2026-12-08 14:34:19
