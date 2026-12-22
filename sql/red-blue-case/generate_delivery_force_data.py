# -*- coding: utf-8 -*-
# 定位：红蓝对抗案例库「投送部队」mock 数据的可重复生成脚本（与 generate_damage_data.py 同类工具）。
# 作用：生成并写入 mock_delivery_force（投送集团态势与投送统计）、
#       mock_delivery_force_situation（投送集团态势轨迹）、mock_delivery_force_strike（投送部队交战事件）
#       三张表；数据坐标位于泉州东侧海面并整体向东推进，时间轴与现有 mock_ship_situation 对齐。
# 用法：python sql/red-blue-case/generate_delivery_force_data.py
#       连接参数取环境变量 MYSQL_HOST/MYSQL_PORT/MYSQL_USER/MYSQL_PASSWORD/AIRPOWER_DB_NAME（缺省本机 root/root）。
# 设计约束：固定随机种子可重复生成；状态、战力、投送成功数量与交战事件前后自洽；仅清理并重建本脚本负责的三张表。
import math
import os
import random
from datetime import datetime, timedelta

import pymysql

random.seed(20261222)

DB_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "127.0.0.1"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", "root"),
    "database": os.getenv("AIRPOWER_DB_NAME", "airpower_assessment"),
    "charset": "utf8mb4",
}

T_START = datetime(2026, 7, 16, 8, 0, 0)
STEP_MINUTES = 30
POINT_COUNT = 24  # 08:00 ~ 19:30，每 30 分钟一个态势点

# ── 投送集团计划：6 个红方投送集团，分别对应 6 艘红方两栖舰船 ──
# 航线全部位于泉州东侧海面（约 119.0°E~120.3°E、24.3°N~24.9°N），经度由西向东递增。
FORCE_PLANS = [
    {
        "force_id": "DF-R-01", "force_name": "投送集团1", "unit_type": "两栖合成营",
        "ship_ids": "SH-R-06-01", "ship_names": "071型船坞登陆01",
        "planned_personnel": 1200, "planned_equipment": 180,
        "final_personnel": 860, "final_equipment": 129,
        "final_status": "投送中", "start_lng": 119.10, "end_lng": 120.15,
        "start_lat": 24.88, "end_lat": 24.90, "base_speed": 15.0, "deliver_start": 8,
    },
    {
        "force_id": "DF-R-02", "force_name": "投送集团2", "unit_type": "装甲突击群",
        "ship_ids": "SH-R-06-02", "ship_names": "071型船坞登陆02",
        "planned_personnel": 1000, "planned_equipment": 160,
        "final_personnel": 620, "final_equipment": 99,
        "final_status": "受袭受阻", "start_lng": 119.25, "end_lng": 120.30,
        "start_lat": 24.72, "end_lat": 24.67, "base_speed": 14.0, "deliver_start": 7,
    },
    {
        "force_id": "DF-R-03", "force_name": "投送集团3", "unit_type": "登陆步兵营",
        "ship_ids": "SH-R-06-03", "ship_names": "071型船坞登陆03",
        "planned_personnel": 800, "planned_equipment": 120,
        "final_personnel": 450, "final_equipment": 68,
        "final_status": "受袭受阻", "start_lng": 119.05, "end_lng": 120.05,
        "start_lat": 24.58, "end_lat": 24.61, "base_speed": 13.5, "deliver_start": 6,
    },
    {
        "force_id": "DF-R-04", "force_name": "投送集团4", "unit_type": "两栖装甲营",
        "ship_ids": "SH-R-07-01", "ship_names": "075型两栖攻击01",
        "planned_personnel": 900, "planned_equipment": 140,
        "final_personnel": 640, "final_equipment": 100,
        "final_status": "投送中", "start_lng": 119.30, "end_lng": 120.20,
        "start_lat": 24.45, "end_lat": 24.41, "base_speed": 16.0, "deliver_start": 8,
    },
    {
        "force_id": "DF-R-05", "force_name": "投送集团5", "unit_type": "炮兵保障群",
        "ship_ids": "SH-R-07-02", "ship_names": "075型两栖攻击02",
        "planned_personnel": 700, "planned_equipment": 110,
        "final_personnel": 210, "final_equipment": 33,
        "final_status": "投送中", "start_lng": 119.00, "end_lng": 119.90,
        "start_lat": 24.38, "end_lat": 24.40, "base_speed": 14.5, "deliver_start": 10,
    },
    {
        "force_id": "DF-R-06", "force_name": "投送集团6", "unit_type": "后勤保障营",
        "ship_ids": "SH-R-07-03", "ship_names": "075型两栖攻击03",
        "planned_personnel": 600, "planned_equipment": 90,
        "final_personnel": 560, "final_equipment": 84,
        "final_status": "已上岸", "start_lng": 119.10, "end_lng": 120.00,
        "start_lat": 24.80, "end_lat": 24.78, "base_speed": 14.0, "deliver_start": 4,
    },
]
FORCE_MAP = {plan["force_id"]: plan for plan in FORCE_PLANS}

# ── 交战事件计划：覆盖空舰打击/反舰打击/鱼水雷三种交战类型 ──
# (force_id, 态势点下标, 交战类型, 打击方, 武器类型, 命中结果, 毁伤等级, 人员损失, 装备损失, 事件内容)
STRIKE_PLANS = [
    ("DF-R-01", 7, "空舰打击", "蓝方战斗机编队", "空舰导弹", "命中", "中度", 18, 3,
     "蓝方战斗机编队对投送集团1实施空舰打击，空舰导弹命中编队护航舰艇，造成部分人员伤亡和装备损毁，航渡速度下降。"),
    ("DF-R-02", 6, "反舰打击", "蓝方岸舰导弹营", "岸舰导弹", "命中", "重度", 32, 6,
     "蓝方岸舰导弹营对投送集团2实施反舰导弹突击，命中指挥登陆舰艇，编队受损严重，投送行动一度受阻。"),
    ("DF-R-02", 14, "鱼水雷", "蓝方潜艇", "重型鱼雷", "命中", "中度", 20, 4,
     "蓝方潜艇在投送集团2航渡海域实施鱼雷攻击，命中一艘运输舰艇，造成人员与随行装备损失。"),
    ("DF-R-03", 5, "空舰打击", "蓝方战斗机编队", "空舰导弹", "命中", "中度", 16, 3,
     "蓝方战斗机编队对投送集团3实施空舰打击，空舰导弹命中编队外围舰艇，部分装备受损。"),
    ("DF-R-03", 11, "鱼水雷", "蓝方布雷兵力", "触发水雷", "命中", "重度", 28, 5,
     "投送集团3航经蓝方预设水雷区触发水雷，船体受损并出现人员伤亡，编队被迫减速规避。"),
    ("DF-R-04", 8, "反舰打击", "蓝方导弹艇编队", "反舰导弹", "未命中", "无", 0, 0,
     "蓝方导弹艇编队对投送集团4发射反舰导弹，遭编队防空火力和电子干扰，导弹偏离目标未造成损失。"),
    ("DF-R-04", 12, "空舰打击", "蓝方战斗机编队", "空舰导弹", "命中", "轻度", 8, 1,
     "蓝方战斗机编队对投送集团4实施空舰打击，导弹命中甲板区域，造成少量人员和装备损失。"),
    ("DF-R-01", 16, "鱼水雷", "蓝方潜艇", "声导鱼雷", "命中", "轻度", 10, 2,
     "蓝方潜艇对投送集团1实施鱼雷伏击，鱼雷命中编队尾部舰艇，造成轻度损伤和部分装备损失。"),
    ("DF-R-05", 9, "反舰打击", "蓝方岸舰导弹营", "岸舰导弹", "命中", "中度", 14, 3,
     "蓝方岸舰导弹营对投送集团5实施反舰打击，导弹命中编队舰艇，造成人员伤亡和装备损毁。"),
    ("DF-R-06", 10, "空舰打击", "蓝方战斗机编队", "空舰导弹", "命中", "轻度", 12, 2,
     "蓝方战斗机编队对投送集团6实施空舰打击，空舰导弹命中登陆舰艇，造成人员伤亡和装备损失，投送进度短暂放缓。"),
]
DAMAGE_STRENGTH = {"轻度": 8, "中度": 15, "重度": 25}


def q(value):
    """SQL 字符串转义并加引号；None 转 NULL。"""
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def r6(value):
    """坐标保留 6 位小数。"""
    return round(float(value), 6)


def build_situation(plan):
    """生成单个投送集团的 24 个态势点及按时间累计的成功投送数量。"""
    force_id = plan["force_id"]
    hits = [item for item in STRIKE_PLANS if item[0] == force_id and item[5] == "命中"]
    hit_indices = [item[1] for item in hits]
    first_hit = min(hit_indices) if hit_indices else None
    # 生成位置：经度单调递增（整体向东），纬度小幅摆动
    positions = []
    for i in range(POINT_COUNT):
        t = i / (POINT_COUNT - 1)
        phase = (FORCE_PLANS.index(plan) + 1) * 0.7
        lng = plan["start_lng"] + (plan["end_lng"] - plan["start_lng"]) * t + 0.006 * math.sin(i * 0.8 + phase)
        lat = plan["start_lat"] + (plan["end_lat"] - plan["start_lat"]) * t + 0.012 * math.sin(i * 0.6 + phase)
        positions.append((r6(lng), r6(lat)))
    # 投送成功数量曲线：投送开始后逐步递增，受击后放缓，末点等于目标值
    weights = []
    for i in range(POINT_COUNT):
        if i <= plan["deliver_start"]:
            weights.append(0.0)
        else:
            weight = 1.0
            for hit_idx in hit_indices:
                if hit_idx < i <= hit_idx + 2:
                    weight = 0.25
            weights.append(weight)
    total_weight = sum(weights) or 1.0
    ratios = []
    cumulative = 0.0
    for weight in weights:
        cumulative += weight
        ratios.append(cumulative / total_weight)
    success_personnel = []
    success_equipment = []
    for idx, ratio in enumerate(ratios):
        if idx == POINT_COUNT - 1:
            p_val = plan["final_personnel"]
            e_val = plan["final_equipment"]
        else:
            p_val = int(round(plan["final_personnel"] * ratio))
            e_val = int(round(plan["final_equipment"] * ratio))
        if success_personnel:
            p_val = max(p_val, success_personnel[-1])
            e_val = max(e_val, success_equipment[-1])
        success_personnel.append(min(plan["planned_personnel"], p_val))
        success_equipment.append(min(plan["planned_equipment"], e_val))
    success_personnel[-1] = plan["final_personnel"]
    success_equipment[-1] = plan["final_equipment"]

    records = []
    for i in range(POINT_COUNT):
        lng, lat = positions[i]
        if i == 0:
            heading = 90
        else:
            prev_lng, prev_lat = positions[i - 1]
            dx = (lng - prev_lng) * math.cos(math.radians(lat))
            dy = lat - prev_lat
            heading = int(round((math.degrees(math.atan2(dx, dy)) + 360) % 360))
        # 战力强度：按已发生的命中交战累计扣减
        strength = 100
        for item in hits:
            if item[1] <= i:
                strength -= DAMAGE_STRENGTH.get(item[6], 0)
        strength = max(30, strength)
        # 态势状态
        if plan["final_status"] == "已上岸" and i >= 20:
            status = "已上岸"
        elif plan["final_status"] == "受袭受阻" and first_hit is not None and i >= first_hit:
            status = "受袭受阻"
        elif any(idx < i <= idx + 2 for idx in hit_indices):
            status = "受袭受阻"
        elif i < plan["deliver_start"] - 1:
            status = "航渡中"
        else:
            status = "投送中"
        # 航速：受阻与上岸时明显降低
        if status == "已上岸":
            speed = 0.0
        elif status == "受袭受阻":
            speed = round(plan["base_speed"] * 0.4 + 0.6 * math.sin(i * 1.3), 1)
        else:
            speed = round(plan["base_speed"] + 0.8 * math.sin(i * 1.1), 1)
        # 威胁等级：越向东越高，近期受击时升为 4 级
        threat = 1 if i < 6 else (2 if i < 12 else 3)
        if any(idx <= i <= idx + 2 for idx in hit_indices):
            threat = 4
        if strength <= 65:
            threat = max(threat, 3)
        threat = max(1, min(4, threat))
        records.append({
            "id": f"{force_id}@{i:02d}",
            "force_id": force_id,
            "force_name": plan["force_name"],
            "faction": "红方",
            "record_time": (T_START + timedelta(minutes=STEP_MINUTES * i)).strftime("%Y-%m-%d %H:%M:%S"),
            "lng": lng,
            "lat": lat,
            "speed_kn": max(0.0, speed),
            "heading_deg": heading,
            "status": status,
            "strength": strength,
            "threat_level": threat,
            "success_personnel": success_personnel[i],
            "success_equipment": success_equipment[i],
        })
    return records


def build_all_rows():
    """组装三张表的全部待写入数据。"""
    situation_rows = []
    force_rows = []
    for plan in FORCE_PLANS:
        records = build_situation(plan)
        situation_rows.extend(records)
        last = records[-1]
        progress = round(last["success_personnel"] / plan["planned_personnel"] * 100, 2)
        remark_cycle = {
            "投送中": "正在组织后续人员装备换乘上岸，投送行动持续进行",
            "受袭受阻": "遭蓝方连续打击后编队受损，投送行动受阻",
            "已上岸": "主力人员装备已完成上岸，残余装备待转运",
        }
        force_rows.append({
            "force_id": plan["force_id"],
            "force_name": plan["force_name"],
            "faction": "红方",
            "unit_type": plan["unit_type"],
            "ship_ids": plan["ship_ids"],
            "ship_names": plan["ship_names"],
            "planned_personnel": plan["planned_personnel"],
            "planned_equipment": plan["planned_equipment"],
            "success_personnel": last["success_personnel"],
            "success_equipment": last["success_equipment"],
            "delivery_progress": progress,
            "status": last["status"],
            "current_lng": last["lng"],
            "current_lat": last["lat"],
            "update_time": last["record_time"],
            "remark": remark_cycle.get(last["status"], ""),
        })
    # 交战事件：时间与坐标取对应投送集团同一时刻的态势点，保证数据自洽
    situation_index = {(row["force_id"], row["id"].split("@")[1]): row for row in situation_rows}
    strike_rows = []
    for idx, item in enumerate(STRIKE_PLANS, start=1):
        force_id, point_idx, engagement_type, attacker, weapon_type, hit_result, damage_level, p_loss, e_loss, content = item
        point = situation_index[(force_id, f"{point_idx:02d}")]
        strike_rows.append({
            "event_id": f"DFS-2026-{idx:03d}",
            "force_id": force_id,
            "force_name": point["force_name"],
            "faction": "红方",
            "engagement_type": engagement_type,
            "event_time": point["record_time"],
            "lng": point["lng"],
            "lat": point["lat"],
            "attacker": attacker,
            "weapon_type": weapon_type,
            "hit_result": hit_result,
            "damage_level": damage_level,
            "personnel_loss": p_loss,
            "equipment_loss": e_loss,
            "event_content": content,
        })
    return force_rows, situation_rows, strike_rows


DDL_STATEMENTS = [
    """
    CREATE TABLE `mock_delivery_force` (
      `force_id` varchar(32) NOT NULL COMMENT '投送部队编号',
      `force_name` varchar(64) DEFAULT NULL COMMENT '投送部队名称（投送集团1、投送集团2等）',
      `faction` varchar(16) DEFAULT NULL COMMENT '所属阵营',
      `unit_type` varchar(32) DEFAULT NULL COMMENT '部队类型',
      `ship_ids` varchar(128) DEFAULT NULL COMMENT '承载舰船编号',
      `ship_names` varchar(256) DEFAULT NULL COMMENT '承载舰船名称',
      `planned_personnel` int DEFAULT NULL COMMENT '计划投送人数',
      `planned_equipment` int DEFAULT NULL COMMENT '计划投送装备数',
      `success_personnel` int DEFAULT NULL COMMENT '当前投送成功人数',
      `success_equipment` int DEFAULT NULL COMMENT '当前投送成功装备数',
      `delivery_progress` decimal(5,2) DEFAULT NULL COMMENT '投送完成率（%，按人员计算）',
      `status` varchar(16) DEFAULT NULL COMMENT '当前投送状态',
      `current_lng` decimal(10,6) DEFAULT NULL COMMENT '当前经度',
      `current_lat` decimal(10,6) DEFAULT NULL COMMENT '当前纬度',
      `update_time` datetime DEFAULT NULL COMMENT '统计更新时间',
      `remark` varchar(255) DEFAULT NULL COMMENT '备注',
      PRIMARY KEY (`force_id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='投送集团态势与投送统计'
    """,
    """
    CREATE TABLE `mock_delivery_force_situation` (
      `id` varchar(48) NOT NULL COMMENT '态势记录唯一编号',
      `force_id` varchar(32) DEFAULT NULL COMMENT '投送部队编号',
      `force_name` varchar(64) DEFAULT NULL COMMENT '投送部队名称',
      `faction` varchar(16) DEFAULT NULL COMMENT '所属阵营',
      `record_time` datetime DEFAULT NULL COMMENT '记录时间',
      `lng` decimal(10,6) DEFAULT NULL COMMENT '经度',
      `lat` decimal(10,6) DEFAULT NULL COMMENT '纬度',
      `speed_kn` decimal(6,1) DEFAULT NULL COMMENT '航速（节）',
      `heading_deg` int DEFAULT NULL COMMENT '航向角（度）',
      `status` varchar(16) DEFAULT NULL COMMENT '投送状态',
      `strength` int DEFAULT NULL COMMENT '战力强度',
      `threat_level` int DEFAULT NULL COMMENT '威胁等级',
      `success_personnel` int DEFAULT NULL COMMENT '截至该时刻累计投送成功人数',
      `success_equipment` int DEFAULT NULL COMMENT '截至该时刻累计投送成功装备数',
      PRIMARY KEY (`id`),
      KEY `idx_df_situation_force` (`force_id`),
      KEY `idx_df_situation_time` (`record_time`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='投送集团态势轨迹'
    """,
    """
    CREATE TABLE `mock_delivery_force_strike` (
      `event_id` varchar(32) NOT NULL COMMENT '交战事件编号',
      `force_id` varchar(32) DEFAULT NULL COMMENT '被打击投送部队编号',
      `force_name` varchar(64) DEFAULT NULL COMMENT '被打击投送部队名称',
      `faction` varchar(16) DEFAULT NULL COMMENT '被打击投送部队所属阵营',
      `engagement_type` varchar(32) DEFAULT NULL COMMENT '交战类型（空舰打击/反舰打击/鱼水雷）',
      `event_time` datetime DEFAULT NULL COMMENT '交战事件时间',
      `lng` decimal(10,6) DEFAULT NULL COMMENT '交战地点经度',
      `lat` decimal(10,6) DEFAULT NULL COMMENT '交战地点纬度',
      `attacker` varchar(64) DEFAULT NULL COMMENT '打击方兵力/平台',
      `weapon_type` varchar(64) DEFAULT NULL COMMENT '使用武器类型',
      `hit_result` varchar(16) DEFAULT NULL COMMENT '命中结果',
      `damage_level` varchar(16) DEFAULT NULL COMMENT '毁伤等级',
      `personnel_loss` int DEFAULT NULL COMMENT '造成人员损失数量',
      `equipment_loss` int DEFAULT NULL COMMENT '造成装备损失数量',
      `event_content` varchar(500) DEFAULT NULL COMMENT '打击事件内容',
      PRIMARY KEY (`event_id`),
      KEY `idx_df_strike_force` (`force_id`),
      KEY `idx_df_strike_time` (`event_time`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='投送部队交战事件'
    """,
]


def main():
    """清理并重建三张投送部队表，写入确定性演示数据。"""
    force_rows, situation_rows, strike_rows = build_all_rows()
    conn = pymysql.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cur:
            for table in ("mock_delivery_force", "mock_delivery_force_situation", "mock_delivery_force_strike"):
                cur.execute(f"DROP TABLE IF EXISTS `{table}`")
            for ddl in DDL_STATEMENTS:
                cur.execute(ddl)
            cur.executemany(
                "INSERT INTO mock_delivery_force (force_id, force_name, faction, unit_type, ship_ids, ship_names, "
                "planned_personnel, planned_equipment, success_personnel, success_equipment, delivery_progress, "
                "status, current_lng, current_lat, update_time, remark) "
                "VALUES (%(force_id)s, %(force_name)s, %(faction)s, %(unit_type)s, %(ship_ids)s, %(ship_names)s, "
                "%(planned_personnel)s, %(planned_equipment)s, %(success_personnel)s, %(success_equipment)s, "
                "%(delivery_progress)s, %(status)s, %(current_lng)s, %(current_lat)s, %(update_time)s, %(remark)s)",
                force_rows,
            )
            cur.executemany(
                "INSERT INTO mock_delivery_force_situation (id, force_id, force_name, faction, record_time, lng, lat, "
                "speed_kn, heading_deg, status, strength, threat_level, success_personnel, success_equipment) "
                "VALUES (%(id)s, %(force_id)s, %(force_name)s, %(faction)s, %(record_time)s, %(lng)s, %(lat)s, "
                "%(speed_kn)s, %(heading_deg)s, %(status)s, %(strength)s, %(threat_level)s, "
                "%(success_personnel)s, %(success_equipment)s)",
                situation_rows,
            )
            cur.executemany(
                "INSERT INTO mock_delivery_force_strike (event_id, force_id, force_name, faction, engagement_type, "
                "event_time, lng, lat, attacker, weapon_type, hit_result, damage_level, personnel_loss, equipment_loss, event_content) "
                "VALUES (%(event_id)s, %(force_id)s, %(force_name)s, %(faction)s, %(engagement_type)s, "
                "%(event_time)s, %(lng)s, %(lat)s, %(attacker)s, %(weapon_type)s, %(hit_result)s, "
                "%(damage_level)s, %(personnel_loss)s, %(equipment_loss)s, %(event_content)s)",
                strike_rows,
            )
        conn.commit()
    finally:
        conn.close()
    print(f"投送部队数据写入完成：投送集团 {len(force_rows)} 行，态势 {len(situation_rows)} 行，交战事件 {len(strike_rows)} 行")


if __name__ == "__main__":
    main()
