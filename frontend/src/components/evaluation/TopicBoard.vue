<template>
  <div class="topic-board" :class="`theme-${theme}`" ref="boardRef">
    <div v-if="!blocks.length" class="topic-empty">
      <el-icon :size="44" :color="theme === 'command' ? '#38bdf8' : '#cbd5e1'"><DataAnalysis /></el-icon>
      <p>右侧实时呈现您定制的多板块 BI 可视化分析画布</p>
      <span>{{ readonly ? '此专题暂无可展示的板块' : '添加板块后，可拖动标题栏调整位置，或拖动边角调整大小' }}</span>
    </div>

    <div v-else class="topic-board-split">
      <div class="board-left" :class="{ 'is-half': !!mapBlock }">
        <GridLayout
          v-if="localLayout.length"
          :key="`grid-${gridCols}`"
          v-model:layout="localLayout"
          :col-num="gridCols"
          :row-height="38"
          :margin="[12, 12]"
          :is-draggable="!readonly"
          :is-resizable="!readonly"
          :vertical-compact="true"
          :use-css-transforms="true"
          @layout-updated="onLayoutUpdated"
        >
      <GridItem
        v-for="item in localLayout"
        :key="item.i"
        :x="item.x"
        :y="item.y"
        :w="item.w"
        :h="item.h"
        :i="item.i"
        :min-w="3"
        :min-h="3"
        drag-allow-from=".topic-drag-handle"
        drag-ignore-from=".topic-head-actions, .el-select, button, input"
        @resized="onItemResized(item.i)"
      >
        <div
          v-if="blockById(item.i)"
          class="topic-block"
          :class="[`block-${blockById(item.i).type}`, { 'is-updated': highlightId && String(highlightId) === String(item.i) }]"
          :data-block-id="blockById(item.i).id"
        >
          <div class="topic-block-head topic-drag-handle" :title="readonly ? '' : '按住标题栏可拖拽调整位置'">
            <div class="topic-head-left">
              <span v-if="!readonly" class="drag-dots" aria-hidden="true">⋮⋮</span>
              <span
                class="block-index-badge"
                :title="readonly ? `第 ${blockNoOf(item.i)} 张卡片` : `第 ${blockNoOf(item.i)} 张卡片，可在对话中输入“修改第${blockNoOf(item.i)}个图…”`"
              >{{ blockNoOf(item.i) }}</span>
              <span class="topic-block-title" :title="blockById(item.i).title">{{ blockById(item.i).title }}</span>
              <el-tag
                v-if="blockById(item.i).source"
                size="small"
                :type="blockById(item.i).sql ? 'success' : 'info'"
                effect="plain"
                class="block-source-tag"
              >
                {{ blockById(item.i).source }}
              </el-tag>
              <el-tag
                v-if="blockById(item.i).stale"
                size="small"
                type="warning"
                effect="plain"
                class="block-source-tag"
                :title="blockById(item.i).refreshError || '数据刷新失败，展示上次数据'"
              >
                数据可能过期
              </el-tag>
            </div>
            <div class="topic-head-actions">
              <!-- 交互式筛选：用户要求“按 X 筛选”时出现，切换展示某个取值 -->
              <el-select
                v-if="interactiveFilterOf(blockById(item.i))"
                :model-value="filterSelections[String(item.i)] ?? ''"
                size="small"
                class="block-filter-select"
                :loading="!!filterLoading[String(item.i)]"
                @change="(val: string) => onFilterChange(blockById(item.i), val)"
              >
                <el-option label="全部" value="" />
                <el-option
                  v-for="opt in interactiveFilterOf(blockById(item.i)).options"
                  :key="opt.value"
                  :label="opt.label"
                  :value="opt.value"
                />
              </el-select>
              <!-- 数据表与 SQL 下钻：编辑页与只读分享页均显示，风格与删除按钮一致 -->
              <el-button
                link
                size="small"
                type="primary"
                title="查看数据表与 SQL"
                @click="$emit('open-detail', blockById(item.i))"
              >
                <el-icon>
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                    <ellipse cx="12" cy="5" rx="7.5" ry="3" />
                    <path d="M4.5 5v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3V5" />
                    <path d="M4.5 11v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3v-6" />
                  </svg>
                </el-icon>
              </el-button>
              <el-select
                v-if="canUpdateBlock && canSwitchChart(blockById(item.i))"
                :model-value="blockById(item.i).type"
                size="small"
                style="width: 82px"
                @change="(val: string) => $emit('update', { id: item.i, patch: { type: val } })"
              >
                <el-option v-if="hasMapData(blockById(item.i))" label="地图" value="map" />
                <el-option v-if="hasRadarData(blockById(item.i))" label="雷达图" value="radar" />
                <el-option label="柱状图" value="bar" />
                <el-option label="折线图" value="line" />
                <el-option label="饼图" value="pie" />
                <el-option label="表格" value="table" />
              </el-select>
              <el-button
                v-if="canInspectBlock"
                link
                size="small"
                type="primary"
                title="配置面板 / 查看与编辑 SQL"
                @click="$emit('inspect', blockById(item.i))"
              >
                配置/SQL
              </el-button>
              <el-button
                v-if="!readonly"
                link
                size="small"
                type="danger"
                :icon="Delete"
                title="删除板块"
                @click="$emit('remove', item.i)"
              />
            </div>
          </div>

          <div v-if="blockById(item.i).summary && blockById(item.i).type !== 'summary'" class="block-subtitle">
            {{ blockById(item.i).summary }}
          </div>
          <div v-if="blockById(item.i).hint && blockById(item.i).type !== 'map'" class="block-hint-tip">
            {{ blockById(item.i).hint }}
          </div>

          <div class="topic-block-body">
            <!-- 多 KPI 指标卡组 -->
            <div v-if="blockById(item.i).type === 'kpi_group'" class="block-kpi-grid">
              <div v-for="(k, ki) in blockById(item.i).kpis || []" :key="ki" class="kpi-tile" :class="k.status || 'info'">
                <div class="kpi-label">{{ k.label }}</div>
                <div class="kpi-value">{{ k.value }}<small v-if="k.unit"> {{ k.unit }}</small></div>
                <div v-if="k.delta" class="kpi-delta">{{ k.delta }}</div>
              </div>
            </div>

            <!-- 单指标卡 -->
            <div v-else-if="blockById(item.i).type === 'metric'" class="block-metric">
              <div class="metric-value">{{ blockById(item.i).value }}<small v-if="blockById(item.i).unit"> {{ blockById(item.i).unit }}</small></div>
              <div v-if="blockById(item.i).extra" class="metric-extra">{{ blockById(item.i).extra }}</div>
            </div>

            <!-- 表格 -->
            <div v-else-if="blockById(item.i).type === 'table'" class="block-table-wrap">
              <el-table :data="blockById(item.i).rows || []" size="small" border stripe height="100%">
                <el-table-column
                  v-for="col in resolveColumns(blockById(item.i))"
                  :key="col"
                  :prop="col"
                  :label="col"
                  min-width="100"
                  show-overflow-tooltip
                />
              </el-table>
            </div>

            <!-- ECharts 图表（柱 / 折线 / 饼 / 雷达 / 仪表盘） -->
            <div
              v-else-if="['bar', 'line', 'pie', 'radar', 'gauge'].includes(blockById(item.i).type)"
              class="block-chart"
              :ref="el => setChartRef(item.i, el)"
            ></div>

            <!-- 地理态势地图 -->
            <div v-else-if="blockById(item.i).type === 'map'" class="block-map">
              <GeoMap
                v-if="hasMapData(blockById(item.i))"
                :points="blockById(item.i).geoPoints || []"
                :routes="blockById(item.i).routes || []"
                :areas="blockById(item.i).areas || []"
                :circles="normalizeCircles(blockById(item.i).circles)"
              />
              <div v-else class="map-hint">{{ blockById(item.i).hint || '暂无地理数据' }}</div>
            </div>

            <!-- 研判摘要 -->
            <div v-else-if="blockById(item.i).type === 'summary'" class="block-summary-card">
              {{ blockById(item.i).text }}
            </div>
            <div v-else class="block-text">{{ blockById(item.i).text }}</div>
          </div>
          <div
            v-if="blockById(item.i).type !== 'map' && blockById(item.i).truncated"
            class="map-truncate-tip"
          >
            已展示前 {{ blockById(item.i).rowCount ?? (blockById(item.i).rows || []).length }} 条，
            数据已截断{{ blockById(item.i).truncatedReason ? `（${blockById(item.i).truncatedReason}）` : '' }}
          </div>
        </div>
      </GridItem>
        </GridLayout>
      </div>

      <!-- 右侧固定半屏地图卡片：不参与拖拽布局，后续地图提问只叠加图层 -->
      <div v-if="mapBlock" class="board-right">
        <div
          class="topic-block block-map topic-map-fixed"
          :class="{ 'is-updated': highlightId && String(highlightId) === String(mapBlock.id) }"
          :data-block-id="mapBlock.id"
        >
          <div class="topic-block-head">
            <div class="topic-head-left">
              <span
                class="block-index-badge"
                :title="readonly ? `第 ${blockNoOf(mapBlock.id)} 张卡片` : `第 ${blockNoOf(mapBlock.id)} 张卡片，可在对话中输入“修改第${blockNoOf(mapBlock.id)}个图…”`"
              >{{ blockNoOf(mapBlock.id) }}</span>
              <span class="topic-block-title" :title="mapBlock.title">{{ mapBlock.title }}</span>
              <el-tag
                v-if="(mapBlock.layers || []).length > 1"
                size="small"
                type="success"
                effect="plain"
                class="block-source-tag"
              >
                {{ mapBlock.layers.length }} 个图层
              </el-tag>
              <el-tag
                v-if="mapBlock.source"
                size="small"
                :type="mapBlock.sql ? 'success' : 'info'"
                effect="plain"
                class="block-source-tag"
              >
                {{ mapBlock.source }}
              </el-tag>
              <el-tag
                v-if="mapBlock.stale"
                size="small"
                type="warning"
                effect="plain"
                class="block-source-tag"
                :title="mapBlock.refreshError || '数据刷新失败，展示上次数据'"
              >
                数据可能过期
              </el-tag>
            </div>
            <div class="topic-head-actions">
              <!-- 地图卡片交互式筛选 -->
              <el-select
                v-if="interactiveFilterOf(mapBlock)"
                :model-value="filterSelections[String(mapBlock.id)] ?? ''"
                size="small"
                class="block-filter-select"
                :loading="!!filterLoading[String(mapBlock.id)]"
                @change="(val: string) => onFilterChange(mapBlock, val)"
              >
                <el-option label="全部" value="" />
                <el-option
                  v-for="opt in interactiveFilterOf(mapBlock).options"
                  :key="opt.value"
                  :label="opt.label"
                  :value="opt.value"
                />
              </el-select>
              <el-button
                link
                size="small"
                type="primary"
                title="查看数据表与 SQL"
                @click="$emit('open-detail', mapBlock)"
              >
                <el-icon>
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                    <ellipse cx="12" cy="5" rx="7.5" ry="3" />
                    <path d="M4.5 5v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3V5" />
                    <path d="M4.5 11v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3v-6" />
                  </svg>
                </el-icon>
              </el-button>
              <el-button
                v-if="canInspectBlock"
                link
                size="small"
                type="primary"
                title="配置面板 / 查看与编辑 SQL"
                @click="$emit('inspect', mapBlock)"
              >
                配置/SQL
              </el-button>
              <el-button
                v-if="!readonly"
                link
                size="small"
                type="danger"
                :icon="Delete"
                title="删除板块"
                @click="$emit('remove', mapBlock.id)"
              />
            </div>
          </div>

          <div class="topic-block-body">
            <div class="block-map">
              <GeoMap
                v-if="hasMapData(mapBlock)"
                :points="mapBlock.geoPoints || []"
                :routes="mapBlock.routes || []"
                :areas="mapBlock.areas || []"
                :circles="normalizeCircles(mapBlock.circles)"
                :layers="mapLayers"
                :density="mapDensity"
              />
              <div v-else class="map-hint">{{ mapBlock.hint || '暂无地理数据' }}</div>
            </div>
            <div v-if="mapBlock.truncated" class="map-truncate-tip">
              已展示前 {{ mapBlock.rowCount || (mapBlock.geoPoints || []).length }} 条点位，
              数据已截断{{ mapBlock.truncatedReason ? `（${mapBlock.truncatedReason}）` : '' }}
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, getCurrentInstance, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { GridLayout, GridItem } from 'grid-layout-plus'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, PieChart, LineChart, RadarChart, GaugeChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  RadarComponent
} from 'echarts/components'
import * as echarts from 'echarts/core'
import { DataAnalysis, Delete } from '@element-plus/icons-vue'
import GeoMap from '@/components/GeoMap.vue'

use([
  CanvasRenderer,
  BarChart,
  PieChart,
  LineChart,
  RadarChart,
  GaugeChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  RadarComponent
])

const props = withDefaults(defineProps<{
  blocks: any[]
  readonly?: boolean
  theme?: 'light' | 'command' | 'slate'
  /** 本轮被原地更新的卡片 id，用于短暂高亮提示 */
  highlightId?: string
}>(), {
  readonly: false,
  theme: 'light',
  highlightId: ''
})

const emit = defineEmits<{
  (e: 'remove', id: string): void
  (e: 'update', payload: { id: string; patch: Record<string, any> }): void
  (e: 'inspect', block: any): void
  (e: 'open-detail', block: any): void
  (e: 'layout-change', layout: Array<{ i: string; x: number; y: number; w: number; h: number }>): void
  /** 交互式筛选切换（行不含筛选列时）：由父组件调后端按新取值重查 */
  (e: 'filter-change', payload: { blockId: string; field: string; value: string }): void
}>()
const boardListeners = getCurrentInstance()?.vnode.props
const canUpdateBlock = !!boardListeners?.onUpdate
const canInspectBlock = !!boardListeners?.onInspect

const boardRef = ref<HTMLElement | null>(null)
const chartInstances = new Map<string, echarts.ECharts>()
const chartEls = new Map<string, HTMLElement>()
let resizeObserver: ResizeObserver | null = null

const isDark = computed(() => props.theme === 'command')
const PALETTE = computed(() =>
  isDark.value
    ? ['#38bdf8', '#34d399', '#fbbf24', '#f87171', '#a78bfa', '#22d3ee']
    : ['#2563eb', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#06b6d4']
)

// ── 交互式筛选：卡片右上角切换展示某个取值 ──
// blockId -> 当前筛选值（'' = 全部）；localFilter 时前端本地过滤，否则通知父组件重查
const filterSelections = ref<Record<string, string>>({})
const filterLoading = ref<Record<string, boolean>>({})

function interactiveFilterOf(block: any): any | null {
  const filter = block?.querySpec?.interactiveFilter
  if (!filter || !Array.isArray(filter.options) || filter.options.length < 2) return null
  return filter
}

/** 按卡片当前筛选值本地过滤行/点位/轨迹/圈层（仅行数据含筛选列时） */
function applyInteractiveFilter(block: any): any {
  const filter = interactiveFilterOf(block)
  if (!filter) return block
  const selected = filterSelections.value[String(block.id)] ?? ''
  if (!filter.localFilter || !selected) return block
  const field = String(filter.field || '')
  if (!field) return block
  const match = (item: any) => item && String(item[field] ?? '').trim() === selected
  const filterList = (list: any) => (Array.isArray(list) ? list.filter(match) : list)
  const filtered: any = { ...block, rows: filterList(block.rows) }
  filtered.geoPoints = filterList(block.geoPoints)
  filtered.circles = filterList(block.circles)
  filtered.areas = filterList(block.areas)
  if (Array.isArray(block.routes)) {
    filtered.routes = block.routes.filter((r: any) => {
      if (match(r)) return true
      // 轨迹项未携带筛选列时按点位匹配；结构与点位都无该字段时保留，避免误隐藏
      const pts = Array.isArray(r?.points) ? r.points : (Array.isArray(r) ? r : [])
      if (!pts.length) return true
      return pts.some((p: any) => p && typeof p === 'object' && field in p && match(p))
    })
  }
  return filtered
}

const displayBlocks = computed(() => (props.blocks || []).map(b => applyInteractiveFilter(b)))

function onFilterChange(block: any, value: string) {
  if (!block) return
  const filter = interactiveFilterOf(block)
  if (!filter) return
  filterSelections.value[String(block.id)] = value
  if (filter.localFilter || !value) {
    // 本地过滤或恢复“全部”：视图随 displayBlocks 重算
    return
  }
  // 行不含筛选列：通知父组件按新取值调后端重查
  filterLoading.value[String(block.id)] = true
  emit('filter-change', { blockId: String(block.id), field: String(filter.field || ''), value })
}

const blockMap = computed(() => {
  const m = new Map<string, any>()
  for (const b of displayBlocks.value) m.set(b.id, b)
  return m
})

function blockById(id: string | number) {
  return blockMap.value.get(String(id))
}

// ── 地图卡片：固定在右侧半屏，不参与拖拽布局 ──
const mapBlock = computed(() => displayBlocks.value.find((b: any) => b && b.type === 'map') || null)
// 业务编号与后端会话卡片目录同源：按 props.blocks 顺序（含地图卡片）从 1 连续编号，
// 拖动布局只改变视觉位置，不改变编号
const blockNoById = computed<Record<string, number>>(() => {
  const mapping: Record<string, number> = {}
  ;(props.blocks || []).forEach((b: any, idx: number) => {
    if (b?.id !== undefined && b?.id !== null) mapping[String(b.id)] = idx + 1
  })
  return mapping
})

function blockNoOf(id: string | number): number {
  return blockNoById.value[String(id)] || 0
}

const gridCols = computed(() => (mapBlock.value ? 6 : 12))

const mapLayers = computed(() => {
  const b = mapBlock.value
  if (!b || !Array.isArray(b.layers) || !b.layers.length) return []
  return b.layers.map((layer: any, idx: number) => ({
    id: String(layer?.id || `layer-${idx}`),
    name: String(layer?.name || layer?.title || `图层${idx + 1}`),
    color: layer?.color || '',
    points: layer?.geoPoints || [],
    routes: layer?.routes || [],
    areas: layer?.areas || [],
    circles: normalizeCircles(layer?.circles),
  }))
})

/** 按点位数量与坐标重合度启用聚合，避免大量重复坐标叠在一起 */
const mapDensity = computed(() => {
  const pts = mapBlock.value?.geoPoints || []
  if (!pts.length) return 'normal'
  const unique = new Set(pts.map((p: any) => `${Number(p.lat).toFixed(4)},${Number(p.lng).toFixed(4)}`)).size
  if (pts.length > 120 || (pts.length > 30 && unique < pts.length / 3)) return 'cluster'
  return 'normal'
})

interface LayoutItem {
  i: string
  x: number
  y: number
  w: number
  h: number
}

const localLayout = ref<LayoutItem[]>([])

function computeLayoutFromBlocks(blocks: any[], cols: number): LayoutItem[] {
  let curX = 0
  let curY = 0
  let rowMaxH = 0
  // 地图卡片固定在右侧半屏，不进入左侧网格布局
  const normalBlocks = (blocks || []).filter(b => b && b.type !== 'map')
  return normalBlocks.map(b => {
    if (b.layout && typeof b.layout.x === 'number' && typeof b.layout.y === 'number') {
      let w = Math.max(3, Math.min(cols, Number(b.layout.w || cols)))
      let x = Number(b.layout.x)
      if (cols === 6) {
        // 旧 12 栅格布局迁移到左侧半屏：整行卡片归一为 6 宽，位于右半屏的卡片迁回左侧
        if (w >= 6) {
          w = 6
          x = 0
        } else if (x >= 6) {
          x = 0
        }
        x = Math.min(x, Math.max(0, cols - w))
      } else {
        x = Math.max(0, Math.min(cols - w, x))
      }
      return {
        i: String(b.id),
        x,
        y: Math.max(0, Number(b.layout.y)),
        w,
        h: Math.max(3, Math.min(16, Number(b.layout.h || 8)))
      }
    }
    // 明细表格默认占满左侧列宽：5~6 列在窄宽度下会被截断
    const wide = (b.span || 1) >= 2 || ['kpi_group', 'map', 'summary', 'table'].includes(b.type)
    const w = cols === 6 ? 6 : (wide ? 12 : 6)
    const h = b.type === 'kpi_group' || b.type === 'summary' ? 4 : (b.type === 'table' ? 10 : 8)
    if (curX + w > cols) {
      curX = 0
      curY += rowMaxH
      rowMaxH = 0
    }
    const item = { i: String(b.id), x: curX, y: curY, w, h }
    curX += w
    rowMaxH = Math.max(rowMaxH, h)
    if (curX >= cols) {
      curX = 0
      curY += rowMaxH
      rowMaxH = 0
    }
    return item
  })
}

function layoutSignature(items: LayoutItem[]): string {
  return items.map(it => `${it.i}:${it.x},${it.y},${it.w},${it.h}`).join('|')
}

let lastEmittedSig = ''

watch(
  () => computeLayoutFromBlocks(props.blocks, gridCols.value),
  (next) => {
    const nextSig = layoutSignature(next)
    if (nextSig !== layoutSignature(localLayout.value)) {
      lastEmittedSig = nextSig
      localLayout.value = next
    }
  },
  { immediate: true }
)

function onLayoutUpdated(newLayout: any[]) {
  if (props.readonly) return
  const normalized: LayoutItem[] = newLayout.map(l => ({
    i: String(l.i),
    x: Number(l.x),
    y: Number(l.y),
    w: Number(l.w),
    h: Number(l.h)
  }))
  const sig = layoutSignature(normalized)
  if (sig === lastEmittedSig) return
  lastEmittedSig = sig
  emit('layout-change', normalized)
  nextTick(() => {
    chartInstances.forEach(inst => inst.resize())
  })
}

function onItemResized(id: string | number) {
  nextTick(() => {
    chartInstances.get(String(id))?.resize()
  })
}

function hasMapData(block: any): boolean {
  return !!(block?.geoPoints?.length || block?.routes?.length || block?.areas?.length || block?.circles?.length)
}

function normalizeCircles(circles: any): any[] {
  if (!Array.isArray(circles)) return []
  return circles
    .map(c => {
      if (!c) return null
      const center = c.center && typeof c.center.lng === 'number'
        ? c.center
        : (typeof c.lng === 'number' && typeof c.lat === 'number' ? { lng: c.lng, lat: c.lat } : null)
      if (!center) return null
      return {
        ...c,
        center,
        radiusKm: Number(c.radiusKm ?? c.radius_km ?? (c.radius ? c.radius / 1000 : 100))
      }
    })
    .filter(Boolean)
}

// 判断单个值是否可作为数值参与雷达维度
function isNumericValue(v: any): boolean {
  if (v === null || v === undefined || v === '') return false
  return !isNaN(Number(v))
}

// 从 rows 现场推导雷达数据（数值列=维度，每行=一个系列），与后端 build_radar_data 同一套映射规则；
// 后端已下发 indicators/series 时优先使用后端结构
function radarDataFromRows(block: any): { indicators: any[]; series: any[] } {
  const rows = Array.isArray(block?.rows) ? block.rows : []
  if (!rows.length || typeof rows[0] !== 'object') return { indicators: [], series: [] }
  const cols = resolveColumns(block)
  if (cols.length < 2 || rows.length > 8) return { indicators: [], series: [] }
  const config = block?.config || {}
  const xField = config.xField && cols.includes(config.xField) ? config.xField : cols[0]
  const dimCols = cols.filter((c: string) => {
    if (c === xField) return false
    const vals = rows.map((r: any) => r[c]).filter((v: any) => v !== null && v !== undefined && v !== '')
    return vals.length > 0 && vals.every((v: any) => isNumericValue(v))
  })
  if (dimCols.length < 2) return { indicators: [], series: [] }
  const indicators = dimCols.map((c: string) => ({ name: c }))
  const series = rows.map((r: any, idx: number) => ({
    name: String(r[xField] ?? `系列${idx + 1}`),
    values: dimCols.map((c: string) => Number(r[c]) || 0)
  }))
  return { indicators, series }
}

function hasRadarData(block: any): boolean {
  if (block?.indicators?.length && block?.series?.length) return true
  // 兜底：无后端雷达结构时，rows 含 ≥2 个数值列即可切雷达（支持柱状图板块手动切雷达）
  return radarDataFromRows(block).indicators.length >= 2
}

function canSwitchChart(block: any): boolean {
  return Array.isArray(block?.rows) && block.rows.length > 0 && !['kpi_group', 'summary', 'metric'].includes(block.type)
}

function resolveColumns(block: any): string[] {
  if (Array.isArray(block?.columns) && block.columns.length) return block.columns
  if (Array.isArray(block?.rows) && block.rows.length) return Object.keys(block.rows[0])
  return []
}

function setChartRef(id: string | number, el: any) {
  const key = String(id)
  if (!el) {
    chartInstances.get(key)?.dispose()
    chartInstances.delete(key)
    chartEls.delete(key)
    return
  }
  chartEls.set(key, el)
  const block = blockById(key)
  if (!block) return
  const option = buildChartOption(block)
  if (!option) return
  let instance = chartInstances.get(key)
  if (!instance || instance.getDom() !== el) {
    instance?.dispose()
    instance = echarts.init(el)
    chartInstances.set(key, instance)
  }
  instance.setOption(option, true)
  instance.resize()
}

function buildChartOption(block: any): any {
  const rows = block.rows || []
  const config = block.config || {}
  const unit = config.unit || block.unit || ''
  const textColor = isDark.value ? '#cbd5e1' : '#374151'
  const splitColor = isDark.value ? 'rgba(148, 163, 184, 0.16)' : '#e5e7eb'

  if (block.type === 'gauge') {
    const val = Number(block.value ?? rows[0]?.[config.yField] ?? 0)
    return {
      series: [{
        type: 'gauge',
        min: 0,
        max: 100,
        progress: { show: true, width: 12 },
        axisLine: { lineStyle: { width: 12 } },
        detail: { valueAnimation: true, formatter: `{value}${unit}`, fontSize: 20, color: isDark.value ? '#38bdf8' : '#1d4ed8' },
        // 完整标题交给图表渲染与卡片标题 tooltip 展示，不再硬截断为 12 个字符
        data: [{ value: val, name: block.title || '' }]
      }]
    }
  }

  if (block.type === 'radar') {
    // 优先使用后端下发的 indicators/series；缺失时从 rows 现场推导（手动切换雷达的场景）
    const derived = radarDataFromRows(block)
    const indicators = block.indicators?.length ? block.indicators : derived.indicators
    const seriesData = block.series?.length ? block.series : derived.series
    if (!indicators.length || !seriesData.length) return null
    // 为缺少 max 的雷达维度按各系列最大值补齐上限，避免多量纲下图形坍缩
    const radarIndicators = indicators.map((ind: any, idx: number) => {
      const maxVal = Math.max(0, ...seriesData.map((s: any) => Number(((s.values || s.value) || [])[idx]) || 0))
      return { ...ind, max: ind.max ?? (maxVal > 0 ? Math.ceil(maxVal * 1.15) : undefined) }
    })
    return {
      color: isDark.value ? ['#f87171', '#38bdf8', '#34d399'] : ['#dc2626', '#2563eb', '#10b981'],
      tooltip: { trigger: 'item' },
      legend: { bottom: 0, textStyle: { color: textColor } },
      radar: {
        // 雷达图维度定义，使用前面解析出的指标数组（后端 indicators 或按结果行推导）
        indicator: radarIndicators,
        radius: '60%',
        center: ['50%', '45%'],
        axisName: { color: textColor, fontSize: 11.5 },
        splitLine: { lineStyle: { color: splitColor } },
        splitArea: { areaStyle: { color: isDark.value ? ['rgba(15,23,42,0.4)', 'rgba(30,41,59,0.4)'] : ['rgba(248,250,252,0.5)', '#fff'] } }
      },
      series: [{
        type: 'radar',
        data: seriesData.map((s: any, idx: number) => ({
          name: s.name,
          value: s.values || s.value || [],
          areaStyle: { opacity: idx === 0 ? 0.24 : 0.15 }
        }))
      }]
    }
  }

  if (!rows.length) return null
  const cols = resolveColumns(block)
  const xField = config.xField && cols.includes(config.xField) ? config.xField : cols[0]
  const yFields: string[] = Array.isArray(config.yFields) && config.yFields.length
    ? config.yFields.filter((f: string) => cols.includes(f))
    : [config.yField && cols.includes(config.yField) ? config.yField : (cols[1] || cols[0])]

  if (block.type === 'pie') {
    const yField = yFields[0]
    return {
      color: PALETTE.value,
      tooltip: { trigger: 'item', formatter: `{b}: {c}${unit} ({d}%)` },
      legend: { bottom: 0, type: 'scroll', textStyle: { color: textColor } },
      series: [{
        type: 'pie',
        radius: ['40%', '68%'],
        center: ['50%', '43%'],
        // 标签放不下时由 ECharts 自身省略，完整名称通过 tooltip 展示
        label: { color: textColor, overflow: 'truncate', width: 96 },
        itemStyle: { borderRadius: 6, borderColor: isDark.value ? '#0f172a' : '#fff', borderWidth: 2 },
        data: rows.map((r: any) => ({ name: String(r[xField] ?? ''), value: Number(r[yField] ?? 0) }))
      }]
    }
  }

  const chartType = block.type === 'line' ? 'line' : 'bar'
  const xData = rows.map((r: any) => String(r[xField] ?? ''))
  return {
    color: PALETTE.value,
    tooltip: { trigger: 'axis' },
    legend: yFields.length > 1 ? { bottom: 0, type: 'scroll', textStyle: { color: textColor } } : undefined,
    grid: { left: 42, right: 16, top: 20, bottom: yFields.length > 1 ? 42 : 30, containLabel: true },
    xAxis: {
      type: 'category',
      data: xData,
      axisLabel: {
        // 12 个分类以内全部显示，避免 ECharts 隔一个显示一个标签
        interval: xData.length <= 12 ? 0 : 'auto',
        rotate: xData.length > 5 ? 22 : 0,
        fontSize: 11,
        color: textColor,
      },
      axisLine: { lineStyle: { color: splitColor } }
    },
    yAxis: {
      type: 'value',
      axisLabel: {
        color: textColor,
        fontSize: 11,
        // 百分比口径指标在纵轴刻度后追加百分号，避免被误读为绝对数量
        formatter: unit === '%' ? '{value}%' : undefined
      },
      splitLine: { lineStyle: { color: splitColor } }
    },
    series: yFields.map(yf => ({
      name: yf,
      type: chartType,
      data: rows.map((r: any) => Number(r[yf] ?? 0)),
      barMaxWidth: 32,
      smooth: chartType === 'line',
      areaStyle: chartType === 'line' ? { opacity: 0.16 } : undefined,
      itemStyle: chartType === 'bar' ? { borderRadius: [4, 4, 0, 0] } : undefined
    }))
  }
}

const renderAll = () => {
  nextTick(() => {
    const activeIds = new Set(props.blocks.map(b => String(b.id)))
    for (const [id, inst] of chartInstances.entries()) {
      if (!activeIds.has(id)) {
        inst.dispose()
        chartInstances.delete(id)
      }
    }
    props.blocks.forEach(block => {
      if (!['bar', 'line', 'pie', 'radar', 'gauge'].includes(block.type)) return
      const el = chartEls.get(String(block.id))
      if (el) setChartRef(block.id, el)
    })
  })
}

onMounted(() => {
  renderAll()
  if (typeof ResizeObserver !== 'undefined' && boardRef.value) {
    resizeObserver = new ResizeObserver(() => {
      chartInstances.forEach(inst => inst.resize())
    })
    resizeObserver.observe(boardRef.value)
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  chartInstances.forEach(inst => inst.dispose())
  chartInstances.clear()
})

watch([() => props.blocks, () => props.theme], () => {
  // 板块被父组件更新（含筛选重查返回）后清除筛选 loading 态并重绘
  filterLoading.value = {}
  renderAll()
}, { deep: true })
// 筛选切换后本地过滤数据变化，重绘受影响图表
watch(filterSelections, () => nextTick(renderAll), { deep: true })
</script>

<style scoped>
.topic-board {
  min-width: 0;
  max-width: 100%;
  height: 100%;
  overflow: hidden;
  border-radius: 12px;
  padding: 6px;
  transition: background 0.25s;
}
.topic-board-split {
  display: flex;
  width: 100%;
  height: 100%;
  min-height: 0;
}
.board-left {
  flex: 1 1 auto;
  min-width: 0;
  height: 100%;
  overflow-y: auto;
  overflow-x: hidden;
}
.board-left.is-half {
  flex: 0 0 50%;
  max-width: 50%;
}
.board-right {
  flex: 0 0 50%;
  max-width: 50%;
  height: 100%;
  min-width: 0;
  padding-left: 6px;
  box-sizing: border-box;
}
.topic-map-fixed {
  height: 100%;
}
.topic-map-fixed :deep(.geo-map-container) {
  height: 100%;
  display: flex;
  flex-direction: column;
  border: none;
  border-radius: 0;
}
.topic-map-fixed :deep(.geo-map-content) {
  flex: 1;
  min-height: 0;
  height: auto;
}
.topic-map-fixed :deep(.geo-map-header) {
  padding: 8px 12px;
}
.topic-map-fixed :deep(.geo-point-table) {
  flex-shrink: 0;
  max-height: 30%;
  overflow: auto;
}
.map-truncate-tip {
  margin-top: 6px;
  font-size: 11.5px;
  color: #b45309;
  background: #fffbeb;
  border: 1px solid #fde68a;
  border-radius: 6px;
  padding: 4px 8px;
  flex-shrink: 0;
}
.topic-board.theme-light {
  background: #f8fafc;
}
.topic-board.theme-slate {
  background: linear-gradient(180deg, #eef2f6, #e2e8f0);
}
.topic-board.theme-command {
  background: radial-gradient(circle at top left, #0f2544, #071326 68%);
  color: #e2e8f0;
}
.topic-empty {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #94a3b8;
  text-align: center;
  padding: 30px;
}
.topic-empty p { margin: 0; font-size: 15px; font-weight: 600; color: #475569; }
.theme-command .topic-empty p { color: #e2e8f0; }
.topic-empty span { font-size: 12.5px; color: #94a3b8; max-width: 480px; line-height: 1.6; }

/* 原地更新卡片的高亮反馈：短暂描边并淡出，不影响卡片尺寸与布局 */
.topic-block.is-updated {
  animation: topic-updated-flash 1.8s ease-out;
}
@keyframes topic-updated-flash {
  0% { box-shadow: 0 0 0 3px rgba(139, 92, 246, 0.7); }
  60% { box-shadow: 0 0 0 3px rgba(139, 92, 246, 0.35); }
  100% { box-shadow: 0 0 0 0 rgba(139, 92, 246, 0); }
}

.topic-block {
  height: 100%;
  width: 100%;
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #fff;
  padding: 10px 12px;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.05);
  overflow: hidden;
}
.theme-command .topic-block {
  background: rgba(15, 23, 42, 0.88);
  border-color: rgba(56, 189, 248, 0.35);
  box-shadow: 0 0 18px rgba(14, 165, 233, 0.14);
}
.topic-block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  flex-shrink: 0;
  cursor: move;
  user-select: none;
}
.topic-head-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
}
.drag-dots {
  color: #94a3b8;
  font-size: 13px;
  letter-spacing: -2px;
  flex-shrink: 0;
}
.block-index-badge {
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: #eff6ff;
  color: #2563eb;
  font-size: 11px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.theme-command .block-index-badge {
  background: rgba(56, 189, 248, 0.2);
  color: #38bdf8;
}
.topic-block-title {
  font-size: 13px;
  font-weight: 600;
  color: #111827;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.theme-command .topic-block-title { color: #f1f5f9; }
.block-source-tag { font-size: 10.5px; flex-shrink: 0; }
.topic-head-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.block-subtitle {
  font-size: 11.5px;
  color: #64748b;
  margin-bottom: 6px;
  flex-shrink: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.theme-command .block-subtitle { color: #94a3b8; }
.topic-block-body {
  flex: 1;
  min-height: 0;
  width: 100%;
  display: flex;
  flex-direction: column;
}
.block-kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
  gap: 10px;
  height: 100%;
  align-items: stretch;
}
.kpi-tile {
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-left: 3.5px solid #3b82f6;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
.kpi-tile.good { border-left-color: #10b981; background: #f0fdf4; }
.kpi-tile.warn { border-left-color: #f59e0b; background: #fffbeb; }
.theme-command .kpi-tile {
  background: rgba(30, 41, 59, 0.72);
  border-color: rgba(56, 189, 248, 0.25);
}
.kpi-label { font-size: 11.5px; color: #64748b; }
.theme-command .kpi-label { color: #94a3b8; }
.kpi-value { margin-top: 4px; font-size: 22px; font-weight: 700; color: #0f172a; line-height: 1.1; }
.theme-command .kpi-value { color: #38bdf8; }
.kpi-value small { font-size: 12px; font-weight: 500; color: #64748b; }
.kpi-delta { margin-top: 4px; font-size: 11px; color: #475569; }
.theme-command .kpi-delta { color: #cbd5e1; }
.block-metric { display: flex; flex-direction: column; justify-content: center; gap: 4px; flex: 1; }
.metric-value { font-size: 30px; font-weight: 700; color: #1d4ed8; line-height: 1; }
.theme-command .metric-value { color: #38bdf8; }
.metric-value small { font-size: 13px; font-weight: 500; color: #6b7280; }
.metric-extra { font-size: 12px; color: #6b7280; }
.block-filter-select {
  width: 96px;
}
.block-hint-tip {
  margin: 4px 0 2px;
  padding: 4px 8px;
  border-radius: 6px;
  font-size: 11.5px;
  line-height: 1.5;
  color: #b45309;
  background: #fffbeb;
  border: 1px solid #fde68a;
}
.theme-command .block-hint-tip {
  color: #fcd34d;
  background: rgba(120, 53, 15, 0.25);
  border-color: rgba(251, 191, 36, 0.35);
}
.block-table-wrap { flex: 1; min-height: 0; width: 100%; }
.block-chart { flex: 1; min-height: 140px; width: 100%; }
.block-map { flex: 1; min-height: 180px; width: 100%; border-radius: 8px; overflow: hidden; border: 1px solid #e2e8f0; }
.map-hint { height: 100%; display: flex; align-items: center; justify-content: center; color: #94a3b8; font-size: 12px; }
.block-summary-card {
  flex: 1;
  overflow-y: auto;
  padding: 10px 12px;
  border-radius: 8px;
  background: linear-gradient(135deg, #f5f3ff, #eff6ff);
  border: 1px solid #ddd6fe;
  font-size: 12.5px;
  line-height: 1.75;
  color: #1e293b;
  white-space: pre-wrap;
}
.theme-command .block-summary-card {
  background: rgba(30, 41, 59, 0.72);
  border-color: rgba(56, 189, 248, 0.3);
  color: #e2e8f0;
}
.block-text { font-size: 13px; line-height: 1.7; color: #374151; white-space: pre-wrap; }
:deep(.vgl-item__resizer) {
  opacity: 0.55;
}
:deep(.vgl-item--placeholder) {
  background: rgba(59, 130, 246, 0.16) !important;
  border: 1px dashed #3b82f6;
  border-radius: 12px;
}
</style>
