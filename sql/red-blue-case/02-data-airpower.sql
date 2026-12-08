-- 定位：红蓝对抗案例库中的红蓝对抗业务表数据（4 张，含基地/案例/日度事实/雷达保障等）。
-- 作用：配合 01-schema.sql 恢复案例数据；执行前需先执行 01-schema.sql。
-- 生成时间：2026-12-08 14:34。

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
-- Dumping data for table `airpower_base`
--

LOCK TABLES `airpower_base` WRITE;
/*!40000 ALTER TABLE `airpower_base` DISABLE KEYS */;
INSERT INTO `airpower_base` (`base_id`, `case_id`, `side`, `base_name`, `aircraft_type`, `runway_status`, `fuel_days`, `created_at`) VALUES ('base_blue_海门基地','case_airpower_2026','blue','海门基地','F-16C','正常',6.00,'2026-11-23 12:18:52'),('base_blue_西峡基地','case_airpower_2026','blue','西峡基地','F-35A','正常',7.00,'2026-11-23 12:18:52'),('base_red_东湾基地','case_airpower_2026','red','东湾基地','J-16','正常',6.00,'2026-11-23 12:18:52'),('base_red_北岭基地','case_airpower_2026','red','北岭基地','J-20','正常',6.00,'2026-11-23 12:18:52'),('base_red_南岭基地','case_airpower_2026','red','南岭基地','J-16','受损',NULL,'2026-11-23 12:18:52');
/*!40000 ALTER TABLE `airpower_base` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Dumping data for table `airpower_case`
--

LOCK TABLES `airpower_case` WRITE;
/*!40000 ALTER TABLE `airpower_case` DISABLE KEYS */;
INSERT INTO `airpower_case` (`case_id`, `case_name`, `description`, `region`, `start_date`, `end_date`, `profile_version`, `source`, `created_at`) VALUES ('case_airpower_2026','红蓝对抗制空权评估案例（2026-11-18 ~ 2026-11-22）','红蓝双方 5 个空军基地连续 5 天的出动、任务完成、战损、战备与雷达保障日度数据。','西太平洋某空域','2026-11-18','2026-11-22','v1.2','demo CSV → MySQL','2026-11-23 12:18:52');
/*!40000 ALTER TABLE `airpower_case` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Dumping data for table `airpower_case_daily`
--

LOCK TABLES `airpower_case_daily` WRITE;
/*!40000 ALTER TABLE `airpower_case_daily` DISABLE KEYS */;
INSERT INTO `airpower_case_daily` (`record_id`, `case_id`, `stat_date`, `side`, `airbase`, `aircraft_type`, `sorties`, `mission_success_rate`, `losses`, `ready_rate`, `radar_hours`, `fuel_days`, `runway_status`, `created_at`) VALUES (1,'case_airpower_2026','2026-11-18','red','北岭基地','J-20',15,0.8400,0,0.9000,17.00,8.00,'正常','2026-11-23 12:18:52'),(2,'case_airpower_2026','2026-11-18','red','东湾基地','J-16',12,0.8000,0,0.8500,15.00,7.00,'正常','2026-11-23 12:18:52'),(3,'case_airpower_2026','2026-11-18','red','南岭基地','J-16',11,0.7800,0,0.8400,14.00,6.00,'正常','2026-11-23 12:18:52'),(4,'case_airpower_2026','2026-11-18','blue','西峡基地','F-35A',14,0.7800,1,0.8200,22.00,7.00,'正常','2026-11-23 12:18:52'),(5,'case_airpower_2026','2026-11-18','blue','海门基地','F-16C',13,0.7400,1,0.7900,20.00,6.00,'正常','2026-11-23 12:18:52'),(6,'case_airpower_2026','2026-11-19','red','北岭基地','J-20',14,0.8300,1,0.8800,18.00,7.00,'正常','2026-11-23 12:18:52'),(7,'case_airpower_2026','2026-11-19','red','东湾基地','J-16',13,0.8100,0,0.8600,16.00,7.00,'正常','2026-11-23 12:18:52'),(8,'case_airpower_2026','2026-11-19','red','南岭基地','J-16',10,0.7900,1,0.8300,15.00,6.00,'正常','2026-11-23 12:18:52'),(9,'case_airpower_2026','2026-11-19','blue','西峡基地','F-35A',13,0.7700,1,0.8000,21.00,7.00,'正常','2026-11-23 12:18:52'),(10,'case_airpower_2026','2026-11-19','blue','海门基地','F-16C',12,0.7500,1,0.7800,21.00,6.00,'正常','2026-11-23 12:18:52'),(11,'case_airpower_2026','2026-11-20','red','北岭基地','J-20',16,0.8500,0,0.8700,17.00,8.00,'正常','2026-11-23 12:18:52'),(12,'case_airpower_2026','2026-11-20','red','东湾基地','J-16',12,0.7900,1,0.8400,15.00,6.00,'正常','2026-11-23 12:18:52'),(13,'case_airpower_2026','2026-11-20','red','南岭基地','J-16',12,0.8100,0,0.8500,14.00,5.00,'正常','2026-11-23 12:18:52'),(14,'case_airpower_2026','2026-11-20','blue','西峡基地','F-35A',15,0.7900,1,0.8100,22.00,6.00,'正常','2026-11-23 12:18:52'),(15,'case_airpower_2026','2026-11-20','blue','海门基地','F-16C',14,0.7600,2,0.8000,20.00,7.00,'正常','2026-11-23 12:18:52'),(16,'case_airpower_2026','2026-11-21','red','北岭基地','J-20',15,0.8200,0,0.8900,18.00,7.00,'正常','2026-11-23 12:18:52'),(17,'case_airpower_2026','2026-11-21','red','东湾基地','J-16',14,0.8200,0,0.8500,16.00,7.00,'正常','2026-11-23 12:18:52'),(18,'case_airpower_2026','2026-11-21','red','南岭基地','J-16',11,0.8000,1,0.8200,15.00,6.00,'正常','2026-11-23 12:18:52'),(19,'case_airpower_2026','2026-11-21','blue','西峡基地','F-35A',14,0.7800,0,0.7900,21.00,7.00,'正常','2026-11-23 12:18:52'),(20,'case_airpower_2026','2026-11-21','blue','海门基地','F-16C',13,0.7500,1,0.7700,21.00,6.00,'正常','2026-11-23 12:18:52'),(21,'case_airpower_2026','2026-11-22','red','北岭基地','J-20',13,0.8400,0,0.8600,17.00,6.00,'正常','2026-11-23 12:18:52'),(22,'case_airpower_2026','2026-11-22','red','东湾基地','J-16',13,0.8000,0,0.8300,15.00,6.00,'正常','2026-11-23 12:18:52'),(23,'case_airpower_2026','2026-11-22','red','南岭基地','J-16',10,0.7900,0,0.8100,14.00,NULL,'受损','2026-11-23 12:18:52'),(24,'case_airpower_2026','2026-11-22','blue','西峡基地','F-35A',14,0.7700,1,0.8000,22.00,7.00,'正常','2026-11-23 12:18:52'),(25,'case_airpower_2026','2026-11-22','blue','海门基地','F-16C',13,0.7400,1,0.7800,20.00,6.00,'正常','2026-11-23 12:18:52'),(46,'case_airpower_2026','2026-11-23','red','北岭基地','J-20',8,0.5200,2,0.5500,2.00,2.00,'受限','2026-11-23 13:41:09'),(47,'case_airpower_2026','2026-11-23','red','东湾基地','J-16',13,0.8000,0,0.8400,15.00,6.00,'正常','2026-11-23 13:41:09'),(48,'case_airpower_2026','2026-11-23','red','南岭基地','J-16',11,0.7900,0,0.8200,14.00,5.00,'正常','2026-11-23 13:41:09'),(49,'case_airpower_2026','2026-11-23','blue','海门基地','F-16C',13,0.7500,1,0.7800,20.00,6.00,'正常','2026-11-23 13:41:09'),(50,'case_airpower_2026','2026-11-23','blue','西峡基地','F-35A',14,0.7800,1,0.8000,22.00,7.00,'正常','2026-11-23 13:41:09');
/*!40000 ALTER TABLE `airpower_case_daily` ENABLE KEYS */;
UNLOCK TABLES;

--
-- Dumping data for table `airpower_radar`
--

LOCK TABLES `airpower_radar` WRITE;
/*!40000 ALTER TABLE `airpower_radar` DISABLE KEYS */;
INSERT INTO `airpower_radar` (`radar_id`, `case_id`, `radar_name`, `base_name`, `side`, `coverage_km`, `uptime_hours`, `created_at`) VALUES ('radar_东湾警戒雷达','case_airpower_2026','东湾警戒雷达','东湾基地','红方',260,15.00,'2026-11-23 12:18:52'),('radar_北岭警戒雷达','case_airpower_2026','北岭警戒雷达','北岭基地','红方',320,17.00,'2026-11-23 12:18:52'),('radar_南岭警戒雷达','case_airpower_2026','南岭警戒雷达','南岭基地','红方',240,14.00,'2026-11-23 12:18:52'),('radar_海门警戒雷达','case_airpower_2026','海门警戒雷达',NULL,'蓝方',300,21.00,'2026-11-23 12:18:52'),('radar_西峡远程雷达','case_airpower_2026','西峡远程雷达','西峡基地','蓝方',420,22.00,'2026-11-23 12:18:52');
/*!40000 ALTER TABLE `airpower_radar` ENABLE KEYS */;
UNLOCK TABLES;
/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

-- Dump completed on 2026-12-08 14:34:19
