// 定位：注解管理界面（AdminSystem / DatasetAnnotationWorkflow）的符号与实体大类选项唯一来源。
// 作用：与 semantic-schema.json 的 symbol.enum / entityKind.enum 保持同序同名，按军种分组展示；
//       避免两个页面各写一份下拉选项，新增符号时漏改其中一处。

export interface SymbolOption {
  value: string
  label: string
}

export interface SymbolGroup {
  key: string
  label: string
  options: SymbolOption[]
}

/** 符号分组（顺序与 schema 的 symbolMeta.groups 一致） */
export const SYMBOL_GROUPS: SymbolGroup[] = [
  {
    key: 'air',
    label: '空中',
    options: [
      { value: 'fighter', label: '战斗机' },
      { value: 'awacs', label: '预警机' },
      { value: 'recon', label: '侦察机' },
      { value: 'bomber', label: '轰炸机' },
      { value: 'transport', label: '运输机' },
      { value: 'tanker', label: '加油机' },
      { value: 'helicopter', label: '直升机' },
      { value: 'uav', label: '无人机' },
    ],
  },
  {
    key: 'sea_surface',
    label: '水面',
    options: [
      { value: 'carrier', label: '航空母舰' },
      { value: 'destroyer', label: '驱逐舰' },
      { value: 'frigate', label: '护卫舰' },
      { value: 'amphibious', label: '两栖舰' },
      { value: 'supply_ship', label: '补给舰' },
      { value: 'patrol_boat', label: '巡逻艇' },
    ],
  },
  {
    key: 'sea_subsurface',
    label: '水下',
    options: [
      { value: 'submarine', label: '潜艇' },
      { value: 'uuv', label: '无人潜航器' },
    ],
  },
  {
    key: 'land',
    label: '陆上',
    options: [
      { value: 'infantry', label: '步兵' },
      { value: 'armor', label: '装甲兵' },
      { value: 'artillery', label: '炮兵' },
      { value: 'air_defense', label: '防空兵' },
      { value: 'engineer', label: '工兵' },
      { value: 'signal', label: '通信兵' },
      { value: 'logistics', label: '后勤' },
      { value: 'medical', label: '医疗' },
      { value: 'hq', label: '指挥机构' },
    ],
  },
  {
    key: 'installation',
    label: '设施',
    options: [
      { value: 'base', label: '基地' },
      { value: 'airbase', label: '机场' },
      { value: 'naval_base', label: '海军基地' },
      { value: 'anchor', label: '港口' },
      { value: 'runway', label: '机场跑道' },
      { value: 'sam', label: '防空导弹阵地' },
      { value: 'missile_site', label: '导弹阵地' },
      { value: 'coastal', label: '岸舰导弹阵地' },
      { value: 'radar', label: '雷达站' },
      { value: 'tower', label: '通信塔' },
      { value: 'flag', label: '指挥所' },
      { value: 'command_post', label: '指挥所（建筑）' },
      { value: 'depot', label: '仓库' },
      { value: 'fuel', label: '油库' },
      { value: 'hospital', label: '医院' },
    ],
  },
  {
    key: 'space',
    label: '太空',
    options: [{ value: 'satellite', label: '卫星' }],
  },
  {
    key: 'event',
    label: '事件',
    options: [
      { value: 'boom', label: '打击事件' },
      { value: 'cross', label: '摧毁/坠毁' },
      { value: 'magnifier', label: '侦察发现' },
      { value: 'cyber', label: '网络事件' },
      { value: 'jamming', label: '干扰事件' },
      { value: 'warning', label: '告警事件' },
    ],
  },
  {
    key: 'generic',
    label: '通用',
    options: [
      { value: 'ring', label: '范围' },
      { value: 'dot', label: '圆点' },
      { value: 'square', label: '方框' },
      { value: 'diamond', label: '菱形' },
      { value: 'triangle', label: '三角' },
      { value: 'hex', label: '六边形' },
      { value: 'boat', label: '船形' },
      { value: 'source', label: '信号源' },
    ],
  },
]

/** 扁平符号选项（需要按值查找时使用） */
export const SYMBOL_OPTIONS: SymbolOption[] = SYMBOL_GROUPS.flatMap((group) => group.options)

/** 实体大类选项（与 schema 的 entityKind.enum 同序） */
export const ENTITY_KIND_OPTIONS: SymbolOption[] = [
  { value: 'air', label: '飞行器' },
  { value: 'ground_facility', label: '地面设施' },
  { value: 'base', label: '基地' },
  { value: 'unit', label: '部队单位' },
  { value: 'person', label: '人员' },
  { value: 'organization', label: '组织机构' },
  { value: 'task', label: '任务/行动' },
  { value: 'area', label: '区域' },
  { value: 'resource', label: '物资/装备' },
  { value: 'other', label: '其他' },
  { value: 'sea_surface', label: '水面舰艇' },
  { value: 'sea_subsurface', label: '水下目标' },
  { value: 'land_unit', label: '陆上部队' },
  { value: 'land_equipment', label: '陆上装备' },
  { value: 'installation', label: '军事设施' },
  { value: 'space', label: '太空资产' },
  { value: 'sensor', label: '传感器/雷达' },
  { value: 'event', label: '事件/活动' },
]
