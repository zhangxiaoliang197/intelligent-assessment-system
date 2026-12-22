/**
 * 文件定位：专题地图页每个图层的独立图例生成工具。
 * 作用：仅根据单个图层的通用要素数据（geoPoints/routes/areas/circles）生成图例项，
 *       不读取其它图层、不硬编码业务字段或固定表名，供 GeoMap 图层模式展示每层自己的图例。
 */

export type LayerLegendKind = 'point' | 'route' | 'area' | 'circle'

export interface LayerLegendItem {
  kind: LayerLegendKind
  label: string
  count: number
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
 * 为单个图层生成图例项：
 * - 点位：优先按 routeName 分组，无分组时合并为「点位」总数；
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
    const groups = countByNames(points.map(p => p?.routeName))
    if (groups.length > 1) {
      groups.forEach(group => all.push({ kind: 'point', label: group.label, count: group.count }))
    } else if (groups.length === 1) {
      all.push({ kind: 'point', label: groups[0].label, count: groups[0].count })
    } else {
      all.push({ kind: 'point', label: '点位', count: points.length })
    }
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
