# -*- coding: utf-8 -*-
# 定位：红蓝对抗案例库「毁伤任务完成度」演示数据的可重复生成脚本（与 sql/mock-situation/generate_mock_data.py 同类工具）。
# 作用：生成 airpower_system_dim / airpower_region_dim / airpower_unit_dim / airpower_damage_task / airpower_damage_record
#       五张表的维度与演示数据 SQL（输出到临时文件，用 mysql 客户端导入）；脚本可重复执行，导入前先清理旧演示数据。
# 用法：D:/app/python.exe sql/red-blue-case/generate_damage_data.py
#       然后按输出提示执行：
#       "C:/Program Files/MySQL/MySQL Server 8.0/bin/mysql.exe" -uroot -proot --default-character-set=utf8mb4 < "%TEMP%\damage_demo_data.sql"
# 设计约束（已确认）：完成度按毁伤数量口径；一任务一体系一区域一部队；仅红方任务；趋势按小时聚合。
import random
from datetime import datetime, timedelta
from pathlib import Path

random.seed(20261218)  # 固定随机种子，保证每次生成的数据一致，便于演示复现

OUT = Path.home() / "AppData" / "Local" / "Temp" / "damage_demo_data.sql"

# ── 演示时间范围：对齐现有态势数据 2026-06-17 ~ 2026-07-16 ──
T_START = datetime(2026, 6, 17, 0, 0, 0)
T_END = datetime(2026, 7, 16, 23, 0, 0)  # 小时粒度上界

# ── 体系维度：军事体 5 子类（已脱敏，统一命名为军事类型1~5）+ 社会类型1（社会体大类不分子类）──
SYSTEMS = [
    ("SYS_MIL",          "军事体",       "军事体", None,       "SYS_MIL", 1, 1, "军事体系大类"),
    ("SYS_MIL_C2",       "军事类型1",    "军事体", "SYS_MIL",  "SYS_MIL", 2, 2, "蓝方体系子类1"),
    ("SYS_MIL_AD",       "军事类型2",    "军事体", "SYS_MIL",  "SYS_MIL", 2, 3, "蓝方体系子类2"),
    ("SYS_MIL_AIRBASE",  "军事类型3",    "军事体", "SYS_MIL",  "SYS_MIL", 2, 4, "蓝方体系子类3"),
    ("SYS_MIL_RADAR",    "军事类型4",    "军事体", "SYS_MIL",  "SYS_MIL", 2, 5, "蓝方体系子类4"),
    ("SYS_MIL_MISSILE",  "军事类型5",    "军事体", "SYS_MIL",  "SYS_MIL", 2, 6, "蓝方体系子类5"),
    ("SYS_SOC",          "社会类型1",    "社会体", None,       "SYS_SOC", 1, 7, "电力、交通、通信等社会基础设施"),
]

# ── 作战区维度：第一至第五作战区（坐标落在现有演示区域 120.2~121.6E, 23.3~25.15N）──
REGIONS = [
    ("REG_01", "第一作战区", "AOR-1", 120.450000, 24.950000, 1, "北部作战区域"),
    ("REG_02", "第二作战区", "AOR-2", 120.800000, 24.700000, 2, "中北作战区域"),
    ("REG_03", "第三作战区", "AOR-3", 121.100000, 24.450000, 3, "中部作战区域"),
    ("REG_04", "第四作战区", "AOR-4", 121.350000, 24.000000, 4, "中南作战区域"),
    ("REG_05", "第五作战区", "AOR-5", 120.950000, 23.550000, 5, "南部作战区域"),
]

# ── 部队维度：陆军/空军/火箭军各 3 支，分配到 5 个作战区 ──
UNITS = [
    ("UNIT_AR_01", "陆军第一合成旅",     "陆军",   "旅",     "REG_01", 120.410000, 24.980000, "北部方向地面突击力量"),
    ("UNIT_AR_02", "陆军第二合成旅",     "陆军",   "旅",     "REG_03", 121.060000, 24.420000, "中部方向地面突击力量"),
    ("UNIT_AR_03", "陆军第三合成旅",     "陆军",   "旅",     "REG_05", 120.920000, 23.580000, "南部方向地面突击力量"),
    ("UNIT_AF_01", "空军第一飞行师",     "空军",   "师",     "REG_02", 120.760000, 24.730000, "中北方向空中打击力量"),
    ("UNIT_AF_02", "空军第二飞行师",     "空军",   "师",     "REG_04", 121.320000, 24.050000, "中南方向空中打击力量"),
    ("UNIT_AF_03", "空军第三飞行师",     "空军",   "师",     "REG_01", 120.500000, 24.900000, "北部方向空中打击力量"),
    ("UNIT_RF_01", "火箭军第一导弹旅",   "火箭军", "旅",     "REG_01", 120.380000, 24.880000, "北部方向导弹突击力量"),
    ("UNIT_RF_02", "火箭军第二导弹旅",   "火箭军", "旅",     "REG_03", 121.150000, 24.500000, "中部方向导弹突击力量"),
    ("UNIT_RF_03", "火箭军第三导弹旅",   "火箭军", "旅",     "REG_04", 121.400000, 23.950000, "中南方向导弹突击力量"),
]

# ── 体系与目标类型的对应关系（决定任务名称、目标类型与武器偏好）──
SYSTEM_TARGETS = {
    "SYS_MIL_C2":      (["指挥所", "通信枢纽"],                       ["特种破袭", "火力压制", "空袭"]),
    "SYS_MIL_AD":      (["防空阵地", "反导单元"],                     ["导弹突击", "空袭", "电子压制"]),
    "SYS_MIL_AIRBASE": (["机场", "跑道", "机堡"],                     ["空袭", "导弹突击"]),
    "SYS_MIL_RADAR":   (["预警雷达站", "电子侦察站"],                 ["导弹突击", "空袭", "电子压制"]),
    "SYS_MIL_MISSILE": (["导弹阵地", "发射井"],                       ["空袭", "特种破袭", "火力压制"]),
    "SYS_SOC":         (["电力设施", "交通枢纽", "通信设施"],         ["导弹突击", "空袭"]),
}
WEAPONS = ["巡航导弹", "精确制导炸弹", "弹道导弹", "远程火箭弹", "防区外打击弹药", "电子压制系统"]
DAMAGE_LEVELS = ["轻度", "中度", "重度", "摧毁"]

# ── 任务生成计划：每个体系子类/社会体 × 若干任务，覆盖 5 个作战区与 3 个军种 ──
# 总量 72 条：军事体子类各 12 条，社会体 12 条
TASK_PLAN = [("SYS_MIL_C2", 12), ("SYS_MIL_AD", 12), ("SYS_MIL_AIRBASE", 12),
             ("SYS_MIL_RADAR", 12), ("SYS_MIL_MISSILE", 12), ("SYS_SOC", 12)]

TASK_NAMES = {
    "SYS_MIL_C2":      ["指挥节点压制", "通信链路瘫痪", "指挥所精确打击"],
    "SYS_MIL_AD":      ["防空阵地压制", "反导单元毁伤", "防空体系破袭"],
    "SYS_MIL_AIRBASE": ["机场跑道封锁", "机堡集群打击", "机场保障设施毁伤"],
    "SYS_MIL_RADAR":   ["雷达站致盲打击", "预警网节点毁伤", "侦察站压制"],
    "SYS_MIL_MISSILE": ["导弹阵地摧毁", "发射井破坏", "导弹保障设施打击"],
    "SYS_SOC":         ["电力系统瘫痪", "交通枢纽阻断", "通信设施毁伤"],
}

REGION_NAMES = {r[0]: r[1] for r in REGIONS}
UNIT_NAMES = {u[0]: u[1] for u in UNITS}
SERVICE_OF_UNIT = {u[0]: u[2] for u in UNITS}

# ── 军种任务占比：陆军 50%、空军 30%、火箭军 20%（72 条任务按最大余数法配额为 36/22/14）──
SERVICE_WEIGHTS = {"陆军": 0.50, "空军": 0.30, "火箭军": 0.20}
SERVICE_SCHEDULE_SEED = 20261222

# 体系偏好的军种：导弹类偏火箭军，机场/雷达偏空军，其余均衡；用于让数据更符合直觉
SYSTEM_SERVICE_PREF = {
    "SYS_MIL_C2":      ["陆军", "空军", "火箭军"],
    "SYS_MIL_AD":      ["火箭军", "空军", "陆军"],
    "SYS_MIL_AIRBASE": ["空军", "空军", "火箭军"],
    "SYS_MIL_RADAR":   ["空军", "火箭军", "陆军"],
    "SYS_MIL_MISSILE": ["火箭军", "空军", "火箭军"],
    "SYS_SOC":         ["火箭军", "空军", "陆军"],
}


def q(value):
    """SQL 字符串转义并加引号；None 转 NULL。"""
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def rand_hours_between(start, end):
    """返回 [start, end] 之间随机的小时整点时间。"""
    span = int((end - start).total_seconds() // 3600)
    if span <= 0:
        return start
    return start + timedelta(hours=random.randint(0, span))


def build_service_schedule(total, seed):
    """按军种权重生成任务归属序列：最大余数法配额后固定种子打散，保证占比稳定且可复现。

    Args:
        total: 任务总数。
        seed: 打散顺序使用的固定随机种子。

    Returns:
        长度为 total 的军种名称列表，按顺序对应每个任务的执行军种。
    """
    counts = {}
    remainders = []
    for service, weight in SERVICE_WEIGHTS.items():
        exact = total * weight
        base = int(exact)
        counts[service] = base
        remainders.append((exact - base, service))
    remaining = total - sum(counts.values())
    remainders.sort(key=lambda item: (-item[0], item[1]))
    for _, service in remainders[:remaining]:
        counts[service] += 1
    schedule = []
    for service, count in counts.items():
        schedule.extend([service] * count)
    random.Random(seed).shuffle(schedule)
    return schedule


# ── 生成维度数据 ──
lines = ["-- 毁伤任务完成度演示数据（由 generate_damage_data.py 生成）", "USE `airpower_assessment`;", "",
         "-- 清理旧演示数据，保证脚本可重复执行", "SET FOREIGN_KEY_CHECKS=0;",
         "TRUNCATE TABLE airpower_system_dim;",
         "TRUNCATE TABLE airpower_region_dim;",
         "TRUNCATE TABLE airpower_unit_dim;",
         "DELETE FROM airpower_damage_task WHERE task_id LIKE 'DT-2026%';",
         "DELETE FROM airpower_damage_record WHERE record_id LIKE 'DR-2026%';",
         "SET FOREIGN_KEY_CHECKS=1;", ""]

for s in SYSTEMS:
    lines.append(
        "INSERT INTO airpower_system_dim (system_id, system_name, system_category, parent_id, root_id, system_level, sort_no, description) "
        f"VALUES ({q(s[0])}, {q(s[1])}, {q(s[2])}, {q(s[3])}, {q(s[4])}, {s[5]}, {s[6]}, {q(s[7])});"
    )

for r in REGIONS:
    lines.append(
        "INSERT INTO airpower_region_dim (region_id, region_name, region_code, center_lng, center_lat, sort_no, description) "
        f"VALUES ({q(r[0])}, {q(r[1])}, {q(r[2])}, {q(r[3])}, {q(r[4])}, {r[5]}, {q(r[6])});"
    )

for u in UNITS:
    lines.append(
        "INSERT INTO airpower_unit_dim (unit_id, unit_name, service, unit_level, region_id, station_lng, station_lat, description) "
        f"VALUES ({q(u[0])}, {q(u[1])}, {q(u[2])}, {q(u[3])}, {q(u[4])}, {q(u[5])}, {q(u[6])}, {q(u[7])});"
    )

# ── 生成任务与毁伤记录 ──
# 完成度分布：20% >=100%（已完成），40% 60~90%，30% 30~60%，10% <30%
def pick_completion_rate(idx):
    bucket = idx % 10
    if bucket < 2:      # 20% 已完成
        return random.uniform(1.0, 1.15)
    if bucket < 6:      # 40% 60~90%
        return random.uniform(0.6, 0.9)
    if bucket < 9:      # 30% 30~60%
        return random.uniform(0.3, 0.6)
    return random.uniform(0.1, 0.3)  # 10% <30%


task_rows = []
record_rows = []
task_idx = 0
seq = 0
service_schedule = build_service_schedule(sum(count for _, count in TASK_PLAN), SERVICE_SCHEDULE_SEED)
for system_id, task_count in TASK_PLAN:
    target_types, task_types = SYSTEM_TARGETS[system_id]
    for i in range(task_count):
        task_idx += 1
        task_id = f"DT-2026-{task_idx:04d}"
        region = random.choice(REGIONS)[0]
        # 保留一次体系军种偏好抽取，维持既有随机序列不变，避免除部队归属外的演示数据漂移
        random.choice(SYSTEM_SERVICE_PREF[system_id])
        # 军种按权重配额序列确定，再在该军种的 3 支部队里随机选一支
        service = service_schedule[task_idx - 1]
        unit = random.choice([u for u in UNITS if SERVICE_OF_UNIT[u[0]] == service])[0]
        plan_count = random.randint(4, 15)
        start = rand_hours_between(T_START, T_END - timedelta(days=3))
        # 计划周期 3~10 天，小时整点对齐
        end = min(start + timedelta(hours=random.choice([72, 120, 168, 240])), T_END)
        rate = pick_completion_rate(task_idx)
        status = "已完成" if rate >= 1.0 else "进行中"
        name = f"{REGION_NAMES[region]}{random.choice(TASK_NAMES[system_id])}任务{i + 1:02d}"
        task_rows.append(
            "INSERT INTO airpower_damage_task (task_id, task_name, case_id, system_id, region_id, unit_id, side, task_type, priority, "
            f"plan_target_count, plan_start_time, plan_end_time, status, description, created_at) VALUES ("
            f"{q(task_id)}, {q(name)}, NULL, {q(system_id)}, {q(region)}, {q(unit)}, '红方', "
            f"{q(random.choice(task_types))}, {q(random.choice(['高', '中', '低']))}, {plan_count}, "
            f"{q(start.strftime('%Y-%m-%d %H:00:00'))}, {q(end.strftime('%Y-%m-%d %H:00:00'))}, {q(status)}, "
            f"{q(f'{UNIT_NAMES[unit]}在{REGION_NAMES[region]}对{SYSTEMS[[x[0] for x in SYSTEMS].index(system_id)][1]}的毁伤任务')}, "
            f"{q(T_START.strftime('%Y-%m-%d %H:00:00'))});"
        )

        # 生成毁伤记录：目标完成度 rate × plan_count，向上取整
        goal = max(1, round(plan_count * rate))
        done = 0
        rec_no = 0
        while done < goal and rec_no < 12:  # 单任务最多 12 条记录，防止极端循环
            rec_no += 1
            seq += 1
            record_id = f"DR-2026-{seq:06d}"
            qty = min(random.choice([1, 1, 1, 2]), goal - done)
            done += qty
            d_time = rand_hours_between(start, end)
            # 时间越晚毁伤越多的轻微趋势：把 20% 记录推到窗口后半段
            if random.random() < 0.2:
                mid = start + (end - start) / 2
                d_time = rand_hours_between(mid, end)
            effective = 1 if random.random() > 0.08 else 0  # 约 8% 无效毁伤
            level = random.choices(DAMAGE_LEVELS, weights=[3, 3, 2, 2])[0]
            target_type = random.choice(target_types)
            lng = random.uniform(120.20, 121.62)
            lat = random.uniform(23.30, 25.15)
            record_rows.append(
                "INSERT INTO airpower_damage_record (record_id, task_id, system_id, region_id, unit_id, target_id, target_name, "
                "target_type, damage_time, damage_level, damage_quantity, is_effective, weapon_type, event_lng, event_lat, confirmed, remark) VALUES ("
                f"{q(record_id)}, {q(task_id)}, {q(system_id)}, {q(region)}, {q(unit)}, NULL, "
                f"{q(f'蓝方{target_type}-{random.randint(1, 99):02d}')}, {q(target_type)}, "
                f"{q(d_time.strftime('%Y-%m-%d %H:00:00'))}, {q(level)}, {qty}, {effective}, "
                f"{q(random.choice(WEAPONS))}, {round(lng, 6)}, {round(lat, 6)}, "
                f"{1 if random.random() > 0.1 else 0}, NULL);"
            )

lines += [""] + task_rows + [""] + record_rows
OUT.write_text("\n".join(lines), encoding="utf-8")
print(f"已生成 {len(task_rows)} 条任务、{len(record_rows)} 条毁伤记录")
print(f"SQL 文件：{OUT}")
