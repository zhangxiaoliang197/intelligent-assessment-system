-- 定位：红蓝对抗案例库（物理库 airpower_assessment）的完整建库脚本，含 22 张表的表结构与注释。
-- 作用：在空 MySQL 实例上重建业务库；不含业务数据，不涉及系统元数据库 assessment。
-- 执行顺序：01-schema.sql → 02-data-airpower.sql → 03-data-mock-situation.sql
-- 生成时间：2026-12-09 14:35（由 export-sql.ps1 从当前库导出，排序规则统一为 utf8mb4_0900_ai_ci）。

-- MySQL dump 10.13  Distrib 8.0.46, for Linux (x86_64)
--
-- Host: localhost    Database: airpower_assessment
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
  `lng` decimal(10,6) DEFAULT NULL COMMENT '基地经度(WGS84)',
  `lat` decimal(10,6) DEFAULT NULL COMMENT '基地纬度(WGS84)',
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
) ENGINE=InnoDB AUTO_INCREMENT=201 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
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
  `aircraft_id` varchar(32) NOT NULL,
  `callsign` varchar(64) DEFAULT NULL,
  `type_id` varchar(16) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `squadron` varchar(64) DEFAULT NULL,
  `base_name` varchar(64) DEFAULT NULL,
  `home_lng` decimal(10,6) DEFAULT NULL,
  `home_lat` decimal(10,6) DEFAULT NULL,
  `status` varchar(16) DEFAULT NULL,
  `commission_date` date DEFAULT NULL,
  PRIMARY KEY (`aircraft_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_aircraft_type`
--

DROP TABLE IF EXISTS `mock_aircraft_type`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_aircraft_type` (
  `type_id` varchar(16) NOT NULL,
  `type_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `category` varchar(32) DEFAULT NULL,
  `max_speed_kmh` int DEFAULT NULL,
  `cruise_speed_kmh` int DEFAULT NULL,
  `max_altitude_m` int DEFAULT NULL,
  `max_range_km` int DEFAULT NULL,
  `recon_radius_km` int DEFAULT NULL,
  `strike_radius_km` int DEFAULT NULL,
  `combat_load_kg` int DEFAULT NULL,
  `crew` int DEFAULT NULL,
  PRIMARY KEY (`type_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_battle_damage`
--

DROP TABLE IF EXISTS `mock_battle_damage`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_battle_damage` (
  `damage_id` varchar(32) NOT NULL,
  `aircraft_id` varchar(32) DEFAULT NULL,
  `aircraft_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `mission_id` varchar(32) DEFAULT NULL,
  `event_time` datetime DEFAULT NULL,
  `event_lng` decimal(10,6) DEFAULT NULL,
  `event_lat` decimal(10,6) DEFAULT NULL,
  `damage_type` varchar(32) DEFAULT NULL,
  `severity` varchar(16) DEFAULT NULL,
  `caused_by` varchar(64) DEFAULT NULL,
  `confirmed` tinyint DEFAULT NULL,
  PRIMARY KEY (`damage_id`),
  KEY `idx_aircraft` (`aircraft_id`),
  KEY `idx_mission` (`mission_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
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
  `mission_id` varchar(32) NOT NULL,
  `mission_name` varchar(64) DEFAULT NULL,
  `mission_type` varchar(32) DEFAULT NULL,
  `aircraft_id` varchar(32) DEFAULT NULL,
  `aircraft_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `target_id` varchar(32) DEFAULT NULL,
  `start_time` datetime DEFAULT NULL,
  `end_time` datetime DEFAULT NULL,
  `status` varchar(16) DEFAULT NULL,
  `result_summary` varchar(200) DEFAULT NULL,
  PRIMARY KEY (`mission_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_radar_situation`
--

DROP TABLE IF EXISTS `mock_radar_situation`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_radar_situation` (
  `id` varchar(48) NOT NULL,
  `radar_id` varchar(32) DEFAULT NULL,
  `radar_name` varchar(64) DEFAULT NULL,
  `radar_type` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `record_time` datetime DEFAULT NULL,
  `lng` decimal(10,6) DEFAULT NULL,
  `lat` decimal(10,6) DEFAULT NULL,
  `detect_range_km` int DEFAULT NULL,
  `recon_range_km` int DEFAULT NULL,
  `status` varchar(16) DEFAULT NULL,
  `strength` int DEFAULT NULL,
  `threat_level` int DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_radar` (`radar_id`),
  KEY `idx_time` (`record_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_radar_strike`
--

DROP TABLE IF EXISTS `mock_radar_strike`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_radar_strike` (
  `event_id` varchar(32) NOT NULL,
  `radar_id` varchar(32) DEFAULT NULL,
  `radar_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL COMMENT '属方（红方/蓝方）',
  `event_time` datetime DEFAULT NULL,
  `lng` decimal(10,6) DEFAULT NULL,
  `lat` decimal(10,6) DEFAULT NULL,
  `weapon_type` varchar(64) DEFAULT NULL,
  `attacker` varchar(64) DEFAULT NULL,
  `hit_result` varchar(32) DEFAULT NULL,
  `damage_level` varchar(16) DEFAULT NULL,
  `note` varchar(200) DEFAULT NULL,
  PRIMARY KEY (`event_id`),
  KEY `idx_radar` (`radar_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_radar_type`
--

DROP TABLE IF EXISTS `mock_radar_type`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_radar_type` (
  `type_id` varchar(16) NOT NULL,
  `type_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `category` varchar(32) DEFAULT NULL,
  `band` varchar(16) DEFAULT NULL,
  `detect_range_km` int DEFAULT NULL,
  `recon_range_km` int DEFAULT NULL,
  `track_capacity` int DEFAULT NULL,
  `mobility` varchar(16) DEFAULT NULL,
  PRIMARY KEY (`type_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_recon_event`
--

DROP TABLE IF EXISTS `mock_recon_event`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_recon_event` (
  `event_id` varchar(32) NOT NULL,
  `aircraft_id` varchar(32) DEFAULT NULL,
  `aircraft_name` varchar(64) DEFAULT NULL,
  `target_id` varchar(32) DEFAULT NULL,
  `target_name` varchar(64) DEFAULT NULL,
  `mission_id` varchar(32) DEFAULT NULL,
  `event_time` datetime DEFAULT NULL,
  `event_lng` decimal(10,6) DEFAULT NULL,
  `event_lat` decimal(10,6) DEFAULT NULL,
  `confidence` tinyint DEFAULT NULL,
  `intel_summary` varchar(200) DEFAULT NULL,
  PRIMARY KEY (`event_id`),
  KEY `idx_aircraft` (`aircraft_id`),
  KEY `idx_target` (`target_id`),
  KEY `idx_mission` (`mission_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_ship_situation`
--

DROP TABLE IF EXISTS `mock_ship_situation`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_ship_situation` (
  `id` varchar(48) NOT NULL,
  `ship_id` varchar(32) DEFAULT NULL,
  `ship_name` varchar(64) DEFAULT NULL,
  `ship_type` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `mission_id` varchar(32) DEFAULT NULL,
  `record_time` datetime DEFAULT NULL,
  `lng` decimal(10,6) DEFAULT NULL,
  `lat` decimal(10,6) DEFAULT NULL,
  `speed_kn` decimal(6,1) DEFAULT NULL,
  `heading_deg` int DEFAULT NULL,
  `status` varchar(16) DEFAULT NULL,
  `strength` int DEFAULT NULL,
  `threat_level` int DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_ship` (`ship_id`),
  KEY `idx_time` (`record_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_ship_strike`
--

DROP TABLE IF EXISTS `mock_ship_strike`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_ship_strike` (
  `event_id` varchar(32) NOT NULL,
  `ship_id` varchar(32) DEFAULT NULL,
  `ship_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL COMMENT '属方（红方/蓝方）',
  `event_time` datetime DEFAULT NULL,
  `lng` decimal(10,6) DEFAULT NULL,
  `lat` decimal(10,6) DEFAULT NULL,
  `weapon_type` varchar(64) DEFAULT NULL,
  `attacker` varchar(64) DEFAULT NULL,
  `hit_result` varchar(32) DEFAULT NULL,
  `damage_level` varchar(16) DEFAULT NULL,
  `note` varchar(200) DEFAULT NULL,
  PRIMARY KEY (`event_id`),
  KEY `idx_ship` (`ship_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_ship_type`
--

DROP TABLE IF EXISTS `mock_ship_type`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_ship_type` (
  `type_id` varchar(16) NOT NULL,
  `type_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `category` varchar(32) DEFAULT NULL,
  `displacement_t` int DEFAULT NULL,
  `max_speed_kn` int DEFAULT NULL,
  `cruise_range_nm` int DEFAULT NULL,
  `crew` int DEFAULT NULL,
  `main_weapon` varchar(100) DEFAULT NULL,
  `air_defense_range_km` int DEFAULT NULL,
  PRIMARY KEY (`type_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_strike_event`
--

DROP TABLE IF EXISTS `mock_strike_event`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_strike_event` (
  `event_id` varchar(32) NOT NULL,
  `mission_id` varchar(32) DEFAULT NULL,
  `aircraft_id` varchar(32) DEFAULT NULL,
  `aircraft_name` varchar(64) DEFAULT NULL,
  `target_id` varchar(32) DEFAULT NULL,
  `target_name` varchar(64) DEFAULT NULL,
  `event_time` datetime DEFAULT NULL,
  `event_lng` decimal(10,6) DEFAULT NULL,
  `event_lat` decimal(10,6) DEFAULT NULL,
  `weapon_type` varchar(64) DEFAULT NULL,
  `hit_result` varchar(32) DEFAULT NULL,
  `collateral_note` varchar(200) DEFAULT NULL,
  PRIMARY KEY (`event_id`),
  KEY `idx_target` (`target_id`),
  KEY `idx_mission` (`mission_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_target`
--

DROP TABLE IF EXISTS `mock_target`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_target` (
  `target_id` varchar(32) NOT NULL,
  `target_name` varchar(64) DEFAULT NULL,
  `category` varchar(32) DEFAULT NULL,
  `importance` int DEFAULT NULL,
  `lng` decimal(10,6) DEFAULT NULL,
  `lat` decimal(10,6) DEFAULT NULL,
  `defense_level` varchar(16) DEFAULT NULL,
  `status` varchar(16) DEFAULT NULL,
  `destroyed_time` datetime DEFAULT NULL,
  PRIMARY KEY (`target_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `mock_track_point`
--

DROP TABLE IF EXISTS `mock_track_point`;
/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `mock_track_point` (
  `id` varchar(48) NOT NULL,
  `aircraft_id` varchar(32) DEFAULT NULL,
  `aircraft_name` varchar(64) DEFAULT NULL,
  `faction` varchar(16) DEFAULT NULL,
  `mission_id` varchar(32) DEFAULT NULL,
  `seq` int DEFAULT NULL,
  `record_time` datetime DEFAULT NULL,
  `track_lng` decimal(10,6) DEFAULT NULL,
  `track_lat` decimal(10,6) DEFAULT NULL,
  `altitude_m` int DEFAULT NULL,
  `speed_kmh` int DEFAULT NULL,
  `heading_deg` int DEFAULT NULL,
  `vertical_rate_mps` decimal(6,1) DEFAULT NULL,
  `overlap_count` int DEFAULT NULL,
  `threat_level` int DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_aircraft` (`aircraft_id`),
  KEY `idx_time` (`record_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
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

-- Dump completed on 2026-12-09 14:35:26
