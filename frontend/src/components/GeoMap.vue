<template>
  <div class="geo-map-container" :class="{ 'is-compact': compact }">
    <div v-if="showHeader && !compact" class="geo-map-header">
      <span class="geo-map-title">坐标可视化</span>
      <div class="geo-map-header-right">
        <span class="geo-map-count">{{ mapPoints.length }} 个坐标点</span>
        <span v-if="mapRoutes.length > 0" class="geo-map-count geo-map-route-count">
          {{ mapRoutes.length }} 条路线
        </span>
        <span v-if="mapAreas.length > 0" class="geo-map-count geo-map-area-count">
          {{ mapAreas.length }} 个区域
        </span>
        <span v-if="mapCircles.length > 0" class="geo-map-count geo-map-circle-count">
          {{ mapCircles.length }} 个圆形区域
        </span>
        <span v-if="drawnCount > 0" class="geo-map-count geo-map-drawn-count">
          {{ drawnCount }} 个手绘元素
        </span>
      </div>
    </div>
    <div ref="mapContainer" class="geo-map-content">
      <!-- 多图层模式：每个图层独立卡片，包含显隐开关、独立图例与数据溯源数据库符号 -->
      <div v-if="hasLayers" class="geo-route-sidebar geo-layer-sidebar" :class="{ 'is-collapsed': !legendExpanded }">
        <div class="geo-route-sidebar-toggle" :title="legendExpanded ? '收起图层与图例' : '图层与图例'" @click="legendExpanded = !legendExpanded">
          <svg class="geo-route-sidebar-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="12 2 2 7 12 12 22 7 12 2"></polygon>
            <polyline points="2 17 12 22 22 17"></polyline>
            <polyline points="2 12 12 17 22 12"></polyline>
          </svg>
        </div>
        <div v-show="legendExpanded" class="geo-route-sidebar-body geo-layer-panel">
          <div class="geo-route-sidebar-header">
            <span class="geo-route-sidebar-title">图层与图例 ({{ visibleLayerCount }}/{{ layerList.length }})</span>
            <div class="geo-route-sidebar-actions">
              <span class="geo-route-sidebar-action" @click="showAllLayers">全显</span>
              <span class="geo-route-sidebar-action" @click="hideAllLayers">全隐</span>
            </div>
          </div>
          <div class="geo-layer-list">
            <div
              v-for="layer in layerCards"
              :key="layer.id"
              class="geo-layer-card"
              :class="{ 'is-hidden-layer': !layer.visible }"
              :data-layer-id="layer.id"
            >
              <div class="geo-layer-head">
                <label class="geo-layer-check" :title="layer.visible ? '隐藏该图层' : '显示该图层'">
                  <input type="checkbox" :checked="layer.visible" @change="toggleLayer(layer.id)" />
                </label>
                <span class="geo-route-sidebar-color" :style="{ background: layer.color }"></span>
                <span class="geo-layer-name" :title="layer.name">{{ layer.name }}</span>
                <span
                  v-if="layer.stale"
                  class="geo-layer-badge is-warn"
                  :title="layer.refreshError || '数据刷新失败，展示上次数据'"
                >过期</span>
                <span
                  v-if="layer.truncated"
                  class="geo-layer-badge is-truncate"
                  :title="`已展示前 ${layer.rowCount || layer.points.length} 条点位，数据已截断`"
                >截断</span>
                <button
                  type="button"
                  class="geo-layer-db-btn"
                  title="数据溯源：查看该图层数据表与 SQL"
                  aria-label="数据溯源"
                  @click.stop="emitLayerTrace(layer.id)"
                >
                  <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                    <ellipse cx="12" cy="5" rx="7.5" ry="3" />
                    <path d="M4.5 5v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3V5" />
                    <path d="M4.5 11v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3v-6" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="geo-layer-collapse-btn"
                  :title="layerLegendCollapsed[layer.id] ? '展开该层图例' : '收起该层图例'"
                  @click.stop="toggleLayerLegend(layer.id)"
                >
                  {{ layerLegendCollapsed[layer.id] ? '▸' : '▾' }}
                </button>
              </div>
              <div v-show="!layerLegendCollapsed[layer.id]" class="geo-layer-legend">
                <div
                  v-for="item in layer.legend.items"
                  :key="`${item.kind}-${item.label}`"
                  class="geo-layer-legend-item"
                  :class="{ 'is-category': item.kind === 'point', 'is-off': item.kind === 'point' && isCategoryHidden(layer.id, item.label) }"
                  :title="item.kind === 'point' ? `${item.label} ${item.count}（点击显示/隐藏该类）` : item.label"
                  @click="item.kind === 'point' && toggleCategory(layer.id, item.label)"
                >
                  <!-- 象形符号类别项：彩色圆底 + SVG 图形，与地图标记同构 -->
                  <span
                    v-if="item.symbol"
                    class="geo-legend-symbol"
                    v-html="symbolIconHtml(item.symbol, layer.color, 18)"
                  ></span>
                  <span
                    v-else
                    class="geo-legend-icon"
                    :class="`is-${item.kind}`"
                    :style="legendIconStyle(layer.color, item.kind)"
                  ></span>
                  <span class="geo-layer-legend-label">{{ item.label }}</span>
                  <span class="geo-layer-legend-count">{{ item.count }}</span>
                </div>
                <div v-if="layer.legend.overflowCount" class="geo-layer-legend-more">
                  其余 {{ layer.legend.overflowCount }} 项
                </div>
                <div v-if="!layer.legend.items.length" class="geo-layer-legend-empty">暂无图例要素</div>
              </div>
            </div>
          </div>
        </div>
      </div>
      <div v-if="(!hasLayers || layerList.length <= 1) && mapGroups.length > 1" class="geo-route-sidebar" :class="{ 'is-collapsed': !legendExpanded }">
        <div class="geo-route-sidebar-toggle" :title="legendExpanded ? '收起图层' : '图层'" @click="legendExpanded = !legendExpanded">
          <svg class="geo-route-sidebar-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="12 2 2 7 12 12 22 7 12 2"></polygon>
            <polyline points="2 17 12 22 22 17"></polyline>
            <polyline points="2 12 12 17 22 12"></polyline>
          </svg>
        </div>
        <div v-show="legendExpanded" class="geo-route-sidebar-body">
          <div class="geo-route-sidebar-header">
            <span class="geo-route-sidebar-title">图层 ({{ visibleGroupCount }}/{{ mapGroups.length }})</span>
            <div class="geo-route-sidebar-actions">
              <span class="geo-route-sidebar-action" @click="showAllGroups">全选</span>
              <span class="geo-route-sidebar-action" @click="hideAllGroups">隐藏</span>
            </div>
          </div>
          <div class="geo-route-sidebar-list">
            <label v-for="g in mapGroups" :key="g" class="geo-route-sidebar-item">
              <input type="checkbox" :checked="!hiddenGroups.has(g)" @change="toggleGroup(g)" />
              <span class="geo-route-sidebar-color" :style="{ background: getColorByName(g) }"></span>
              <span class="geo-route-sidebar-name" :title="g">{{ g }}</span>
            </label>
          </div>
        </div>
      </div>
    </div>
    <div v-if="!compact && mapPoints.length > 0" class="geo-point-table">
      <div class="geo-table-header" @click="tableExpanded = !tableExpanded" style="cursor:pointer; user-select:none">
        <span class="geo-table-title">{{ tableExpanded ? '▼' : '▶' }} 提取坐标点 ({{ mapPoints.length }})</span>
      </div>
      <table v-if="tableExpanded">
        <thead>
          <tr>
            <th>名称</th>
            <th>经度</th>
            <th>纬度</th>
            <th v-for="col in extraColumns" :key="col">{{ cnLabel(col) }}</th>
            <th>原文</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(p, i) in displayPoints" :key="i">
            <td>
              <span class="point-dot" :style="{ background: getColorByName(p.routeName || p.name) }"></span>
              {{ p.name }}
            </td>
            <td>{{ p.lng.toFixed(4) }}</td>
            <td>{{ p.lat.toFixed(4) }}</td>
            <td v-for="col in extraColumns" :key="col">{{ p.props?.[col] ?? '-' }}</td>
            <td class="raw-cell" :title="p.raw">{{ p.raw }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="tableExpanded && tableTruncated" class="geo-table-truncated">
        仅展示前 {{ displayPoints.length }} 行，共 {{ mapPoints.length }} 行（地图已显示全部坐标点）
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, watch, onUnmounted, computed, nextTick } from 'vue'
import L from 'leaflet'
import 'leaflet-draw'
import 'leaflet-draw/dist/leaflet.draw.css'
// 点位聚合插件（态势图-排版多样性与产物质量校验方案 §三.②）：
// 图层 density=cluster/heavy 时标点走 markerClusterGroup，避免密集平铺
import 'leaflet.markercluster'
import 'leaflet.markercluster/dist/MarkerCluster.css'
import 'leaflet.markercluster/dist/MarkerCluster.Default.css'
import gcoord from 'gcoord'
import { type GeoPoint } from '@/utils/geoParser'
import { type GeoRoute, type GeoArea } from '@/utils/geoAnnotation'
import { type CircleArea } from '@/utils/mapAnnotationParser'
import { cnLabel } from '@/utils/mapAnnotationParser'
import { type MapLayerConfig, loadMapLayersConfig } from '@/utils/mapTileConfig'
import { buildLayerLegend, pointLegendCategory } from '@/utils/mapLayerLegend'
// 象形符号注册表：沿用态势页面符号设计（飞机/舰船/基地等），供点位渲染与类别图例复用
import { matchPointSymbol, symbolIconHtml } from '@/utils/situationShapes'

interface GeoMapLayer {
  id?: string
  name?: string
  color?: string
  points?: GeoPoint[]
  routes?: GeoRoute[]
  areas?: GeoArea[]
  circles?: CircleArea[]
  stale?: boolean
  truncated?: boolean
  refreshError?: string
  rowCount?: number
  refreshedAt?: string
}

const props = withDefaults(defineProps<{
  points: GeoPoint[]
  routes?: GeoRoute[]
  areas?: GeoArea[]
  circles?: CircleArea[]
  /** 专题定制多图层地图；传入后按图层显隐并兼容原有单层 props */
  layers?: GeoMapLayer[]
  /** WGS84 视口。态势插槽恢复历史报告时以它为准。 */
  viewport?: { center: [number, number]; zoom: number }
  title?: string
  compact?: boolean  // 紧凑模式：隐藏标题栏和坐标表，适用于嵌入其他面板
  showHeader?: boolean   // 隐藏“坐标可视化”头部
  showTable?: boolean    // 隐藏坐标点表格
  /** 后端密度分级标（sparse/normal/cluster/heavy）；cluster/heavy 时标点启用聚合 */
  density?: string
  /** 用户未手动操作地图时，图层数据到达自动适配到全部可见层范围（专题地图页使用） */
  autoFit?: boolean
  /** 只读展示模式：不初始化手绘/编辑控件（专题地图页使用） */
  readonly?: boolean
  /** 图层与图例面板默认展开（专题地图页使用） */
  legendDefaultExpanded?: boolean
}>(), {
  showHeader: true,
  showTable: true,
  autoFit: false,
  readonly: false,
  legendDefaultExpanded: false,
})

const emit = defineEmits<{
  (e: 'marker-click', payload: { point: GeoPoint; layerId?: string }): void
  (e: 'region-select', payload: { regionId: string; name: string; geometry?: any }): void
  (e: 'draw-end', payload: { type: string; geojson: any; name?: string }): void
  (e: 'viewport-change', vp: { center: [number, number]; zoom: number }): void
  /** 点击图层数据库符号：请求打开该图层的数据表与 SQL 溯源弹窗 */
  (e: 'layer-trace', layerId: string): void
}>()

const mapContainer = ref<HTMLElement | null>(null)
let map: L.Map | null = null
// 用户是否已手动交互（拖动/缩放/双击）。一旦交互，数据变化不再自动 fitBounds，
// 避免时间轴播放等高频数据更新时地图反复缩放。
let mapUserInteracted = false
let markers: L.Marker[] = []
let circleMarkers: L.CircleMarker[] = []
let spiderLineLayer: L.FeatureGroup | null = null
let routeLayers: L.Polyline[] = []
let areaLayers: L.Polygon[] = []
let circleLayers: L.Circle[] = []
let tileLayers: { layer: L.TileLayer; config: MapLayerConfig }[] = []

// ── 用户手绘图层 ──
let drawnItems: L.FeatureGroup | null = null
let drawControl: L.Control.Draw | null = null
const drawnCount = ref(0)

const tableExpanded = ref(false)

// ── 图层控制：按分组(路线名/站名)捆绑显隐，路线与对应点联动 ──
const hiddenGroups = ref<Set<string>>(new Set())
const legendExpanded = ref(props.legendDefaultExpanded)

// ── 专题多图层控制：按图层显隐各层点位/路线/区域/圆 ──
const hiddenLayers = ref<Set<string>>(new Set())
const layerLegendCollapsed = ref<Record<string, boolean>>({})
const LAYER_FALLBACK_COLORS = ['#2563eb', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#06b6d4']
// ── 类别显隐控制：图例点击按符号类别（飞机/舰船/基地设施等）切换该类点位显隐 ──
const hiddenCategories = ref<Set<string>>(new Set())
// 象形符号标记阈值：超过后全部回落圆点（divIcon 每个 Point 创建 DOM，数量过大卡顿）
const SYMBOL_MARKER_MAX = 300

function categoryKey(layerId: string, label: string): string {
  return `${layerId}::${label}`
}

function isCategoryHidden(layerId: string, label: string): boolean {
  return hiddenCategories.value.has(categoryKey(layerId, label))
}

/** 图例点击切换类别显隐，并重绘点位（保留当前视野不触发 fit） */
function toggleCategory(layerId: string, label: string) {
  const key = categoryKey(layerId, label)
  const next = new Set(hiddenCategories.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  hiddenCategories.value = next
  if (map) addMarkers(false)
}

const hasLayers = computed(() => Array.isArray(props.layers) && props.layers.length > 0)

interface ResolvedLayer {
  id: string
  name: string
  color: string
  visible: boolean
  points: GeoPoint[]
  routes: GeoRoute[]
  areas: GeoArea[]
  circles: CircleArea[]
  stale: boolean
  truncated: boolean
  refreshError: string
  rowCount: number
}

const layerList = computed<ResolvedLayer[]>(() => {
  if (hasLayers.value) {
    return (props.layers || []).map((layer, idx) => {
      const id = String(layer.id || layer.name || `layer-${idx}`)
      return {
        id,
        name: String(layer.name || `图层${idx + 1}`),
        color: String(layer.color || LAYER_FALLBACK_COLORS[idx % LAYER_FALLBACK_COLORS.length]),
        visible: !hiddenLayers.value.has(id),
        points: layer.points || [],
        routes: layer.routes || [],
        areas: layer.areas || [],
        circles: layer.circles || [],
        stale: !!layer.stale,
        truncated: !!layer.truncated,
        refreshError: String(layer.refreshError || ''),
        rowCount: Number(layer.rowCount || 0),
      }
    })
  }
  return [{
    id: '__single__',
    name: '',
    color: '',
    visible: true,
    points: props.points || [],
    routes: props.routes || [],
    areas: props.areas || [],
    circles: props.circles || [],
    stale: false,
    truncated: false,
    refreshError: '',
    rowCount: 0,
  }]
})

const visibleLayerCount = computed(() => layerList.value.filter(l => l.visible).length)

/** 每个图层独立卡片：图层信息 + 该层自己的图例（仅由本层数据生成） */
const layerCards = computed(() => layerList.value.map(layer => ({
  ...layer,
  legend: buildLayerLegend(layer),
})))

function toggleLayerLegend(layerId: string) {
  layerLegendCollapsed.value = {
    ...layerLegendCollapsed.value,
    [layerId]: !layerLegendCollapsed.value[layerId]
  }
}

function legendIconStyle(color: string, kind: string) {
  const safe = safeColor(color, LAYER_FALLBACK_COLORS[0])
  if (kind === 'point') return { backgroundColor: safe, borderColor: safe }
  return { borderColor: safe, color: safe, backgroundColor: 'transparent' }
}

function emitLayerTrace(layerId: string) {
  emit('layer-trace', layerId)
}

const mapPoints = computed<GeoPoint[]>(() => {
  const out: GeoPoint[] = []
  for (const layer of layerList.value) {
    if (!layer.visible) continue
    const hasRoutes = layer.routes.length > 0
    for (const p of layer.points) {
      // 图层色优先于名称哈希色，保留点自身显式颜色
      out.push({
        ...p,
        color: (p as any).color || layer.color || undefined,
        layerName: layer.name,
        // 图层 id 与图例类别随点下发：类别显隐按「图层::类别」键隔离，过滤与图例共用同一判定
        _layerId: layer.id,
        _category: pointLegendCategory(p, hasRoutes),
      } as GeoPoint)
    }
  }
  return out
})

const mapRoutes = computed<GeoRoute[]>(() =>
  layerList.value.filter(l => l.visible).flatMap(l => l.routes.map(r => ({
    ...r,
    color: (r as any).color || l.color || undefined,
    layerName: l.name,
  }) as GeoRoute)))
const mapAreas = computed<GeoArea[]>(() =>
  layerList.value.filter(l => l.visible).flatMap(l => l.areas.map(a => ({
    ...a,
    color: (a as any).color || l.color || undefined,
    layerName: l.name,
  }) as GeoArea)))
const mapCircles = computed<CircleArea[]>(() =>
  layerList.value.filter(l => l.visible).flatMap(l => l.circles.map(c => ({
    ...c,
    layerName: l.name,
  }) as CircleArea)))

const pointGroupKey = (p: GeoPoint) => p.routeName || p.name || ''
const routeGroupKey = (r: GeoRoute) => r.name || ''

/** 所有可显隐的分组（路线名 + 点所属路线名 去重） */
const mapGroups = computed(() => {
  const keys: string[] = []
  const seen = new Set<string>()
  const push = (k: string) => {
    if (!k || seen.has(k)) return
    seen.add(k)
    keys.push(k)
  }
  for (const r of mapRoutes.value) push(routeGroupKey(r))
  for (const p of mapPoints.value) push(pointGroupKey(p))
  for (const a of mapAreas.value) push(a.name)
  for (const c of mapCircles.value) push(c.name)
  return keys
})

const visibleGroupCount = computed(() => {
  const hidden = hiddenGroups.value
  return mapGroups.value.filter((k) => !hidden.has(k)).length
})

/** 动态发现所有点共同的附加属性列（排除 lng/lat/name/raw） */
const extraColumns = computed(() => {
  const seen = new Set<string>()
  const result: string[] = []
  for (const p of mapPoints.value) {
    if (p.props) {
      for (const k of Object.keys(p.props)) {
        if (!seen.has(k)) {
          seen.add(k)
          result.push(k)
        }
      }
    }
  }
  return result
})

/** 表格展示上限：超过 200 行只渲染前 200 行，避免数千行 DOM 卡死浏览器 */
const TABLE_DISPLAY_LIMIT = 200
const displayPoints = computed(() => mapPoints.value.slice(0, TABLE_DISPLAY_LIMIT))
const tableTruncated = computed(() => mapPoints.value.length > TABLE_DISPLAY_LIMIT)

// ── 地图图层配置：共享工具（ArtifactSandbox 沙箱同源复用）──
// MapLayerConfig / DEFAULT_BASE_URL / buildLayers / loadActiveTileLayers 从 @/utils/mapTileConfig 导入

const colors = [
  '#e74c3c', '#3498db', '#2ecc71', '#f39c12', '#9b59b6',
  '#1abc9c', '#e67e22', '#2980b9', '#c0392b', '#27ae60',
  '#8e44ad', '#d35400',
]

/** Leaflet popup/divIcon 接收 HTML 字符串，所有业务数据必须先转义。 */
function escapeHtml(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/** 仅允许可控 CSS 颜色进入 divIcon 的 style 属性。 */
function safeColor(value: unknown, fallback: string): string {
  const color = String(value ?? '').trim()
  return /^(?:#[0-9a-f]{3,8}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}(?:\s*,\s*(?:0|1|0?\.\d+))?\s*\))$/i.test(color)
    ? color
    : fallback
}

function safeNumber(value: unknown, fallback: number, min: number, max: number): number {
  const number = Number(value)
  return Number.isFinite(number) ? Math.min(max, Math.max(min, number)) : fallback
}

/** 名称 → 颜色（简单 hash，同名同色） */
function getColorByName(name: string): string {
  let hash = 0
  for (let i = 0; i < name.length; i++) {
    hash = name.charCodeAt(i) + ((hash << 5) - hash)
  }
  return colors[Math.abs(hash) % colors.length]
}

// ── 把本机 GeoServer 绝对地址转成同源代理相对路径（normalizeBaseUrl 已抽至共享工具）──

// ── 根据 type + baseUrl 客户端构建图层（buildLayers 已抽至共享工具）──

const fitViewport = computed(() => {
  const pts = mapPoints.value
  if (pts.length === 0) return { center: [35.0, 104.0] as L.LatLngTuple, zoom: 4 }
  if (pts.length === 1) return { center: [pts[0].lat, pts[0].lng] as L.LatLngTuple, zoom: 9 }
  const lngs = pts.map(p => p.lng)
  const lats = pts.map(p => p.lat)
  const minLng = Math.min(...lngs)
  const maxLng = Math.max(...lngs)
  const minLat = Math.min(...lats)
  const maxLat = Math.max(...lats)
  const centerLat = (minLat + maxLat) / 2
  const centerLng = (minLng + maxLng) / 2
  const lngSpan = maxLng - minLng || 1
  const latSpan = maxLat - minLat || 1
  const zoomLng = Math.log2(360 / lngSpan) - 1
  const zoomLat = Math.log2(180 / latSpan) - 1
  const zoom = Math.min(zoomLng, zoomLat, 18)
  return { center: [centerLat, centerLng] as L.LatLngTuple, zoom: Math.max(zoom, 4) }
})

function transformCoord(lng: number, lat: number): [number, number] {
  const result = gcoord.transform([lng, lat], gcoord.WGS84, gcoord.GCJ02)
  return [result[1], result[0]]
}

/** 手绘几何（GCJ02，画在 GCJ02 地图上）逆转为 WGS84。gcoord 会原地修改 GeoJSON，先深拷贝。 */
function toWgs84GeoJSON(gj: any): any {
  return gcoord.transform(JSON.parse(JSON.stringify(gj)), gcoord.GCJ02, gcoord.WGS84)
}

function buildTileLayers(layerConfigs: MapLayerConfig[]) {
  tileLayers = layerConfigs.map(cfg => {
    const opts: L.TileLayerOptions = {
      tms: cfg.tms ?? false,
      maxZoom: cfg.maxZoom,
      minZoom: cfg.minZoom,
      opacity: cfg.opacity,
      attribution: cfg.attribution ?? 'GeoWebCache',
    }
    if (cfg.subdomains) opts.subdomains = cfg.subdomains
    return {
      config: cfg,
      layer: L.tileLayer(cfg.urlTemplate, opts),
    }
  })
}

function addTileLayers() {
  tileLayers.forEach(tl => {
    tl.layer.addTo(map!)
    tl.layer.setOpacity(tl.config.opacity)
  })
}

function clearTileLayers() {
  tileLayers.forEach(tl => {
    if (map) map.removeLayer(tl.layer)
  })
  tileLayers = []
}

// ── 瓦片失败回退：高德瓦片不可达时自动降级为 GeoWebCache 内网图层 ──
let fallbackApplied = false

/** 移除当前底图并挂上备用图层（只执行一次，避免反复抖动） */
function applyFallbackTileLayers(fallback: MapLayerConfig[]) {
  if (fallbackApplied || !fallback.length || !map) return
  fallbackApplied = true
  clearTileLayers()
  buildTileLayers(fallback)
  addTileLayers()
  updateLayerOpacity()
  console.warn('[GeoMap] 底图瓦片加载失败，已回退为 GeoWebCache 备用图层')
}

/** 监听瓦片加载错误，连续失败达到阈值即触发回退 */
function watchTileErrors(fallback: MapLayerConfig[]) {
  if (!fallback.length) return
  let errorCount = 0
  tileLayers.forEach(({ layer }) => {
    layer.on('tileerror', () => {
      errorCount += 1
      if (errorCount >= 6) applyFallbackTileLayers(fallback)
    })
  })
}

// ── leaflet-draw 中文本地化 ──
;(L as any).drawLocal = {
  draw: {
    toolbar: {
      actions: { title: '取消绘制', text: '取消' },
      finish: { title: '完成绘制', text: '完成' },
      undo: { title: '删除上一个点', text: '删除最后一点' },
      buttons: {
        polyline: '绘制折线 - 标注路线/连线',
        polygon: '绘制多边形 - 标注区域范围',
        circle: '绘制圆形 - 标注半径范围',
        marker: '放置标记点 - 补充标注点位',
        rectangle: '绘制矩形',
        circlemarker: '绘制圆形标记',
      },
    },
    handlers: {
      circle: {
        tooltip: { start: '点击并拖动绘制圆形' },
        radius: '半径',
      },
      circlemarker: { tooltip: { start: '点击地图放置圆形标记' } },
      marker: { tooltip: { start: '点击地图放置标记点' } },
      polygon: {
        tooltip: {
          start: '点击开始绘制多边形',
          cont: '点击继续绘制多边形',
          end: '点击起点闭合多边形',
        },
      },
      polyline: {
        error: '<strong>错误:</strong> 边不能交叉!',
        tooltip: {
          start: '点击开始绘制折线',
          cont: '点击继续绘制折线',
          end: '点击最后一点完成折线',
        },
      },
      rectangle: { tooltip: { start: '点击并拖动绘制矩形' } },
      simpleshape: { tooltip: { end: '释放鼠标完成绘制' } },
    },
  },
  edit: {
    toolbar: {
      actions: {
        save: { title: '保存更改', text: '保存' },
        cancel: { title: '取消编辑，放弃更改', text: '取消' },
        clearAll: { title: '清除全部', text: '清除全部' },
      },
      buttons: { edit: '编辑 - 修改已绘制要素', editDisabled: '没有可编辑的要素', remove: '删除 - 移除已绘制要素', removeDisabled: '没有可删除的要素' },
    },
    handlers: {
      edit: {
        tooltip: { text: '拖拽手柄或标记点来编辑要素', subtext: '点击"取消"放弃更改' },
      },
      remove: {
        tooltip: { text: '点击要删除的要素' },
      },
    },
  },
}

// ── 初始化绘制控件 ──
function initDrawControl() {
  if (!map) return

  // 用户手绘要素容器（独立图层组）
  drawnItems = new L.FeatureGroup()
  map.addLayer(drawnItems)

  // 绘制工具栏配置
  const drawOptions: L.Control.DrawConstructorOptions = {
    position: 'topright',
    draw: {
      polygon: {
        allowIntersection: false,
        showArea: true,
        shapeOptions: { color: '#e74c3c', weight: 2, fillOpacity: 0.2 },
      },
      rectangle: false,
      circle: {
        shapeOptions: { color: '#2ecc71', weight: 2, fillOpacity: 0.2 },
      },
      polyline: {
        shapeOptions: { color: '#f39c12', weight: 3 },
      },
      marker: {
        icon: L.divIcon({
          className: 'geo-draw-marker',
          html: '<div style="background:#e74c3c;width:12px;height:12px;border-radius:50%;border:2px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,0.3)"></div>',
          iconSize: [16, 16],
          iconAnchor: [8, 8],
        }),
      },
      circlemarker: false,
    },
    edit: {
      featureGroup: drawnItems,
      edit: {},
      remove: true,
    },
  }

  drawControl = new L.Control.Draw(drawOptions)
  map.addControl(drawControl)

  // ── 默认名称映射 ──
  const defaultNames: Record<string, string> = {
    polygon: '区域',
    circle: '圆形范围',
    polyline: '路线',
    marker: '标注点',
  }

  /** 生成可编辑名称的 popup HTML */
  function buildPopupHtml(name: string): string {
    return `<div class="geo-name-popup">
      <span class="geo-name-display">
        <strong class="geo-name-label">${escapeHtml(name)}</strong>
        <button class="geo-name-edit-btn" title="修改名称">✎</button>
      </span>
      <span class="geo-name-edit-row" style="display:none">
        <input class="geo-name-input" value="${escapeHtml(name)}" />
        <button class="geo-name-save-btn">确认</button>
        <button class="geo-name-cancel-btn">取消</button>
      </span>
    </div>`
  }

  /** 为图层绑定可编辑名称的 popup */
  function bindEditablePopup(layer: any, initialName: string) {
    layer._customName = initialName
    layer.bindPopup(buildPopupHtml(initialName))

    layer.on('popupopen', function (this: any) {
      const popup = this.getPopup()
      const el = popup.getElement()
      if (!el) return

      const displayRow = el.querySelector('.geo-name-display') as HTMLElement
      const editRow = el.querySelector('.geo-name-edit-row') as HTMLElement
      const editBtn = el.querySelector('.geo-name-edit-btn') as HTMLElement
      const inputEl = el.querySelector('.geo-name-input') as HTMLInputElement
      const saveBtn = el.querySelector('.geo-name-save-btn') as HTMLElement
      const cancelBtn = el.querySelector('.geo-name-cancel-btn') as HTMLElement

      if (!displayRow || !editRow) return

      // 点击编辑按钮 → 切换到输入模式
      editBtn?.addEventListener('click', (ev: Event) => {
        ev.stopPropagation()
        displayRow.style.display = 'none'
        editRow.style.display = 'flex'
        inputEl.value = this._customName || ''
        inputEl.focus()
        inputEl.select()
      })

      // 保存
      const doSave = () => {
        const newName = inputEl.value.trim() || this._customName || initialName
        this._customName = newName
        // 更新 popup 内容（不关闭）
        popup.setContent(buildPopupHtml(newName))
        popup.update()
      }

      saveBtn?.addEventListener('click', doSave)
      inputEl?.addEventListener('keydown', (ev: KeyboardEvent) => {
        if (ev.key === 'Enter') doSave()
      })

      // 取消
      cancelBtn?.addEventListener('click', () => {
        displayRow.style.display = ''
        editRow.style.display = 'none'
      })
    })
  }

  // ── 绘制完成事件 ──
  map.on(L.Draw.Event.CREATED, (e: any) => {
    const layer = e.layer
    drawnItems!.addLayer(layer)
    updateDrawnCount()

    const initialName = defaultNames[e.layerType] || '手绘元素'
    bindEditablePopup(layer, initialName)

    const name = layer._customName || initialName
    emit('draw-end', {
      type: e.layerType === 'rectangle' ? 'polygon' : e.layerType,
      geojson: toWgs84GeoJSON(layer.toGeoJSON()),
      name,
    })
  })

  // ── 编辑完成事件 ──
  map.on(L.Draw.Event.EDITED, () => {
    updateDrawnCount()
  })

  // ── 删除完成事件 ──
  map.on(L.Draw.Event.DELETED, () => {
    updateDrawnCount()
  })
}

/** 更新手绘元素计数 */
function updateDrawnCount() {
  if (drawnItems) {
    drawnCount.value = drawnItems.getLayers().length
  }
}

async function initMap() {
  if (!mapContainer.value) return

  const layersConfig = await loadMapLayersConfig()

  const initialViewport = resolveViewport()
  map = L.map(mapContainer.value, {
    center: initialViewport.center,
    zoom: initialViewport.zoom,
    zoomControl: true,
    attributionControl: false,
    minZoom: 3,
    maxZoom: 18,
    preferCanvas: true,
  })

  buildTileLayers(layersConfig.primary)
  addTileLayers()
  watchTileErrors(layersConfig.fallback)

  // ── 初始化绘制控件（在瓦片层之上，AI标注层之下）；只读全屏地图模式不加载绘制工具 ──
  if (!props.readonly) initDrawControl()

  map.on('zoomend', updateLayerOpacity)
  map.on('moveend', onViewportChange)
  // 用户一旦手动交互，锁定视图，后续数据更新不再自动适配
  map.on('mousedown wheel dblclick', () => { mapUserInteracted = true })
  updateLayerOpacity()

  addMarkers()
  addRoutes()
  addAreas()
  addCircles()
}

/** 地图平移/缩放结束后向外发送 viewport（仅 emit，不回写，避免与 props 形成循环）。 */
function onViewportChange() {
  if (!map) return
  const c = map.getCenter()
  const wgs84 = gcoord.transform([c.lng, c.lat], gcoord.GCJ02, gcoord.WGS84)
  emit('viewport-change', {
    center: [Number(wgs84[1].toFixed(6)), Number(wgs84[0].toFixed(6))],
    zoom: map.getZoom(),
  })
}

function resolveViewport(): { center: L.LatLngTuple; zoom: number } {
  if (props.viewport?.center?.length === 2) {
    const [lat, lng] = transformCoord(props.viewport.center[1], props.viewport.center[0])
    return {
      center: [lat, lng],
      zoom: safeNumber(props.viewport.zoom, 4, 3, 18),
    }
  }
  return fitViewport.value
}

function applyViewport() {
  if (!map || !props.viewport) return
  const target = resolveViewport()
  const current = map.getCenter()
  const zoom = map.getZoom()
  if (Math.abs(current.lat - target.center[0]) < 0.00001
    && Math.abs(current.lng - target.center[1]) < 0.00001
    && zoom === target.zoom) return
  map.setView(target.center, target.zoom, { animate: false })
}

/**
 * 根据当前缩放级别动态调整各图层透明度
 * 使用图层 ID 识别不同图层，应用与原硬编码逻辑一致的规则
 */
function updateLayerOpacity() {
  if (!map) return
  const z = map.getZoom()

  tileLayers.forEach(({ layer, config }) => {
    let opacity = config.opacity

    // 按图层 ID 应用与原来一致的缩放透明度规则
    if (z >= 13) {
      if (config.id.includes('provinces')) opacity = 0.1
      else if (config.id.includes('cities')) opacity = 0.4
      else if (config.id.includes('waterareas')) opacity = 0.9
      else if (config.id.includes('waterways')) opacity = 0.8
      else if (config.id.includes('roads')) opacity = 0.9
      else if (config.id.includes('railways')) opacity = 0.7
    } else if (z >= 10) {
      if (config.id.includes('provinces')) opacity = 0.15
      else if (config.id.includes('cities')) opacity = 0.5
      else if (config.id.includes('waterareas')) opacity = 0.8
      else if (config.id.includes('waterways')) opacity = 0.7
      else if (config.id.includes('roads')) opacity = 0.8
      else if (config.id.includes('railways')) opacity = 0.6
    } else if (z >= 7) {
      if (config.id.includes('provinces')) opacity = 0.3
      else if (config.id.includes('cities')) opacity = 0.5
      else if (config.id.includes('waterareas')) opacity = 0.6
      else if (config.id.includes('waterways')) opacity = 0.5
      else if (config.id.includes('roads')) opacity = 0.5
      else if (config.id.includes('railways')) opacity = 0.4
    }
    // z < 7 使用各自的默认 opacity

    layer.setOpacity(opacity)
  })
}

// 大量标点时跳过 DOM 标签和螺旋线的阈值（circleMarker 走 canvas 仍可承受数千点）
const LABEL_SKIP_THRESHOLD = 500
// 点位聚合分组（density=cluster/heavy 时创建；普通模式为 null）
let clusterGroup: L.MarkerClusterGroup | null = null

/** 是否启用点位聚合：后端 density 打标优先，未打标时按数量兜底 */
function clusterEnabled(pointCount: number): boolean {
  if (props.density === 'cluster' || props.density === 'heavy') return true
  if (props.density) return false // sparse/normal 显式不聚合
  return pointCount > LABEL_SKIP_THRESHOLD // 兼容旧产物（无 density 字段）
}

/** 构造聚合图标：按子点主导符号渲染象形图标 + 数量角标；无符号子点时用数字聚合圆 */
function buildClusterIcon(cluster: any): L.DivIcon {
  const children: any[] = typeof cluster?.getAllChildMarkers === 'function' ? cluster.getAllChildMarkers() : []
  const total = Number(typeof cluster?.getChildCount === 'function' ? cluster.getChildCount() : children.length) || children.length
  const counts = new Map<string, { count: number; color: string }>()
  for (const child of children) {
    const symbol = String(child?.__symbol || '')
    if (!symbol) continue
    const entry = counts.get(symbol) || { count: 0, color: String(child?.__color || '#2563eb') }
    entry.count += 1
    counts.set(symbol, entry)
  }
  if (counts.size) {
    let bestSymbol = ''
    let bestColor = '#2563eb'
    let bestCount = -1
    counts.forEach((value, symbol) => {
      if (value.count > bestCount) {
        bestCount = value.count
        bestSymbol = symbol
        bestColor = value.color
      }
    })
    const iconSize = total >= 100 ? 34 : total >= 10 ? 30 : 26
    const box = iconSize + 10
    return L.divIcon({
      className: 'geo-sym-cluster',
      html: `<div class="geo-cluster-symbol">${symbolIconHtml(bestSymbol, bestColor, iconSize)}<span class="geo-cluster-count">${total}</span></div>`,
      iconSize: [box, box],
      iconAnchor: [box / 2, box / 2],
    })
  }
  const size = total >= 100 ? 40 : total >= 10 ? 34 : 28
  return L.divIcon({
    className: 'geo-sym-cluster',
    html: `<div class="geo-cluster-plain" style="width:${size}px;height:${size}px">${total}</div>`,
    iconSize: [size, size],
    iconAnchor: [size / 2, size / 2],
  })
}

function addMarkers(fit = true) {
  if (!map) return
  clearMarkers()

  const visiblePoints = mapPoints.value.filter((p) => {
    if (hiddenGroups.value.has(pointGroupKey(p))) return false
    // 类别显隐：图例点选隐藏的符号类别（按图层隔离）不再渲染
    const layerId = String((p as any)._layerId || '')
    const category = String((p as any)._category || '')
    return !layerId || !category || !hiddenCategories.value.has(categoryKey(layerId, category))
  })
  const useCluster = clusterEnabled(visiblePoints.length)
  const skipLabels = visiblePoints.length > LABEL_SKIP_THRESHOLD || useCluster
  // 象形符号：聚合模式下由聚合图标承载主导符号，不额外限制；非聚合模式超出阈值回落圆点
  const useSymbols = useCluster || visiblePoints.length <= SYMBOL_MARKER_MAX

  // 聚合模式：创建 markerClusterGroup（chunkedLoading 防卡顿；点击聚合点自动缩放展开）
  if (useCluster) {
    clusterGroup = L.markerClusterGroup({
      chunkedLoading: true,
      maxClusterRadius: 60,
      showCoverageOnHover: false,
      zoomToBoundsOnClick: true,
      // 聚合图标沿用子点主导的象形符号（飞机/舰船/基地等），无符号时回落数字聚合圆
      iconCreateFunction: (cluster: any) => buildClusterIcon(cluster),
    }).addTo(map!)
  }

  // ── 按坐标分组，相同坐标的点做螺旋偏移避免重叠 ──
  const coordKey = (lat: number, lng: number) => `${lat.toFixed(6)},${lng.toFixed(6)}`
  const groups = new Map<string, { lat: number; lng: number; points: typeof props.points }>()

  visiblePoints.forEach((p) => {
    const [lat, lng] = transformCoord(p.lng, p.lat)
    const key = coordKey(lat, lng)
    if (!groups.has(key)) {
      groups.set(key, { lat, lng, points: [] })
    }
    groups.get(key)!.points.push(p)
  })

  // 大量标点时跳过螺旋偏移线（减少图层），但仍保留坐标分组用于弹窗计数
  if (spiderLineLayer) { map!.removeLayer(spiderLineLayer) }
  const currentSpiderLineLayer = (skipLabels || useCluster) ? null : L.featureGroup().addTo(map!)
  if (currentSpiderLineLayer) spiderLineLayer = currentSpiderLineLayer

  groups.forEach(({ lat, lng, points: group }) => {
    const n = group.length
    const baseRadius = 0.005 // ~550m 基础偏移半径，确保在地图上肉眼可见

    group.forEach((p, i) => {
      let offsetLat = lat
      let offsetLng = lng

      if (n > 1 && !skipLabels) {
        // 螺旋偏移：角度均匀分布，半径逐圈递增
        const angle = (2 * Math.PI * i) / n + Math.PI / 6
        const r = baseRadius * (1 + i * 0.4)
        offsetLat = lat + r * Math.cos(angle)
        offsetLng = lng + r * Math.sin(angle)

        // 画一根细线连接偏移位置到真实位置
        L.polyline([[offsetLat, offsetLng], [lat, lng]], {
          color: '#999',
          weight: 1.5,
          opacity: 0.5,
          dashArray: '4 3',
        }).addTo(currentSpiderLineLayer!)
      }

      // 同路线使用同一颜色（基于 routeName），不同路线颜色不同
      const color = safeColor((p as any).color, getColorByName(p.routeName || p.name))

      // 象形符号标记：命中符号注册表时用彩色圆底 + SVG 图形（沿用态势页面符号设计），
      // 未命中或点位量超限时回落圆点 circleMarker
      const symbol = useSymbols ? matchPointSymbol(p) : ''
      let pointLayer: L.CircleMarker | L.Marker
      if (symbol) {
        pointLayer = L.marker([offsetLat, offsetLng], {
          icon: L.divIcon({
            className: 'geo-sym-marker',
            html: symbolIconHtml(symbol, color, 22),
            iconSize: [22, 22],
            iconAnchor: [11, 11],
          }),
        })
        // 聚合图标据此统计子点的主导符号与颜色
        ;(pointLayer as any).__symbol = symbol
        ;(pointLayer as any).__color = color
      } else {
        pointLayer = L.circleMarker([offsetLat, offsetLng], {
          radius: safeNumber((p as any).radius, n > 1 ? 6 : 8, 3, 36),
          fillColor: color,
          color: '#fff',
          weight: 2,
          opacity: 1,
          fillOpacity: safeNumber((p as any).fillOpacity, 0.9, 0.05, 1),
        })
      }
      // 聚合模式：标点交给 clusterGroup 管理；否则直接加图
      if (clusterGroup) {
        clusterGroup.addLayer(pointLayer)
      } else {
        pointLayer.addTo(map!)
      }

      // 构建弹窗内容：基础信息 + 动态属性（中文化）
      let tooltip = `<strong>${escapeHtml(p.name)}</strong>`
      const layerName = String((p as any).layerName || '')
      if (layerName) tooltip += `<br/><small>图层: ${escapeHtml(layerName)}</small>`
      tooltip += `<br/>经度: ${p.lng.toFixed(4)}`
      tooltip += `<br/>纬度: ${p.lat.toFixed(4)}`
      if (n > 1) tooltip += `<br/><em>该位置共 ${n} 个点</em>`
      if (p.props) {
        for (const [key, val] of Object.entries(p.props)) {
          if (val !== null && val !== undefined && val !== '') {
            const label = p.propLabels?.[key] || cnLabel(key)
            tooltip += `<br/>${escapeHtml(label)}: ${escapeHtml(val)}`
          }
        }
      }
      tooltip += `<br/><small style="color:#999">${escapeHtml(p.raw)}</small>`

      pointLayer.bindPopup(tooltip)
      pointLayer.on('mouseover', () => { pointLayer.openPopup() })
      pointLayer.on('click', () => { emit('marker-click', { point: p, layerId: (p as any)._layerId }) })
      if (symbol) {
        markers.push(pointLayer as L.Marker)
      } else {
        circleMarkers.push(pointLayer as L.CircleMarker)
      }

      // DOM 标签 marker 在大量标点时跳过（每个 divIcon 创建 DOM 元素，数千个会卡死浏览器）
      if (!skipLabels) {
        const marker = L.marker([offsetLat, offsetLng], {
          icon: L.divIcon({
            className: 'geo-marker-label',
            html: `<span style="color:${color}">${escapeHtml(p.name)}</span>`,
            iconSize: [80, 20],
            iconAnchor: [-10, -25],
          }),
        }).addTo(map!)
        markers.push(marker)
      }
    })
  })

  if (fit && mapPoints.value.length > 0 && !props.viewport && !mapUserInteracted) {
    const bounds = mapPoints.value.map(p => {
      const [lat, lng] = transformCoord(p.lng, p.lat)
      return [lat, lng] as L.LatLngTuple
    }) as L.LatLngBoundsExpression
    map.fitBounds(bounds, { padding: [50, 50], maxZoom: 16 })
  }
}

function clearMarkers() {
  markers.forEach(m => { if (map) map.removeLayer(m) })
  markers = []
  circleMarkers.forEach(m => { if (map) map.removeLayer(m) })
  circleMarkers = []
  // 聚合分组整体移除（内含的 circleMarker 随组清除，无需逐个 removeLayer）
  if (clusterGroup) {
    if (map) map.removeLayer(clusterGroup)
    clusterGroup = null
  }
  if (spiderLineLayer && map) {
    map.removeLayer(spiderLineLayer)
    spiderLineLayer = null
  }
}

// ── AI 路线/区域标注渲染 ──
let arrowMarkers: L.Marker[] = []

/** 计算两点间方位角（度），用于箭头旋转 */
function bearing(lat1: number, lng1: number, lat2: number, lng2: number): number {
  const dLng = (lng2 - lng1) * Math.PI / 180
  const y = Math.sin(dLng) * Math.cos(lat2 * Math.PI / 180)
  const x = Math.cos(lat1 * Math.PI / 180) * Math.sin(lat2 * Math.PI / 180)
    - Math.sin(lat1 * Math.PI / 180) * Math.cos(lat2 * Math.PI / 180) * Math.cos(dLng)
  return (Math.atan2(y, x) * 180 / Math.PI + 360) % 360
}

function addRoutes() {
  if (!map) return
  clearRoutes()
  mapRoutes.value.forEach((route) => {
    if (hiddenGroups.value.has(route.name)) return
    const latlngs = route.points.map(p => {
      const [lat, lng] = transformCoord(p.lng, p.lat)
      return [lat, lng] as L.LatLngTuple
    })
    if (latlngs.length < 2) return
    const routeStyle = route as any
    const color = safeColor(routeStyle.color, getColorByName(route.name))
    const polyline = L.polyline(latlngs, {
      color,
      weight: safeNumber(routeStyle.weight, 4, 1, 16),
      opacity: safeNumber(routeStyle.opacity, 0.85, 0.05, 1),
      dashArray: routeStyle.dashArray === false ? undefined : '10 5',
    }).addTo(map!)
    polyline.bindPopup(`<strong>路线: ${escapeHtml(route.name)}</strong><br/>${route.points.length} 个节点`)
    routeLayers.push(polyline)

    // ── 方向箭头：在连续点对的中点上放置旋转箭头 ──
    for (let i = 0; i < latlngs.length - 1; i++) {
      const [latA, lngA] = latlngs[i]
      const [latB, lngB] = latlngs[i + 1]
      const midLat = (latA + latB) / 2
      const midLng = (lngA + lngB) / 2
      const angle = bearing(latA, lngA, latB, lngB)
      const arrow = L.marker([midLat, midLng], {
        icon: L.divIcon({
          className: 'geo-route-arrow',
          html: `<div style="
            width:0;height:0;
            border-left:6px solid transparent;
            border-right:6px solid transparent;
            border-bottom:12px solid ${color};
            transform:rotate(${angle}deg);
          "></div>`,
          iconSize: [12, 12],
          iconAnchor: [6, 6],
        }),
        interactive: false,
      }).addTo(map!)
      arrowMarkers.push(arrow)
    }
  })
}

function clearRoutes() {
  routeLayers.forEach(l => { if (map) map.removeLayer(l) })
  routeLayers = []
  arrowMarkers.forEach(m => { if (map) map.removeLayer(m) })
  arrowMarkers = []
}

/** 统一刷新可见图层（路线/点/区域/圆形） */
function refreshVisibleLayers() {
  addRoutes()
  addMarkers(false)
  addAreas()
  addCircles()
}

/** 切换某个分组（路线/站/区域）的显示/隐藏，路线与对应点/区域联动 */
function toggleGroup(key: string) {
  const next = new Set(hiddenGroups.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  hiddenGroups.value = next
  refreshVisibleLayers()
}

function showAllGroups() {
  hiddenGroups.value = new Set()
  refreshVisibleLayers()
}

function hideAllGroups() {
  hiddenGroups.value = new Set(mapGroups.value)
  refreshVisibleLayers()
}

/** 切换专题地图某一图层显隐并即时重绘。 */
function toggleLayer(layerId: string) {
  const next = new Set(hiddenLayers.value)
  if (next.has(layerId)) next.delete(layerId)
  else next.add(layerId)
  hiddenLayers.value = next
  refreshVisibleLayers()
}

function showAllLayers() {
  hiddenLayers.value = new Set()
  refreshVisibleLayers()
}

function hideAllLayers() {
  hiddenLayers.value = new Set(layerList.value.map(l => l.id))
  refreshVisibleLayers()
}

function addAreas() {
  if (!map) return
  clearAreas()
  mapAreas.value.forEach((area) => {
    if (hiddenGroups.value.has(area.name)) return
    const latlngs = area.points.map(p => {
      const [lat, lng] = transformCoord(p.lng, p.lat)
      return [lat, lng] as L.LatLngTuple
    })
    if (latlngs.length < 3) return
    const areaStyle = area as any
    const color = safeColor(areaStyle.color, getColorByName(area.name))
    const polygon = L.polygon(latlngs, {
      color,
      weight: safeNumber(areaStyle.weight, 2, 1, 16),
      opacity: safeNumber(areaStyle.opacity, 1, 0.05, 1),
      fillOpacity: safeNumber(areaStyle.fillOpacity, areaStyle._selected ? 0.28 : 0.12, 0.02, 0.9),
      fillColor: color,
    }).addTo(map!)
    polygon.bindPopup(`<strong>区域: ${escapeHtml(area.name)}</strong><br/>${area.points.length} 个顶点`)
    polygon.on('click', () => {
      const a = area as any
      emit('region-select', {
        regionId: a._regionId || area.name,
        name: area.name,
        geometry: toWgs84GeoJSON(polygon.toGeoJSON()),
      })
    })
    areaLayers.push(polygon)
  })
}

function clearAreas() {
  areaLayers.forEach(l => { if (map) map.removeLayer(l) })
  areaLayers = []
}

function addCircles() {
  if (!map) return
  clearCircles()
  mapCircles.value.forEach((c) => {
    if (hiddenGroups.value.has(c.name)) return
    const [lat, lng] = transformCoord(c.center.lng, c.center.lat)
    const radiusMeters = c.radiusKm * 1000
    const circleStyle = c as any
    const color = safeColor(circleStyle.color, getColorByName(c.name))
    const circle = L.circle([lat, lng], {
      radius: radiusMeters,
      color,
      weight: safeNumber(circleStyle.weight, 2, 1, 16),
      opacity: safeNumber(circleStyle.opacity, 1, 0.05, 1),
      fillOpacity: safeNumber(circleStyle.fillOpacity, 0.12, 0.02, 0.9),
      fillColor: color,
    }).addTo(map!)
    // ── 圆形弹窗：完整展示节点信息（经纬度 + 半径 + 全部业务属性 + 坐标原文）──
    let popupHtml = `<strong>${escapeHtml(c.name)}</strong>`
    popupHtml += `<br/>经度: ${c.center.lng.toFixed(4)}`
    popupHtml += `<br/>纬度: ${c.center.lat.toFixed(4)}`
    popupHtml += `<br/>覆盖半径(km): ${c.radiusKm}`
    if (c.props) {
      for (const [key, val] of Object.entries(c.props)) {
        if (val === null || val === undefined || val === '') continue
        const kl = key.toLowerCase()
        if (kl === 'radius_km' || kl === 'radius') continue
        const label = c.propLabels?.[key] || cnLabel(key)
        popupHtml += `<br/>${escapeHtml(label)}: ${escapeHtml(val)}`
      }
    }
    popupHtml += `<br/><small style="color:#999">${c.center.lng.toFixed(4)}, ${c.center.lat.toFixed(4)}</small>`
    circle.bindPopup(popupHtml)
    circleLayers.push(circle)
  })
}

function clearCircles() {
  circleLayers.forEach(l => { if (map) map.removeLayer(l) })
  circleLayers = []
}

watch(() => props.points, () => {
  hiddenGroups.value = new Set()
  if (!map) return
  // compact/嵌入模式下容器尺寸常在挂载后才稳定，标注到达时先强制 leaflet 重测容器，
  // 否则 addMarkers 内的 fitBounds 会用旧像素尺寸算 zoom，导致部分点落在视口外。
  nextTick(() => {
    map!.invalidateSize()
    addMarkers()
  })
}, { deep: true })

watch(() => props.routes, () => {
  hiddenGroups.value = new Set()
  if (map) addRoutes()
}, { deep: true })

watch(() => props.areas, () => {
  if (map) addAreas()
}, { deep: true })

watch(() => props.circles, () => {
  if (map) addCircles()
}, { deep: true })

watch(() => props.layers, () => {
  // 数据刷新会重新生成 layers 数组，这里只清理已不存在的图层显隐/折叠状态，保留用户当前开关选择
  const ids = new Set((props.layers || []).map((layer, idx) => String(layer.id || layer.name || `layer-${idx}`)))
  const kept = new Set([...hiddenLayers.value].filter(id => ids.has(id)))
  if (kept.size !== hiddenLayers.value.size) hiddenLayers.value = kept
  // 同步清理已删图层的类别显隐状态，避免键泄漏影响后续同 id 图层
  const keptCategories = new Set([...hiddenCategories.value].filter(key => ids.has(String(key).split('::')[0])))
  if (keptCategories.size !== hiddenCategories.value.size) hiddenCategories.value = keptCategories
  const nextCollapsed: Record<string, boolean> = {}
  Object.keys(layerLegendCollapsed.value).forEach(id => {
    if (ids.has(id)) nextCollapsed[id] = layerLegendCollapsed.value[id]
  })
  if (Object.keys(nextCollapsed).length !== Object.keys(layerLegendCollapsed.value).length) {
    layerLegendCollapsed.value = nextCollapsed
  }
  if (!map) return
  nextTick(() => {
    map!.invalidateSize()
    addMarkers(props.autoFit && !mapUserInteracted)
    addRoutes()
    addAreas()
    addCircles()
  })
}, { deep: true })

watch(() => props.viewport, () => {
  applyViewport()
}, { deep: true })

onMounted(() => {
  initMap().then(() => {
    // 等布局就绪后重测一次，避免 flex/grid 嵌套下初始容器高度为 0 导致视野/瓦片错位
    nextTick(() => map?.invalidateSize())
  })
})

onUnmounted(() => {
  if (map) {
    map.off('zoomend', updateLayerOpacity)
    map.off('moveend', onViewportChange)
    // 清理绘制控件事件
    map.off(L.Draw.Event.CREATED)
    map.off(L.Draw.Event.EDITED)
    map.off(L.Draw.Event.DELETED)
    if (drawControl) {
      map.removeControl(drawControl)
    }
    clearTileLayers()
    map.remove()
    map = null
  }
})
</script>

<style scoped>
.geo-map-container {
  width: 620px;
  max-width: 100%;
  margin-top: 16px;
  border: 1px solid var(--border-light);
  border-radius: 12px;
  overflow: hidden;
  background: #fff;
}
.geo-map-container.is-compact {
  width: 100%;
  height: 100%;
  margin-top: 0;
  border: none;
  border-radius: 0;
  display: flex;
  flex-direction: column;
}

.geo-map-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border-light);
  background: var(--gray-50);
}

.geo-map-header-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.geo-map-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.geo-map-count {
  font-size: 12px;
  background: var(--primary-50, #eff6ff);
  color: var(--primary-600, #3b82f6);
  padding: 2px 10px;
  border-radius: 12px;
}

.geo-map-drawn-count {
  background: #fef3c7;
  color: #d97706;
}

.geo-map-route-count {
  background: #fee2e2;
  color: #dc2626;
}

.geo-map-area-count {
  background: #dbeafe;
  color: #2563eb;
}

.geo-map-content {
  position: relative;
  height: 420px;
}
.geo-map-container.is-compact .geo-map-content {
  flex: 1;
  height: auto;
}

.geo-route-sidebar {
  position: absolute;
  top: 84px;
  left: 10px;
  z-index: 1000;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  font-size: 12px;
}
.geo-route-sidebar-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  background: #fff;
  border: 1px solid var(--border-light, #e5e7eb);
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
  color: #333;
  cursor: pointer;
  user-select: none;
}
.geo-route-sidebar-toggle:hover {
  background: #f5f5f5;
}
.geo-route-sidebar-icon {
  width: 16px;
  height: 16px;
  flex-shrink: 0;
}
.geo-route-sidebar-body {
  width: 190px;
  max-height: 60vh;
  display: flex;
  flex-direction: column;
  background: rgba(255, 255, 255, 0.97);
  border: 1px solid var(--border-light, #e5e7eb);
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.12);
  overflow: hidden;
  margin-top: 6px;
}
.geo-route-sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 8px;
  border-bottom: 1px solid #f0f0f0;
  background: #fafafa;
}
.geo-route-sidebar-title {
  font-weight: 600;
  color: #303133;
}
.geo-route-sidebar-actions {
  display: flex;
  gap: 8px;
}
.geo-route-sidebar-action {
  color: #409eff;
  cursor: pointer;
  user-select: none;
}
.geo-route-sidebar-action:hover {
  text-decoration: underline;
}
.geo-route-sidebar-list {
  overflow-y: auto;
  padding: 4px 0;
}
.geo-route-sidebar-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  cursor: pointer;
}
.geo-route-sidebar-item:hover {
  background: #f5f7fa;
}
.geo-route-sidebar-item input[type='checkbox'] {
  cursor: pointer;
  flex-shrink: 0;
}
.geo-route-sidebar-color {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
}
.geo-route-sidebar-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #606266;
}

/* ── 专题地图图层与图例面板：每个图层独立卡片 + 独立图例 + 数据库符号 ── */
.geo-layer-panel {
  width: 246px;
}
.geo-layer-list {
  overflow-y: auto;
  padding: 4px 0;
  max-height: calc(100vh - 170px);
}
.geo-layer-card {
  padding: 6px 8px;
  border-bottom: 1px solid #f0f4fa;
}
.geo-layer-card:last-child { border-bottom: none; }
.geo-layer-card.is-hidden-layer { opacity: 0.62; }
.geo-layer-head {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}
.geo-layer-check { display: inline-flex; align-items: center; flex-shrink: 0; }
.geo-layer-check input[type='checkbox'] { cursor: pointer; margin: 0; }
.geo-layer-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
  color: #303133;
  font-size: 12px;
}
.geo-layer-badge {
  flex-shrink: 0;
  font-size: 10px;
  line-height: 1.4;
  padding: 0 4px;
  border-radius: 4px;
  background: #eef4fb;
  color: #5b6b7f;
}
.geo-layer-badge.is-warn { background: #fff3df; color: #b86a00; }
.geo-layer-badge.is-truncate { background: #eef4fb; color: #0c6ca8; }
.geo-layer-db-btn,
.geo-layer-collapse-btn {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 1px solid #dbe7f5;
  border-radius: 5px;
  background: #f7fbff;
  color: #0c6ca8;
  cursor: pointer;
  font-size: 11px;
  line-height: 1;
}
.geo-layer-db-btn:hover,
.geo-layer-collapse-btn:hover {
  background: #e8f3ff;
  border-color: #6cccfc;
}
.geo-layer-legend {
  margin-top: 5px;
  padding: 4px 6px 4px 20px;
  border-left: 2px solid #e8f0fa;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.geo-layer-legend-item {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  font-size: 11.5px;
  color: #5b6b7f;
}
/* 类别图例项可点击切换显隐，悬停给出可交互提示 */
.geo-layer-legend-item.is-category {
  cursor: pointer;
  border-radius: 4px;
  padding: 1px 2px;
  transition: background 0.12s;
}
.geo-layer-legend-item.is-category:hover {
  background: #eef6ff;
}
/* 已隐藏的类别：整体降透明度并加删除线，一眼可辨当前关闭项 */
.geo-layer-legend-item.is-off {
  opacity: 0.42;
  text-decoration: line-through;
}
/* 图例内的象形符号容器：承载彩色圆底 + SVG 图形 */
.geo-legend-symbol {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.geo-legend-symbol :deep(.sit-symbol) {
  width: 16px !important;
  height: 16px !important;
}
.geo-layer-legend-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.geo-layer-legend-count {
  flex-shrink: 0;
  font-size: 10.5px;
  color: #8c9aae;
}
.geo-legend-icon {
  flex-shrink: 0;
  display: inline-block;
  width: 12px;
  height: 10px;
  box-sizing: border-box;
}
.geo-legend-icon.is-point {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  border: 1.5px solid #fff;
  box-shadow: 0 0 0 1px rgba(15, 23, 42, 0.08);
}
.geo-legend-icon.is-route {
  height: 0;
  border-top: 2px dashed currentColor;
  margin-top: 4px;
}
.geo-legend-icon.is-area {
  border: 2px solid currentColor;
  clip-path: polygon(50% 0, 100% 32%, 84% 100%, 16% 100%, 0 32%);
}
.geo-legend-icon.is-circle {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  border: 2px solid currentColor;
}
.geo-layer-legend-more,
.geo-layer-legend-empty {
  font-size: 10.5px;
  color: #8c9aae;
  padding-left: 17px;
}

.geo-point-table {
  border-top: 1px solid var(--border-light);
}

.geo-table-header {
  padding: 10px 16px;
  background: var(--gray-50);
}

.geo-table-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-secondary);
}

.geo-point-table table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.geo-point-table thead th {
  padding: 8px 16px;
  text-align: left;
  font-weight: 500;
  color: var(--text-muted);
  font-size: 12px;
  border-bottom: 1px solid var(--border-light);
  background: #fafbfc;
}

.geo-point-table tbody td {
  padding: 8px 16px;
  border-bottom: 1px solid #f0f0f0;
  color: var(--text-primary);
}

.geo-point-table tbody tr:hover { background: #f8f9fb; }
.geo-point-table tbody tr:last-child td { border-bottom: none; }

.geo-table-truncated {
  padding: 8px 16px;
  font-size: 12px;
  color: var(--text-muted, #999);
  background: #fafbfc;
  border-top: 1px solid #f0f0f0;
}

.point-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 6px;
  vertical-align: middle;
}

.raw-cell {
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-muted);
  font-size: 12px;
}

/* ── leaflet-draw 控件样式覆盖（与项目风格统一） ── */
:deep(.leaflet-draw-toolbar) {
  margin-top: 0 !important;
  border-radius: 8px !important;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1) !important;
}

:deep(.leaflet-draw-toolbar a) {
  background: #fff !important;
  border-bottom: 1px solid #eee !important;
  width: 32px !important;
  height: 32px !important;
  line-height: 32px !important;
}

:deep(.leaflet-draw-toolbar a:hover) {
  background: #f5f5f5 !important;
}

/* ── 所有绘制/编辑按钮统一用内联 SVG（解决 leaflet-draw 精灵图不加载的问题） ── */
:deep(.leaflet-draw-toolbar a) {
  background-repeat: no-repeat !important;
  background-size: 16px 16px !important;
  background-position: center !important;
}

:deep(.leaflet-draw-toolbar .leaflet-draw-draw-polygon) {
  background-image: url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="%23555" stroke-width="2"><polygon points="12,2 22,8.5 22,15.5 12,22 2,15.5 2,8.5"/></svg>') !important;
}

:deep(.leaflet-draw-toolbar .leaflet-draw-draw-circle) {
  background-image: url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="%23555" stroke-width="2"><circle cx="12" cy="12" r="9"/></svg>') !important;
}

:deep(.leaflet-draw-toolbar .leaflet-draw-draw-polyline) {
  background-image: url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="%23555" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="2,20 7,8 13,14 18,4 22,10"/></svg>') !important;
}

:deep(.leaflet-draw-toolbar .leaflet-draw-draw-marker) {
  background-image: url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="%23555" stroke="%23fff" stroke-width="1"><path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5a2.5 2.5 0 010-5 2.5 2.5 0 010 5z"/></svg>') !important;
}

:deep(.leaflet-draw-toolbar .leaflet-draw-edit-edit) {
  background-image: url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="%23555" stroke-width="2"><path d="M11 4H4a2 2 0 00-2 2v14a2 2 0 002 2h14a2 2 0 002-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 013 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>') !important;
}

:deep(.leaflet-draw-toolbar .leaflet-draw-edit-remove) {
  background-image: url('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="%23555" stroke-width="2"><polyline points="3,6 5,6 21,6"/><path d="M19 6v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6m3 0V4a2 2 0 012-2h4a2 2 0 012 2v2"/></svg>') !important;
}

:deep(.leaflet-draw-actions) {
  border-radius: 6px !important;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1) !important;
}

:deep(.leaflet-draw-actions a) {
  background: #fff !important;
  font-size: 12px !important;
  padding: 4px 8px !important;
}

:deep(.leaflet-draw-actions a:hover) {
  background: #f5f5f5 !important;
}

:deep(.leaflet-control-zoom) {
  border: none;
  border-radius: 8px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
}
:deep(.leaflet-control-zoom a) {
  background: #fff;
  border-bottom: 1px solid #eee;
  color: #333;
  width: 32px;
  height: 32px;
  line-height: 32px;
  font-size: 18px;
}
:deep(.leaflet-control-zoom a:hover) { background: #f5f5f5; }
:deep(.leaflet-control-zoom a:first-child) { border-radius: 8px 8px 0 0; }
:deep(.leaflet-control-zoom a:last-child) { border-radius: 0 0 8px 8px; border-bottom: none; }

:deep(.leaflet-popup-content) {
  padding: 12px;
  font-size: 13px;
  min-width: 180px;
}
:deep(.leaflet-popup-content strong) { font-size: 14px; color: #333; }
:deep(.leaflet-popup-tip) { background: #fff; border: 1px solid #e0e0e0; }
:deep(.leaflet-popup-wrapper) {
  border-radius: 8px;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
}

:deep(.geo-marker-label) {
  font-size: 12px;
  font-weight: 500;
  text-shadow: 0 1px 2px rgba(255, 255, 255, 0.9);
  white-space: nowrap;
}

/* ── 绘制/编辑时顶点手柄改为小圆点 ── */
:deep(.leaflet-div-icon.leaflet-editing-icon) {
  border-radius: 50% !important;
  border: 2px solid #fff !important;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.3) !important;
  background: #3b82f6 !important;
  margin-left: -5px !important;
  margin-top: -5px !important;
  width: 10px !important;
  height: 10px !important;
}

:deep(.leaflet-div-icon.leaflet-editing-icon.leaflet-touch-icon) {
  margin-left: -8px !important;
  margin-top: -8px !important;
  width: 16px !important;
  height: 16px !important;
}

/* 中间添加点标记（更小更淡） */
:deep(.leaflet-div-icon.leaflet-editing-icon.leaflet-middle-icon),
:deep(.leaflet-marker-icon.leaflet-div-icon.leaflet-editing-icon[style*="opacity"]) {
  background: #93c5fd !important;
  width: 7px !important;
  height: 7px !important;
  margin-left: -3.5px !important;
  margin-top: -3.5px !important;
}
</style>

<style>
/* ── 可编辑名称 popup 样式（非 scoped，因 Leaflet popup 渲染在组件 DOM 外） ── */
.geo-name-popup {
  min-width: 140px;
}

.geo-name-display {
  display: flex;
  align-items: center;
  gap: 8px;
}

.geo-name-label {
  font-size: 14px;
  color: #333;
  cursor: default;
}

.geo-name-edit-btn {
  background: none;
  border: 1px solid #ddd;
  border-radius: 4px;
  cursor: pointer;
  font-size: 12px;
  padding: 1px 6px;
  color: #888;
  line-height: 1.4;
  flex-shrink: 0;
}

.geo-name-edit-btn:hover {
  color: #3b82f6;
  border-color: #3b82f6;
}

.geo-name-edit-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.geo-name-input {
  width: 100px;
  padding: 3px 6px;
  border: 1px solid #3b82f6;
  border-radius: 4px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
}

.geo-name-save-btn,
.geo-name-cancel-btn {
  padding: 2px 8px;
  border-radius: 4px;
  border: none;
  cursor: pointer;
  font-size: 12px;
  line-height: 1.5;
  flex-shrink: 0;
}

.geo-name-save-btn {
  background: #3b82f6;
  color: #fff;
}

.geo-name-save-btn:hover {
  background: #2563eb;
}

.geo-name-cancel-btn {
  background: #f0f0f0;
  color: #666;
}

.geo-name-cancel-btn:hover {
  background: #e0e0e0;
}

/* ── 专题地图象形符号标记（非 scoped，Leaflet divIcon 渲染在组件 DOM 外）── */
.geo-sym-marker {
  background: transparent;
  border: none;
}
.sit-symbol {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  border: 1.5px solid #fff;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.28);
  box-sizing: border-box;
  overflow: hidden;
}
.sit-symbol > svg {
  width: 78%;
  height: 78%;
  display: block;
}

/* ── 聚合图标：子点主导象形符号 + 数量角标（非 scoped，Leaflet divIcon 渲染在组件 DOM 外）── */
.geo-sym-cluster {
  background: transparent;
  border: none;
}
.geo-cluster-symbol {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.geo-cluster-count {
  position: absolute;
  right: -6px;
  top: -6px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: 8px;
  background: #1e3a8a;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.35);
}
.geo-cluster-plain {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: rgba(37, 99, 235, 0.78);
  border: 2px solid #fff;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.25);
  box-sizing: border-box;
}
</style>
