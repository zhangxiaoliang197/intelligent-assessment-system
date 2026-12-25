/**
 * 文件定位：专题地图页每个图层的独立图例生成工具。
 * 作用：仅根据单个图层的通用要素数据（geoPoints/routes/areas/circles）生成图例项，
 *       不读取其它图层、不硬编码业务字段或固定表名，供 GeoMap 图层模式展示每层自己的图例。
 *       点位图例按符号类别（飞机/舰船/基地设施等）聚合，替代逐点罗列；
 *       仅当该层存在轨迹线时才按轨迹分组罗列（此时逐组图例才有意义）。
 */

import { matchPointSymbol, symbolCategory, FALLBACK_POINT_CATEGORY } from './situationShapes'

export type LayerLegendKind = 'point' | 'route' | 'area' | 'circle'

export interface LayerLegendItem {
  kind: LayerLegendKind
  label: string
  count: number
  /** 该类点位的代表符号（象形图标渲染用）；无符号命中时为空串 */
  symbol?: string
}

export interface LayerLegendResult {
  items: LayerLegendItem[]
  /** 超出展示上限被折叠的图例项数量 */
  overflowCount: number
}

/** 默认单层最多展示的图例项数量，超出折叠为「其余 N 项」 */
export const MAX_LAYER_LEGEND_ITEMS = 8

function uniqueNames(values: any[]): string[] {
  const seen = new Set<string>()
  const names: string[] = []
  for (const value of values) {
    const text = String(value ?? '').trim()
    if (!text || seen.has(text)) continue
    seen.add(text)
    names.push(text)
  }
  return names
}

/** 按名称分组计数（保持首次出现顺序） */
function countByNames(values: any[]): Array<{ label: string; count: number }> {
  const map = new Map<string, number>()
  for (const value of values) {
    const text = String(value ?? '').trim()
    if (!text) continue
    map.set(text, (map.get(text) || 0) + 1)
  }
  return Array.from(map.entries()).map(([label, count]) => ({ label, count }))
}

/**
 * 计算单个点位的图例类别名（GeoMap 类别显隐过滤与 buildLayerLegend 必须共用同一判定）：
 * - 图层存在轨迹线时，点位归属轨迹分组，按 routeName 归类；
 * - 否则按符号类别聚合（飞机/舰船/基地设施等），无符号命中回落 routeName 或通用点位。
 */
export function pointLegendCategory(point: any, hasRoutes: boolean): string {
  if (hasRoutes) {
    return String(point?.routeName || '').trim() || FALLBACK_POINT_CATEGORY
  }
  const symbol = matchPointSymbol(point)
  if (symbol) return symbolCategory(symbol)
  return String(point?.routeName || '').trim() || FALLBACK_POINT_CATEGORY
}

/**
 * 为单个图层生成图例项：
 * - 点位：该层存在轨迹线时按轨迹分组罗列（逐组图例有意义）；
 *         否则按符号类别聚合（飞机 ×N、舰船 ×M……），避免逐点展开撑爆面板；
 * - 轨迹/区域/圆形区域：按各自 name 列出，缺失名称时归并为类型汇总。
 */
export function buildLayerLegend(
  layer: {
    points?: any[]
    routes?: any[]
    areas?: any[]
    circles?: any[]
  },
  maxItems: number = MAX_LAYER_LEGEND_ITEMS
): LayerLegendResult {
  const points = Array.isArray(layer?.points) ? layer.points : []
  const routes = Array.isArray(layer?.routes) ? layer.routes : []
  const areas = Array.isArray(layer?.areas) ? layer.areas : []
  const circles = Array.isArray(layer?.circles) ? layer.circles : []
  const all: LayerLegendItem[] = []

  if (points.length) {
    const hasRoutes = routes.length > 0
    // 按图例类别聚合计数；代表符号取该类别首个命中符号，供图例象形图标渲染
    const buckets = new Map<string, { count: number; symbol: string }>()
    for (const p of points) {
      const label = pointLegendCategory(p, hasRoutes)
      const symbol = hasRoutes ? '' : matchPointSymbol(p)
      const entry = buckets.get(label) || { count: 0, symbol: '' }
      entry.count += 1
      if (!entry.symbol && symbol) entry.symbol = symbol
      buckets.set(label, entry)
    }
    buckets.forEach((value, label) => {
      const item: LayerLegendItem = { kind: 'point', label, count: value.count }
      if (value.symbol) item.symbol = value.symbol
      all.push(item)
    })
  }

  if (routes.length) {
    const names = uniqueNames(routes.map(r => r?.name))
    if (names.length) {
      const counts = countByNames(routes.map(r => r?.name))
      counts.forEach(item => all.push({ kind: 'route', label: item.label, count: item.count }))
    } else {
      all.push({ kind: 'route', label: '轨迹', count: routes.length })
    }
  }

  if (areas.length) {
    const names = uniqueNames(areas.map(a => a?.name))
    if (names.length) {
      const counts = countByNames(areas.map(a => a?.name))
      counts.forEach(item => all.push({ kind: 'area', label: item.label, count: item.count }))
    } else {
      all.push({ kind: 'area', label: '区域', count: areas.length })
    }
  }

  if (circles.length) {
    const names = uniqueNames(circles.map(c => c?.name))
    if (names.length) {
      const counts = countByNames(circles.map(c => c?.name))
      counts.forEach(item => all.push({ kind: 'circle', label: item.label, count: item.count }))
    } else {
      all.push({ kind: 'circle', label: '圆形区域', count: circles.length })
    }
  }

  const limit = Math.max(1, Number(maxItems) || MAX_LAYER_LEGEND_ITEMS)
  if (all.length <= limit) return { items: all, overflowCount: 0 }
  return { items: all.slice(0, limit), overflowCount: all.length - limit }
}
