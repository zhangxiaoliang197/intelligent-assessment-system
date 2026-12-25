/**
 * 文件定位：专题定制地图的象形符号注册表（沿用态势页面 page-kit.js 的符号设计）。
 * 作用：
 *   1. 收录态势页面 SIT_SHAPES 的 SVG 图形（viewBox 0 0 24 24，白色图形，绘制在彩色圆底上）；
 *   2. 提供通用的「中文关键词 → 符号」确定性匹配（与态势页面 SYMBOL_HINTS 词表同源，不硬编码业务表/字段）；
 *   3. 提供符号 → 中文类别名映射与符号图标 HTML 生成，供 GeoMap 点位渲染与图例聚合复用。
 * 说明：page-kit.js 是态势页面生成链路的 vendor 产物，本模块是其只读镜像；
 *       两边同步修改时需保持符号键一致，避免专题地图与态势页面符号语义漂移。
 */

// SVG 内部图形（viewBox 0 0 24 24，白色绘于彩色圆底上），与 page-kit.js SIT_SHAPES 保持一致
export const SIT_SHAPES: Record<string, string> = {
  fighter: '<path fill="#fff" d="M12 2c.8 3 1.6 7 2 10.5l7 4.3c.3.2 0 .8-.5.7L14 16v3.2l2.6 2c.3.2.1.8-.3.7L12 21l-4.3.9c-.4.1-.6-.5-.3-.7L10 19.2V16l-6.5 1.5c-.5.1-.8-.5-.5-.7l7-4.3C10.4 9 11.2 5 12 2z"/>',
  awacs: '<path fill="#fff" d="M12 2c.8 3 1.6 7 2 10.5l7 4.3c.3.2 0 .8-.5.7L14 16v3.2l2.6 2c.3.2.1.8-.3.7L12 21l-4.3.9c-.4.1-.6-.5-.3-.7L10 19.2V16l-6.5 1.5c-.5.1-.8-.5-.5-.7l7-4.3C10.4 9 11.2 5 12 2z"/><ellipse cx="12" cy="7.6" rx="4.8" ry="1.5" fill="none" stroke="#fff" stroke-width="1.4"/>',
  recon: '<path fill="#fff" d="M12 2c.8 3 1.6 7 2 10.5l7 4.3c.3.2 0 .8-.5.7L14 16v3.2l2.6 2c.3.2.1.8-.3.7L12 21l-4.3.9c-.4.1-.6-.5-.3-.7L10 19.2V16l-6.5 1.5c-.5.1-.8-.5-.5-.7l7-4.3C10.4 9 11.2 5 12 2z"/><ellipse cx="12" cy="15.4" rx="2.5" ry="1.3" fill="none" stroke="#fff" stroke-width="1.4"/>',
  bomber: '<path fill="#fff" d="M12 2c.8 3 1.6 7 2 10.5l7 4.3c.3.2 0 .8-.5.7L14 16v3.2l2.6 2c.3.2.1.8-.3.7L12 21l-4.3.9c-.4.1-.6-.5-.3-.7L10 19.2V16l-6.5 1.5c-.5.1-.8-.5-.5-.7l7-4.3C10.4 9 11.2 5 12 2z"/><circle cx="8.3" cy="13.6" r="1.25" fill="#fff"/><circle cx="15.7" cy="13.6" r="1.25" fill="#fff"/>',
  base: '<g fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 19.5 12 7.5l7.5 12"/><path d="M8 19.5v-4.3h8v4.3"/><path d="M4.5 19.5h15"/></g>',
  sam: '<g fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round"><path stroke-width="1.8" d="M5.5 20h13M12 20V10.6"/><path stroke-width="2.3" d="M11.3 11.4 18.6 4"/><path d="M11.3 11.4l-2.7-.3M11.3 11.4l-.3-2.7"/></g><path fill="#fff" d="M18.6 4 15.4 4.7l2.5 2.5z"/>',
  radar: '<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round"><path d="M6.8 17.2A7 7 0 0 1 17.2 17.2"/><path d="M9.4 17.2a3.4 3.4 0 0 1 5.2 0"/><path d="M12 17.2 16.4 11.4"/></g><circle cx="12" cy="18.6" r="1.3" fill="#fff"/>',
  coastal: '<rect x="3.4" y="14" width="11.6" height="4.6" rx=".9" fill="#fff"/><g fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"><path d="M10 14 17.4 5.8"/></g><path fill="#fff" d="M17.4 5.8 14.4 6.5l2.3 2.3z"/><g fill="#fff"><circle cx="6.8" cy="19.6" r="1.2"/><circle cx="11.8" cy="19.6" r="1.2"/></g>',
  flag: '<path fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" d="M7.5 3.2V20.6"/><path fill="#fff" d="M7.5 4H18l-2.6 3L18 10H7.5z"/>',
  depot: '<g fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.5 19 12 9.5 19.5 19"/><path d="M7 19v-4.5h10V19"/></g><circle cx="12" cy="7.3" r="1.4" fill="#fff"/>',
  fuel: '<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M9.6 4.4h4.8M10.6 4.4v15.2h2.8V4.4M9.4 8.6h5.2M9.4 15.6h5.2"/></g>',
  anchor: '<g fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="4.6" r="1.6"/><path d="M12 6.2V20M8 8.6h8M5.6 12.8a6.4 6.4 0 0 0 12.8 0M10 18l2 2 2-2"/></g>',
  runway: '<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round"><path d="M4 20 20 4M6.2 21.4 22 5.6"/><path stroke-width="2.2" d="M9.2 14.8l1.6-1.6M12 12l1.6-1.6M14.8 9.2l1.6-1.6"/></g>',
  tower: '<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3.6 6.5 20M12 3.6 17.5 20M8.6 13.6h6.8"/><path d="M8.6 6.8A5 5 0 0 0 5.6 10.8M15.4 6.8a5 5 0 0 1 3 4"/></g>',
  boom: '<path fill="#fff" d="m12 2.6 2 6 5.8-3-2.9 6 5.6 2-6 1.1 2.1 5.7-5.6-2.7L10 23l-1.1-6.1-6 2.4 2.3-5.5-4-2.7 5.7-1L6.4 3.6l5.3 3z"/>',
  cross: '<path fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round" d="M6.2 6.2 17.8 17.8M17.8 6.2 6.2 17.8"/>',
  magnifier: '<g fill="none" stroke="#fff" stroke-width="2.1" stroke-linecap="round"><circle cx="10.6" cy="10.6" r="5.4"/><path d="m14.6 14.6 4.4 4.4"/></g>',
  ring: '<g fill="none" stroke="#fff" stroke-width="1.8"><circle cx="12" cy="12" r="6.4"/><circle cx="12" cy="12" r="2.2" fill="#fff" stroke="none"/><path d="M12 2.6v3M12 18.4v3M2.6 12h3M18.4 12h3"/></g>',
  dot: '<circle cx="12" cy="12" r="3.4" fill="#fff"/>',
  square: '<rect x="5.6" y="5.6" width="12.8" height="12.8" rx="1.6" fill="none" stroke="#fff" stroke-width="1.9"/>',
  diamond: '<path fill="none" stroke="#fff" stroke-width="1.9" stroke-linejoin="round" d="M12 3.4 20.6 12 12 20.6 3.4 12z"/>',
  triangle: '<path fill="none" stroke="#fff" stroke-width="1.9" stroke-linejoin="round" d="M12 4.2 21 19.8H3z"/>',
  hex: '<path fill="none" stroke="#fff" stroke-width="1.9" stroke-linejoin="round" d="M12 3.2 19.6 7.6v8.8L12 20.8 4.4 16.4V7.6z"/>',
  boat: '<path fill="none" stroke="#fff" stroke-width="1.9" stroke-linejoin="round" d="M4.4 13.6h15.2l-2 5H6.4zM8 13.6V7h8v6.6"/>',
  source: '<g fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round"><circle cx="12" cy="12" r="2.4"/><path d="M7.8 7.8a6 6 0 0 0 0 8.4M16.2 7.8a6 6 0 0 1 0 8.4"/></g>',
  transport: '<path fill="#fff" d="M4 13.2h16l-1.4 2.2H5.4zM8.2 8.6h7.6v4.2H8.2zM10.6 5.2h2.8v3.4h-2.8zM11.2 16.4h1.6v2h-1.6z"/>',
  tanker: '<path fill="#fff" d="M12 3c.7 2.4 1.3 6.2 1.7 9l6.3 3.3c.3.2 0 .8-.4.7L14 14.8v3l2.2 1.7c.3.2.1.7-.3.6L12 19l-3.9.9c-.4.1-.6-.4-.3-.6L10 17.8v-3l-5.6 1.2c-.4.1-.7-.5-.4-.7L10.3 12c.4-2.8 1-6.6 1.7-9z"/><path d="M17.6 20.2h3.2" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/><circle cx="21.4" cy="20.2" r="1" fill="#fff"/>',
  helicopter: '<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h16M12 6v3"/><path d="M9.4 9c0 3.4 1.2 6.4 3 8.2 1.8-1.8 3-4.8 3-8.2z"/><path d="M14.2 17.2h3.4M7.6 20.4h8.8"/></g>',
  uav: '<path fill="#fff" d="M12 5.6 21 17l-6.4-1.2L12 19.4l-2.6-3.6L3 17z"/>',
  carrier: '<path fill="#fff" d="M3.4 15.4h17.2l-2 4H5.4zM12.6 10.6h2.6v4.4h-2.6zM6.4 12.6h6v1.6h-6z"/>',
  destroyer: '<path fill="#fff" d="M4 15.6h16l-2 3.8H6z"/><path d="M9 15.2V11l3-1.6 2.4 2.2v3.6" fill="none" stroke="#fff" stroke-width="1.6"/><path d="M14.6 9.4 18 6.4" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/>',
  frigate: '<path fill="#fff" d="M4.4 15.8h15.2l-2 3.6H6.4z"/><circle cx="12" cy="12" r="2.6" fill="none" stroke="#fff" stroke-width="1.7"/><path d="M12 9.6V6.6" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/>',
  amphibious: '<path fill="#fff" d="M3.4 15.4h17.2l-2 4H5.4z"/><path d="M9 11.6h7v3.4H9z" fill="none" stroke="#fff" stroke-width="1.6"/><path d="M16 9.4 20.4 11.8" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/>',
  supply_ship: '<path fill="#fff" d="M4 15.6h16l-2 3.8H6z"/><rect x="7.4" y="11" width="3.2" height="3.2" fill="none" stroke="#fff" stroke-width="1.4"/><rect x="11.6" y="11" width="3.2" height="3.2" fill="none" stroke="#fff" stroke-width="1.4"/><rect x="9.5" y="8.2" width="3.2" height="2.4" fill="none" stroke="#fff" stroke-width="1.4"/>',
  patrol_boat: '<path fill="#fff" d="M6 14.6h12l-1.8 3.6H7.8z"/><path d="M9 13V9.6h4l2 3.4" fill="none" stroke="#fff" stroke-width="1.6"/><path d="M6 20.2c1.6.8 3.2.8 4.8 0s3.2-.8 4.8 0" fill="none" stroke="#fff" stroke-width="1.4"/>',
  submarine: '<path fill="#fff" d="M3.4 12.2c0 2 2.2 3.6 5 3.6h7.2c2.6 0 4.8-1.6 4.8-3.6z"/><path d="M9.4 12.2V8.8h3.6v3.4" fill="none" stroke="#fff" stroke-width="1.6"/><path d="M11 6.4v2.4" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>',
  uuv: '<path fill="#fff" d="M5.2 12c1.6-2 3.8-3 6.4-3h5.6l2.6 3-2.6 3h-5.6c-2.6 0-4.8-1-6.4-3z"/><path d="M8 9.4 6 6.8M8 14.6 6 17.2" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>',
  infantry: '<g fill="none" stroke="#fff" stroke-width="1.9" stroke-linecap="round"><path d="M6 20 18 6M6 6 18 20"/><path d="M15.4 6H18v2.6M8.6 18H6v-2.6"/></g>',
  armor: '<path fill="#fff" d="M4 15.4h16l-1.4 3.2H5.4z"/><rect x="9" y="11" width="6" height="3.6" rx="1" fill="#fff"/><path d="M15 12.2h5" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>',
  artillery: '<path fill="#fff" d="M5 15.6h14l-1.2 3H6.2z"/><path d="M12 15.2 18.4 7" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/><circle cx="8" cy="18.6" r="1.2" fill="#fff"/>',
  air_defense: '<path fill="#fff" d="M12 3.4 14 8v6h-4V8zM8.6 14h6.8l-1 3H9.6z"/><path d="M7 19.6a5 5 0 0 1 10 0" fill="none" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>',
  engineer: '<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 18h16"/><path d="M4 18 8 9l4 9 4-9 4 9"/></g>',
  signal: '<path d="M8 20V11" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/><circle cx="8" cy="9" r="1.8" fill="#fff"/><g fill="none" stroke="#fff" stroke-width="1.6" stroke-linecap="round"><path d="M11.4 7.2a4.6 4.6 0 0 1 0 3.6"/><path d="M14 5.4a8 8 0 0 1 0 7.2"/></g>',
  logistics: '<path fill="#fff" d="M3.6 9h8.2v7.4H3.6zM12.4 11h4.2l2.8 3v2.4h-7z"/><circle cx="7" cy="18.2" r="1.6" fill="#fff"/><circle cx="16.4" cy="18.2" r="1.6" fill="#fff"/>',
  medical: '<path d="M12 3.6 19 7v6.2c0 3.4-2.8 5.8-7 7.2-4.2-1.4-7-3.8-7-7.2V7z" fill="none" stroke="#fff" stroke-width="1.6"/><path fill="#fff" d="M10.6 8.4h2.8v3h3v2.8h-3v3h-2.8v-3h-3v-2.8h3z"/>',
  hq: '<path d="M6.5 20.4V3.6" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/><path fill="#fff" d="M6.5 4.4h8.4l-1.6 2.6 1.6 2.6H6.5z"/><path d="M4.4 20.4h9.2" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/>',
  airbase: '<path d="M4 19.6 20 5.4" stroke="#fff" stroke-width="2" stroke-linecap="round"/><path d="M8.4 20.4h11.2" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/><path fill="#fff" d="M14 14.4h3v4h-3z"/><path d="M15.5 14.4v-2.2" stroke="#fff" stroke-width="1.4" stroke-linecap="round"/>',
  naval_base: '<g fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="5" r="1.6"/><path d="M11 6.6V19M7.4 9h7.2M5 13.4a6 6 0 0 0 12 0M8.8 17.2 11 19l2.2-1.8"/></g><path d="M18.4 20.4h2.8" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/>',
  missile_site: '<path fill="#fff" d="M4 16.4h9.6l-1.2 3H5.2zM16.8 6 14.6 7.4l1.4 1.4z"/><path d="M8.6 15.6 16.8 6" stroke="#fff" stroke-width="2.2" stroke-linecap="round"/><circle cx="7" cy="20.2" r="1.3" fill="#fff"/>',
  command_post: '<path fill="none" stroke="#fff" stroke-width="1.7" stroke-linejoin="round" d="M4.6 20V9.4L12 4.6l7.4 4.8V20z"/><path d="M9.4 20v-5.2h5.2V20" fill="none" stroke="#fff" stroke-width="1.6"/><path d="M12 4.6V2.4" stroke="#fff" stroke-width="1.4" stroke-linecap="round"/>',
  hospital: '<path fill="none" stroke="#fff" stroke-width="1.7" stroke-linejoin="round" d="M5 20V8.6L12 4.4l7 4.2V20z"/><path fill="#fff" d="M10.7 9.4h2.6v2.4h2.4v2.6h-2.4v2.4h-2.6v-2.4H8.3v-2.6h2.4z"/>',
  satellite: '<rect x="10.2" y="9.6" width="3.6" height="4.8" rx=".6" fill="#fff"/><rect x="3.6" y="10.2" width="5.4" height="3.6" fill="none" stroke="#fff" stroke-width="1.4"/><rect x="15" y="10.2" width="5.4" height="3.6" fill="none" stroke="#fff" stroke-width="1.4"/><path d="M12 9.6V6.6M12 14.4v3" stroke="#fff" stroke-width="1.4" stroke-linecap="round"/>',
  cyber: '<g fill="none" stroke="#fff" stroke-width="1.5"><circle cx="12" cy="12" r="7.2"/><path d="M4.8 12h14.4M12 4.8c2.4 2 2.4 12.4 0 14.4M12 4.8c-2.4 2-2.4 12.4 0 14.4"/></g><path fill="#fff" d="M12.6 7.4 9.4 12.6h2.2l-.8 4 3.4-5.4h-2.2z"/>',
  jamming: '<g fill="none" stroke="#fff" stroke-width="1.6" stroke-linecap="round"><path d="M5.4 9.2a5.4 5.4 0 0 0 0 5.6M8.4 7.2a9 9 0 0 0 0 9.6"/></g><circle cx="15" cy="12" r="1.4" fill="#fff"/><path d="M17.6 9.4 20.6 14.6M20.6 9.4l-3 5.2" stroke="#fff" stroke-width="1.5" stroke-linecap="round"/>',
  warning: '<path fill="none" stroke="#fff" stroke-width="1.8" stroke-linejoin="round" d="M12 4.4 21 19.6H3z"/><path d="M12 9.4v4.6" stroke="#fff" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="16.8" r="1.1" fill="#fff"/>',
}

// ── 关键词 → 符号映射（与态势页面 SYMBOL_HINTS 同源；顺序即优先级，命中即返回）──
const SYMBOL_KEYWORDS: ReadonlyArray<readonly [string, string]> = [
  // 飞机细分机型
  ['预警', 'awacs'], ['侦察', 'recon'], ['轰炸', 'bomber'],
  ['运输', 'transport'], ['加油', 'tanker'], ['直升', 'helicopter'], ['无人', 'uav'],
  // 打击目标 / 设施
  ['雷达', 'radar'], ['岸舰', 'coastal'], ['防空', 'sam'], ['导弹阵地', 'missile_site'],
  ['指挥', 'flag'], ['弹药', 'depot'], ['燃油', 'fuel'], ['油库', 'fuel'],
  ['港', 'anchor'], ['跑道', 'runway'], ['机场', 'airbase'],
  ['通信', 'tower'], ['中继', 'tower'], ['医院', 'hospital'],
  // 舰船 / 地面部队 / 信息化等通用词
  ['航空母舰', 'carrier'], ['航母', 'carrier'], ['驱逐舰', 'destroyer'],
  ['护卫舰', 'frigate'], ['登陆舰', 'amphibious'], ['两栖舰', 'amphibious'],
  ['补给舰', 'supply_ship'], ['巡逻艇', 'patrol_boat'], ['潜艇', 'submarine'],
  ['潜航器', 'uuv'], ['坦克', 'armor'], ['装甲', 'armor'], ['火炮', 'artillery'],
  ['炮兵', 'artillery'], ['步兵', 'infantry'], ['人员', 'infantry'],
  ['卫星', 'satellite'], ['网络', 'cyber'], ['干扰', 'jamming'],
  ['无人机', 'uav'], ['飞机', 'fighter'], ['舰', 'boat'], ['艇', 'boat'],
  ['车', 'square'], ['仓库', 'depot'], ['基地', 'base'], ['阵地', 'ring'],
  ['告警', 'warning'], ['故障', 'boom'], ['事件', 'boom'],
  ['任务', 'flag'], ['区域', 'ring'],
]

// ── 符号 → 中文类别名（图例按类别聚合的依据）──
export const SYMBOL_CATEGORIES: Record<string, string> = {
  fighter: '飞机', awacs: '飞机', recon: '飞机', bomber: '飞机',
  transport: '飞机', tanker: '飞机', helicopter: '飞机', uav: '飞机',
  carrier: '舰船', destroyer: '舰船', frigate: '舰船', amphibious: '舰船',
  supply_ship: '舰船', patrol_boat: '舰船', boat: '舰船',
  submarine: '水下', uuv: '水下',
  base: '基地设施', airbase: '基地设施', naval_base: '基地设施',
  command_post: '基地设施', depot: '基地设施', fuel: '基地设施',
  hospital: '基地设施', tower: '基地设施', runway: '基地设施',
  anchor: '基地设施', flag: '基地设施',
  radar: '防空雷达', sam: '防空雷达', coastal: '防空雷达',
  missile_site: '防空雷达', air_defense: '防空雷达',
  infantry: '地面部队', armor: '地面部队', artillery: '地面部队',
  engineer: '地面部队', signal: '地面部队', logistics: '地面部队',
  hq: '地面部队', square: '地面部队',
  satellite: '信息化', cyber: '信息化', jamming: '信息化', source: '信息化',
  boom: '事件', cross: '事件', magnifier: '事件', warning: '事件',
  ring: '目标', hex: '目标', dot: '目标', diamond: '目标', triangle: '目标',
}

/** 无符号命中时点位图例的兜底类别名 */
export const FALLBACK_POINT_CATEGORY = '点位'

/** 按文本做确定性关键词匹配，返回符号键；未命中返回空串 */
export function matchSymbolByText(text: string): string {
  const s = String(text || '')
  if (!s) return ''
  for (const [keyword, symbol] of SYMBOL_KEYWORDS) {
    if (s.indexOf(keyword) >= 0) return symbol
  }
  return ''
}

/** 解析单个点位应使用的符号：显式 symbol 注解优先，其次名称与属性类型字段关键词匹配；未命中返回空串 */
export function matchPointSymbol(point: { name?: string; symbol?: string; props?: Record<string, any> } | null | undefined): string {
  const explicit = String((point as any)?.symbol || '').trim()
  if (explicit && SIT_SHAPES[explicit]) return explicit
  const byName = matchSymbolByText(String(point?.name || ''))
  if (byName) return byName
  // 名称未命中时，用通用属性类型字段兜底（不硬编码具体业务表字段，仅取常见类型键名）
  const props = point?.props && typeof point.props === 'object' ? point.props : null
  if (props) {
    for (const key of ['目标类型', '类型', '类别', 'type', 'category']) {
      const value = String(props[key] ?? '').trim()
      if (!value) continue
      const byType = matchSymbolByText(value)
      if (byType) return byType
    }
  }
  return ''
}

/** 符号所属中文类别；未知符号回落「目标」 */
export function symbolCategory(symbol: string): string {
  return SYMBOL_CATEGORIES[symbol] || '目标'
}

/** 仅允许可控 CSS 颜色进入 style 属性，防止注入 */
function safeSymbolColor(color: string, fallback: string): string {
  const value = String(color || '').trim()
  return /^(?:#[0-9a-f]{3,8}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}(?:\s*,\s*(?:0|1|0?\.\d+))?\s*\))$/i.test(value)
    ? value
    : fallback
}

/**
 * 生成象形符号图标 HTML（彩色圆底 + 白色 SVG 图形，与态势页面 sit-ic 同构）。
 * 仅拼接注册表内图形与校验后的颜色，业务数据不进入该 HTML。
 */
export function symbolIconHtml(symbol: string, color: string, size = 22): string {
  const shape = SIT_SHAPES[symbol] || SIT_SHAPES.dot
  const safe = safeSymbolColor(color, '#2563eb')
  const px = Math.max(12, Math.min(48, Math.round(size)))
  return (
    `<div class="sit-symbol" style="width:${px}px;height:${px}px;background:${safe}">` +
    `<svg viewBox="0 0 24 24">${shape}</svg></div>`
  )
}
