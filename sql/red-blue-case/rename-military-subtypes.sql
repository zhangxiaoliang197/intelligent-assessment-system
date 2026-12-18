-- =====================================================================
-- 文件定位：军事体子类脱敏更名脚本（人工手动执行，涉及两个库）
-- 作用：将 airpower_assessment.airpower_system_dim 中军事体下的 5 个子类
--       更名为中性的“军事类型1~5”，并把含敏感词的子类描述改为中性描述；
--       同时替换系统元数据库 assessment.ass_dataset 中注册描述里的旧子类名。
-- 说明：1) 运行时代码均按 system_id 关联，改名不影响取数；
--       2) 社会体（SYS_SOC）保持不变；
--       3) 注意 ass_dataset 在 assessment 库（系统元数据库），不在业务库。
-- 执行后请运行 export-sql.ps1 重新导出脚本，保证库与脚本一致。
-- =====================================================================

-- ── 1. 更名军事体 5 个子类（按 sort_no 顺序对应军事类型1~5）──
-- 原名对照：指挥控制系统→军事类型1，防空反导系统→军事类型2，机场跑道系统→军事类型3，
--           雷达预警系统→军事类型4，导弹阵地系统→军事类型5
UPDATE airpower_assessment.airpower_system_dim
SET system_name = '军事类型1',
    description = '蓝方体系子类1'
WHERE system_id = 'SYS_MIL_C2' AND system_name = '指挥控制系统';

UPDATE airpower_assessment.airpower_system_dim
SET system_name = '军事类型2',
    description = '蓝方体系子类2'
WHERE system_id = 'SYS_MIL_AD' AND system_name = '防空反导系统';

UPDATE airpower_assessment.airpower_system_dim
SET system_name = '军事类型3',
    description = '蓝方体系子类3'
WHERE system_id = 'SYS_MIL_AIRBASE' AND system_name = '机场跑道系统';

UPDATE airpower_assessment.airpower_system_dim
SET system_name = '军事类型4',
    description = '蓝方体系子类4'
WHERE system_id = 'SYS_MIL_RADAR' AND system_name = '雷达预警系统';

UPDATE airpower_assessment.airpower_system_dim
SET system_name = '军事类型5',
    description = '蓝方体系子类5'
WHERE system_id = 'SYS_MIL_MISSILE' AND system_name = '导弹阵地系统';

-- ── 2. 同步替换系统元数据库中数据集注册描述里的旧子类名（避免界面回显旧名称）──
-- 注意：主键列是 id（不是 dataset_id）；描述为通用文案时本条不会命中，属正常。
UPDATE assessment.ass_dataset
SET description = REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(
        description,
        '指挥控制', '军事类型1'),
        '防空反导', '军事类型2'),
        '机场跑道', '军事类型3'),
        '雷达预警', '军事类型4'),
        '导弹阵地', '军事类型5')
WHERE description LIKE '%军事体%';

-- ── 3. 核验：执行后查看更名结果 ──
SELECT system_id, system_name, system_category, parent_id, sort_no, description
FROM airpower_assessment.airpower_system_dim
WHERE system_category = '军事体'
ORDER BY sort_no;
