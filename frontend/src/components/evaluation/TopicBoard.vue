<template>
  <div class="topic-board" :class="`theme-${theme}`" ref="boardRef">
    <div v-if="!blocks.length" class="topic-empty">
      <el-icon :size="44" :color="theme === 'command' ? '#38bdf8' : '#cbd5e1'"><DataAnalysis /></el-icon>
      <p>右侧实时呈现您定制的多板块 BI 可视化分析画布</p>
      <span>{{ readonly ? '此专题暂无可展示的板块' : '添加板块后，可拖动标题栏调整位置，或拖动边角调整大小' }}</span>
    </div>

    <div v-else class="topic-board-split">
      <div class="board-left">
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
                v-if="showSource && blockById(item.i).source"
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
              <!-- 层级展开：仅用户明确要求且后端校验通过时出现，与筛选同级 -->
              <el-button
                v-if="expandableOf(blockById(item.i))"
                link
                size="small"
                type="primary"
                class="block-expand-btn"
                :title="expandStates[String(item.i)] ? '收起子级' : '展开查看子级'"
                @click="toggleExpand(item.i)"
              >
                <el-icon>
                  <ArrowUp v-if="expandStates[String(item.i)]" />
                  <ArrowDown v-else />
                </el-icon>
                {{ expandStates[String(item.i)] ? '收起' : '展开' }}
              </el-button>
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
                <el-option v-if="hasRadarData(blockById(item.i))" label="雷达图" value="radar" />
                <el-option label="柱状图" value="bar" />
                <el-option v-if="hasMultiSeriesData(blockById(item.i))" label="多柱柱状图" value="bar_multi" />
                <el-option v-if="hasMultiSeriesData(blockById(item.i))" label="堆叠柱状图" value="bar_stack" />
                <el-option v-if="hasMultiSeriesData(blockById(item.i))" label="柱线组合图" value="combo" />
                <el-option label="横向柱状图" value="bar_h" />
                <el-option label="折线图" value="line" />
                <el-option label="饼图" value="pie" />
                <el-option v-if="hasScatterData(blockById(item.i))" label="散点图" value="scatter" />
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
          <div v-if="blockById(item.i).hint" class="block-hint-tip">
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
              <el-table
                :data="blockById(item.i).rows || []"
                :row-class-name="tableRowClassName"
                size="small"
                border
                stripe
                height="100%"
              >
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

            <!-- 横向柱状图：参考图「左侧指标名 + 中间圆角进度条 + 右侧数值/占比」布局（纯展示样式） -->
            <div v-else-if="blockById(item.i).type === 'bar_h'" class="block-progress-list">
              <div
                v-for="row in progressRowsOf(blockById(item.i))"
                :key="row.key"
                class="progress-row"
                :class="{ 'is-child': row.isChild }"
              >
                <span class="progress-label" :title="row.label">{{ row.label }}</span>
                <div class="progress-track">
                  <div class="progress-fill" :style="{ width: row.fill + '%' }"></div>
                </div>
                <span class="progress-value">{{ row.valueText }}<small v-if="row.unit">{{ row.unit }}</small></span>
                <span class="progress-ratio">{{ row.ratioText }}</span>
              </div>
              <div v-if="!progressRowsOf(blockById(item.i)).length" class="progress-empty">暂无数据</div>
            </div>

            <!-- ECharts 图表（柱 / 折线 / 环形图 / 雷达 / 仪表盘） -->
            <div
              v-else-if="CHART_RENDER_TYPES.has(blockById(item.i).type)"
              class="block-chart"
              :ref="el => setChartRef(item.i, el)"
            ></div>

            <!-- 文字总结：按用户提问把查询到的指标结果用文字展示 -->
            <div v-else-if="blockById(item.i).type === 'summary'" class="block-summary-card">
              {{ blockById(item.i).text }}
            </div>
            <div v-else class="block-text">{{ blockById(item.i).text }}</div>
          </div>
          <div
            v-if="blockById(item.i).truncated"
            class="map-truncate-tip"
          >
            已展示前 {{ blockById(item.i).rowCount ?? (blockById(item.i).rows || []).length }} 条，
            数据已截断{{ blockById(item.i).truncatedReason ? `（${blockById(item.i).truncatedReason}）` : '' }}
          </div>
        </div>
      </GridItem>
        </GridLayout>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, getCurrentInstance, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { GridLayout, GridItem } from 'grid-layout-plus'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, PieChart, LineChart, RadarChart, GaugeChart, ScatterChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  RadarComponent
} from 'echarts/components'
import * as echarts from 'echarts/core'
import { ArrowDown, ArrowUp, DataAnalysis, Delete } from '@element-plus/icons-vue'

use([
  CanvasRenderer,
  BarChart,
  PieChart,
  LineChart,
  RadarChart,
  GaugeChart,
  ScatterChart,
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
  /** 是否在标题右侧展示数据来源标签（「业务库 · 数据库名 · 生成 SQL」）；专题定制页不展示 */
  showSource?: boolean
  /** 旧半屏地图会话的 6 栅格布局归一为整行（地图卡片已独立到地图页） */
  normalizeHalfWidth?: boolean
}>(), {
  readonly: false,
  theme: 'light',
  highlightId: '',
  showSource: true,
  normalizeHalfWidth: false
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
// 统一图表渲染类型集合，避免模板判断与重绘遍历维护两份列表
const CHART_RENDER_TYPES = new Set([
  'bar', 'bar_h', 'bar_multi', 'bar_stack', 'combo', 'line',
  'pie', 'radar', 'scatter', 'gauge'
])
let resizeObserver: ResizeObserver | null = null

const isDark = computed(() => props.theme === 'command')
// 浅色主题采用参考图的科技蓝+橙色点缀配色；暗色主题保持原有高对比配色
const PALETTE = computed(() =>
  isDark.value
    ? ['#38bdf8', '#34d399', '#fbbf24', '#f87171', '#a78bfa', '#22d3ee']
    : ['#0C84F0', '#0C6CA8', '#6CCCFC', '#E4900C', '#00489C', '#F0A830', '#0C90CC', '#F5B84A']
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

// ── 层级展开：卡片右上角展开/收起子级（仅用户指定且后端校验通过时出现）──
const EXPAND_LEVEL_FIELD = '__expand_level'
const EXPAND_SUPPORTED_TYPES = new Set(['bar', 'bar_h', 'pie', 'table'])
const expandStates = ref<Record<string, boolean>>({})

/** 取卡片层级展开配置：未配置、模板不支持或结果不含层级标记时返回 null */
function expandableOf(block: any): any | null {
  const cfg = block?.querySpec?.expandable
  if (!cfg || !cfg.enabled || !cfg.parentField || !cfg.childField) return null
  if (!EXPAND_SUPPORTED_TYPES.has(String(block?.type || ''))) return null
  const rows = Array.isArray(block?.rows) ? block.rows : []
  if (!rows.length) return null
  const levelField = String(cfg.levelField || EXPAND_LEVEL_FIELD)
  const hasLevel = rows.some(
    (row: any) => row && row[levelField] !== undefined && row[levelField] !== null && row[levelField] !== ''
  )
  return hasLevel ? cfg : null
}

/** 切换单个卡片的展开/收起状态 */
function toggleExpand(id: string | number) {
  const key = String(id)
  expandStates.value[key] = !expandStates.value[key]
}

/** 按展开状态生成展示行：收起仅保留父级行；展开时追加子级行（饼图替换有子级的父级，避免重复计数） */
function applyExpandState(block: any): any {
  const cfg = expandableOf(block)
  if (!cfg) return block
  const expanded = !!expandStates.value[String(block.id)]
  const parentField = String(cfg.parentField)
  const childField = String(cfg.childField)
  const levelField = String(cfg.levelField || EXPAND_LEVEL_FIELD)
  const allRows = Array.isArray(block.rows) ? block.rows : []
  const parentRows = allRows.filter((row: any) => Number(row?.[levelField] ?? 0) === 0)
  if (!expanded) {
    return { ...block, rows: parentRows }
  }
  const childrenByParent = new Map<string, any[]>()
  allRows.forEach((row: any) => {
    if (!row || Number(row?.[levelField] ?? 0) !== 1) return
    const pk = String(row?.[parentField] ?? '')
    const list = childrenByParent.get(pk) || []
    list.push(row)
    childrenByParent.set(pk, list)
  })
  if (!childrenByParent.size) {
    return { ...block, rows: parentRows }
  }
  const rows: any[] = []
  parentRows.forEach((parent: any) => {
    const pk = String(parent?.[parentField] ?? '')
    const kids = childrenByParent.get(pk) || []
    if (block.type === 'pie') {
      if (kids.length) {
        kids.forEach((kid: any) => {
          const cv = String(kid?.[childField] ?? '')
          // 饼图展开态用子级扇区替换父级扇区，标签只显示子级名称，不加符号
          rows.push({ ...kid, [parentField]: cv, __expandChild: true })
        })
      } else {
        rows.push({ ...parent, __expandChild: false })
      }
      return
    }
    rows.push({ ...parent, __expandChild: false })
    kids.forEach((kid: any) => {
      const cv = String(kid?.[childField] ?? '')
      // 子级行只记录标记，缩进由列表/表格/坐标轴样式负责，不使用符号前缀
      rows.push({ ...kid, [parentField]: cv, __expandChild: true })
    })
  })
  return { ...block, rows }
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

// 地图块已独立到专题地图页，看板只处理可见的非地图卡片
const dashboardBlocks = computed(() =>
  (props.blocks || []).filter((b: any) => b && String(b.type || '') !== 'map')
)

const displayBlocks = computed(() =>
  dashboardBlocks.value.map(b => applyExpandState(applyInteractiveFilter(b)))
)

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

// 业务编号与后端会话卡片目录同源：只对可见非地图卡片从 1 连续编号，
// 拖动布局只改变视觉位置，不改变编号
const blockNoById = computed<Record<string, number>>(() => {
  const mapping: Record<string, number> = {}
  ;(dashboardBlocks.value || []).forEach((b: any, idx: number) => {
    if (b?.id !== undefined && b?.id !== null) mapping[String(b.id)] = idx + 1
  })
  return mapping
})

function blockNoOf(id: string | number): number {
  return blockNoById.value[String(id)] || 0
}

// 看板固定 12 栅格整行布局（原地图分栏 6 栅格已删除）
const gridCols = computed(() => 12)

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
  const normalBlocks = (blocks || []).filter(b => b && b.type !== 'map')
  return normalBlocks.map(b => {
    if (b.layout && typeof b.layout.x === 'number' && typeof b.layout.y === 'number') {
      let w = Math.max(3, Math.min(cols, Number(b.layout.w || cols)))
      let x = Number(b.layout.x)
      // 旧地图半屏会话保存的 6 栅格布局：整行铺满，保留纵向顺序与高度
      if (props.normalizeHalfWidth && w <= 6) {
        w = cols
        x = 0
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
    // 明细表格等宽卡片默认占满整行
    const wide = (b.span || 1) >= 2 || ['kpi_group', 'summary', 'table'].includes(b.type)
    const w = wide ? 12 : 6
    // 文字总结默认高度略高于 KPI 卡，减少 200~350 字总结的滚动
    const h = b.type === 'kpi_group' ? 4 : (b.type === 'summary' ? 6 : (b.type === 'table' ? 10 : 8))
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

/** 从结果行中识别全为数值的列名，用于判断多柱/堆叠/组合/散点是否可切换。 */
function numericFieldsOf(block: any): string[] {
  const rows = Array.isArray(block?.rows) ? block.rows : []
  if (!rows.length || typeof rows[0] !== 'object') return []
  const cols = resolveColumns(block)
  if (!cols.length) return []
  const sample = rows.slice(0, 200)
  return cols.filter((c: string) => {
    const vals = sample
      .map((r: any) => r?.[c])
      .filter((v: any) => v !== null && v !== undefined && v !== '')
    return vals.length > 0 && vals.every((v: any) => isNumericValue(v))
  })
}

/** 多柱/堆叠/柱线组合图条件：分类轴之外至少两个数值指标列（全数值列时首列作分类轴）。 */
function hasMultiSeriesData(block: any): boolean {
  if (!Array.isArray(block?.rows) || !block.rows.length) return false
  const cols = resolveColumns(block)
  const numeric = numericFieldsOf(block)
  const hasTextCategory = cols.some((c: string) => !numeric.includes(c))
  return numeric.length >= (hasTextCategory ? 2 : 3)
}

/** 散点图条件：至少两个数值列且至少两个数据点。 */
function hasScatterData(block: any): boolean {
  return Array.isArray(block?.rows) && block.rows.length >= 2 && numericFieldsOf(block).length >= 2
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
  // ── 浅色主题视觉令牌：对齐参考图的科技蓝白风格，暗色主题保留原配色 ──
  const textColor = isDark.value ? '#cbd5e1' : '#5B6B7F'
  const splitColor = isDark.value ? 'rgba(148, 163, 184, 0.16)' : '#E6EDF5'
  const axisLineColor = isDark.value ? 'rgba(148, 163, 184, 0.28)' : '#D9E5F3'
  const tooltipBase = isDark.value
    ? {
        backgroundColor: 'rgba(15,23,42,0.92)',
        borderColor: 'rgba(56,189,248,0.35)',
        borderWidth: 1,
        textStyle: { color: '#e2e8f0', fontSize: 12 }
      }
    : {
        backgroundColor: 'rgba(255,255,255,0.96)',
        borderColor: '#DCE8F7',
        borderWidth: 1,
        textStyle: { color: '#24303C', fontSize: 12 },
        extraCssText: 'box-shadow: 0 4px 16px rgba(20,80,150,0.12); border-radius: 8px;'
      }
  const legendCommon = {
    bottom: 0,
    type: 'scroll',
    icon: 'circle',
    itemWidth: 10,
    itemHeight: 10,
    itemGap: 12,
    textStyle: { color: textColor, fontSize: 11 }
  }
  // 柱状渐变：浅色主题使用参考图的深蓝→亮天蓝渐变
  const barGradient = (idx: number, horizontal = false) => {
    if (isDark.value) return PALETTE.value[idx % PALETTE.value.length]
    const pairs = horizontal
      ? [['#00489C', '#0C84F0', '#6CCCFC'], ['#0C6CA8', '#0C90CC', '#6CCCFC'], ['#B86A00', '#E4900C', '#F0A830']]
      : [['#0C84F0', '#6CCCFC'], ['#00489C', '#0C84F0'], ['#E4900C', '#F0A830']]
    const stops = pairs[idx % pairs.length]
    return {
      type: 'linear',
      x: 0,
      y: 0,
      x2: horizontal ? 1 : 0,
      y2: horizontal ? 0 : 1,
      colorStops: stops.map((color, i) => ({
        offset: stops.length === 1 ? 0 : i / (stops.length - 1),
        color
      }))
    }
  }
  const lineColors = isDark.value
    ? PALETTE.value
    : ['#0C6CA8', '#0C84F0', '#E4900C', '#6CCCFC', '#00489C', '#F0A830']

  if (block.type === 'gauge') {
    const val = Number(block.value ?? rows[0]?.[config.yField] ?? 0)
    return {
      series: [{
        type: 'gauge',
        min: 0,
        max: 100,
        progress: { show: true, width: 12, itemStyle: { color: barGradient(0) } },
        axisLine: {
          lineStyle: {
            width: 12,
            color: [[1, isDark.value ? 'rgba(148, 163, 184, 0.2)' : '#E5EAF2']]
          }
        },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: isDark.value ? 'rgba(148, 163, 184, 0.25)' : '#FFFFFF' } },
        axisLabel: { color: textColor },
        pointer: { itemStyle: { color: isDark.value ? '#38bdf8' : '#00489C' } },
        detail: { valueAnimation: true, formatter: `{value}${unit}`, fontSize: 20, color: isDark.value ? '#38bdf8' : '#00489C' },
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
      color: isDark.value ? ['#f87171', '#38bdf8', '#34d399'] : ['#0C84F0', '#0C6CA8', '#E4900C'],
      tooltip: { ...tooltipBase, trigger: 'item' },
      legend: { ...legendCommon },
      radar: {
        // 雷达图维度定义，使用前面解析出的指标数组（后端 indicators 或按结果行推导）
        indicator: radarIndicators,
        radius: '60%',
        center: ['50%', '45%'],
        axisName: { color: textColor, fontSize: 11.5 },
        splitLine: { lineStyle: { color: splitColor } },
        splitArea: {
          areaStyle: {
            color: isDark.value
              ? ['rgba(15,23,42,0.4)', 'rgba(30,41,59,0.4)']
              : ['rgba(244,249,255,0.9)', '#FFFFFF']
          }
        }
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

  // 散点图：X/Y 均为数值轴，按 seriesField 分组着色，nameField 作为点位名称展示
  if (block.type === 'scatter') {
    if (rows.length < 2) return null
    const numeric = numericFieldsOf(block)
    if (numeric.length < 2) return null
    const sx = config.xField && numeric.includes(config.xField) ? config.xField : numeric[0]
    const sy = config.yField && numeric.includes(config.yField) && config.yField !== sx
      ? config.yField
      : numeric.find((c: string) => c !== sx)
    if (!sy) return null
    const seriesField = config.seriesField && cols.includes(config.seriesField) ? config.seriesField : ''
    const nameField = config.nameField && cols.includes(config.nameField) ? config.nameField : ''
    const pointOf = (row: any) => {
      const point: any[] = [Number(row?.[sx] ?? 0), Number(row?.[sy] ?? 0)]
      if (nameField) point.push(String(row?.[nameField] ?? ''))
      return point
    }
    const palette = PALETTE.value
    const scatterSeries: any[] = []
    if (seriesField) {
      const groups = new Map<string, any[]>()
      rows.forEach((row: any) => {
        const key = String(row?.[seriesField] ?? '')
        if (!groups.has(key)) groups.set(key, [])
        groups.get(key)!.push(row)
      })
      Array.from(groups.entries()).forEach(([name, items], idx) => {
        scatterSeries.push({
          name,
          type: 'scatter',
          data: items.map(pointOf),
          symbolSize: 10,
          itemStyle: {
            color: palette[idx % palette.length],
            borderColor: isDark.value ? '#0f172a' : '#FFFFFF',
            borderWidth: 1
          },
          emphasis: { focus: 'series' }
        })
      })
    } else {
      scatterSeries.push({
        name: `${sx} / ${sy}`,
        type: 'scatter',
        data: rows.map(pointOf),
        symbolSize: 10,
        itemStyle: {
          color: palette[0],
          borderColor: isDark.value ? '#0f172a' : '#FFFFFF',
          borderWidth: 1
        }
      })
    }
    return {
      color: palette,
      tooltip: {
        ...tooltipBase,
        trigger: 'item',
        formatter: (p: any) => {
          const arr = Array.isArray(p.value) ? p.value : [p.value]
          const pointName = arr.length > 2 && arr[2] ? String(arr[2]) : ''
          const title = seriesField
            ? `${p.seriesName || ''}${pointName && pointName !== p.seriesName ? ` · ${pointName}` : ''}`
            : pointName
          const head = title ? `${title}<br/>` : ''
          return `${head}${sx}：${arr[0]}<br/>${sy}：${arr[1]}`
        }
      },
      legend: seriesField ? { ...legendCommon } : undefined,
      grid: { left: 56, right: 24, top: 28, bottom: seriesField ? 42 : 30, containLabel: true },
      xAxis: {
        type: 'value',
        name: sx,
        nameTextStyle: { color: textColor, fontSize: 11 },
        axisLabel: { color: textColor, fontSize: 11 },
        axisLine: { lineStyle: { color: axisLineColor } },
        splitLine: { lineStyle: { color: splitColor } }
      },
      yAxis: {
        type: 'value',
        name: sy,
        nameTextStyle: { color: textColor, fontSize: 11 },
        axisLabel: { color: textColor, fontSize: 11 },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: splitColor } }
      },
      series: scatterSeries
    }
  }

  const xField = config.xField && cols.includes(config.xField) ? config.xField : cols[0]
  const yFields: string[] = Array.isArray(config.yFields) && config.yFields.length
    ? config.yFields.filter((f: string) => cols.includes(f))
    : [config.yField && cols.includes(config.yField) ? config.yField : (cols[1] || cols[0])]

  if (block.type === 'pie') {
    const yField = yFields[0]
    return {
      color: PALETTE.value,
      tooltip: { ...tooltipBase, trigger: 'item', formatter: `{b}: {c}${unit} ({d}%)` },
      legend: { ...legendCommon },
      series: [{
        type: 'pie',
        radius: ['46%', '72%'],
        center: ['50%', '45%'],
        // 保持原有环形图展示方式：扇区标签展示名称，图例置底，具体数值由悬浮提示查看
        label: { color: textColor, overflow: 'truncate', width: 96 },
        labelLine: { lineStyle: { color: isDark.value ? 'rgba(148,163,184,0.4)' : '#C4D4E6' } },
        itemStyle: {
          borderRadius: 4,
          borderColor: isDark.value ? '#0f172a' : '#FFFFFF',
          borderWidth: 2
        },
        data: rows.map((r: any) => ({ name: String(r[xField] ?? ''), value: Number(r[yField] ?? 0) }))
      }]
    }
  }

  if (block.type === 'bar_h') {
    // 横向柱状图：Y 轴分类、X 轴数值；inverse 使第一行结果显示在最上方，符合排名/顺序阅读习惯
    const xData = rows.map((r: any) => chartCategoryLabel(r, xField))
    return {
      color: PALETTE.value,
      tooltip: {
        ...tooltipBase,
        trigger: 'axis',
        axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(12,132,240,0.06)' } }
      },
      legend: yFields.length > 1 ? { ...legendCommon } : undefined,
      grid: { left: 12, right: 28, top: 16, bottom: yFields.length > 1 ? 42 : 16, containLabel: true },
      xAxis: {
        type: 'value',
        axisLabel: {
          color: textColor,
          fontSize: 11,
          formatter: unit === '%' ? '{value}%' : undefined
        },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: splitColor } }
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: xData,
        axisLabel: {
          color: textColor,
          fontSize: 11,
          interval: 0,
          // 分类名过长时截断显示，完整名称由 tooltip 展示，避免挤压绘图区
          width: 120,
          overflow: 'truncate'
        },
        axisLine: { lineStyle: { color: axisLineColor } },
        axisTick: { show: false }
      },
      series: yFields.map((yf, idx) => ({
        name: yf,
        type: 'bar',
        data: rows.map((r: any) => Number(r[yf] ?? 0)),
        barMaxWidth: 14,
        itemStyle: { borderRadius: [0, 6, 6, 0], color: barGradient(idx, true) }
      }))
    }
  }

  const xData = rows.map((r: any) => chartCategoryLabel(r, xField))

  // 柱线组合图：柱状指标左轴、折线指标右轴，支持多个柱与多条折线
  if (block.type === 'combo') {
    const cfgBar = Array.isArray(config.barFields)
      ? config.barFields.filter((f: string) => yFields.includes(f))
      : []
    const cfgLine = Array.isArray(config.lineFields)
      ? config.lineFields.filter((f: string) => yFields.includes(f))
      : []
    let barFields = cfgBar
    let lineFields = cfgLine
    if (!barFields.length && !lineFields.length) {
      barFields = [yFields[0]]
      lineFields = yFields.slice(1)
    } else if (!barFields.length) {
      barFields = yFields.filter((f: string) => !lineFields.includes(f))
    } else if (!lineFields.length) {
      lineFields = yFields.filter((f: string) => !barFields.includes(f))
    }
    const hasLineAxis = lineFields.length > 0
    return {
      color: PALETTE.value,
      tooltip: { ...tooltipBase, trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { ...legendCommon },
      grid: { left: 48, right: hasLineAxis ? 54 : 16, top: 24, bottom: 42, containLabel: true },
      xAxis: {
        type: 'category',
        data: xData,
        axisLabel: {
          interval: xData.length <= 12 ? 0 : 'auto',
          rotate: xData.length > 5 ? 22 : 0,
          fontSize: 11,
          color: textColor
        },
        axisLine: { lineStyle: { color: axisLineColor } },
        axisTick: { show: false }
      },
      yAxis: hasLineAxis
        ? [
            {
              type: 'value',
              axisLabel: {
                color: textColor,
                fontSize: 11,
                formatter: unit === '%' ? '{value}%' : undefined
              },
              axisLine: { show: false },
              axisTick: { show: false },
              splitLine: { lineStyle: { color: splitColor } }
            },
            {
              type: 'value',
              axisLabel: { color: textColor, fontSize: 11 },
              axisLine: { lineStyle: { color: axisLineColor } },
              axisTick: { show: false },
              splitLine: { show: false }
            }
          ]
        : {
            type: 'value',
            axisLabel: {
              color: textColor,
              fontSize: 11,
              formatter: unit === '%' ? '{value}%' : undefined
            },
            axisLine: { show: false },
            axisTick: { show: false },
            splitLine: { lineStyle: { color: splitColor } }
          },
      series: yFields.map((yf, idx) => {
        const isLine = lineFields.includes(yf)
        const color = lineColors[idx % lineColors.length]
        return {
          name: yf,
          type: isLine ? 'line' : 'bar',
          yAxisIndex: isLine ? 1 : 0,
          data: rows.map((r: any) => Number(r[yf] ?? 0)),
          barMaxWidth: isLine ? undefined : 18,
          smooth: isLine,
          symbol: isLine ? 'circle' : undefined,
          symbolSize: isLine ? 7 : undefined,
          lineStyle: isLine ? { width: 2, color } : undefined,
          itemStyle: isLine
            ? {
                color: isDark.value ? '#0f172a' : '#FFFFFF',
                borderColor: color,
                borderWidth: 2
              }
            : { borderRadius: [6, 6, 0, 0], color: barGradient(idx, false) }
        }
      })
    }
  }

  const chartType = block.type === 'line' ? 'line' : 'bar'
  const isStack = block.type === 'bar_stack'
  const isMultiBar = block.type === 'bar_multi'
  return {
    color: PALETTE.value,
    tooltip: { ...tooltipBase, trigger: 'axis' },
    legend: yFields.length > 1 ? { ...legendCommon } : undefined,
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
      axisLine: { lineStyle: { color: axisLineColor } },
      axisTick: { show: false }
    },
    yAxis: {
      type: 'value',
      axisLabel: {
        color: textColor,
        fontSize: 11,
        // 百分比口径指标在纵轴刻度后追加百分号，避免被误读为绝对数量
        formatter: unit === '%' ? '{value}%' : undefined
      },
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { lineStyle: { color: splitColor } }
    },
    series: yFields.map((yf, idx) => ({
      name: yf,
      type: chartType,
      data: rows.map((r: any) => Number(r[yf] ?? 0)),
      ...(isStack ? { stack: 'total' } : {}),
      barMaxWidth: chartType === 'bar' ? (isStack ? 24 : (isMultiBar ? 14 : 18)) : undefined,
      barGap: chartType === 'bar' && isMultiBar ? '12%' : undefined,
      smooth: chartType === 'line',
      symbol: chartType === 'line' ? 'circle' : undefined,
      symbolSize: chartType === 'line' ? 7 : undefined,
      lineStyle: chartType === 'line'
        ? { width: 2, color: lineColors[idx % lineColors.length] }
        : undefined,
      areaStyle: chartType === 'line' ? { opacity: isDark.value ? 0.16 : 0.1 } : undefined,
      itemStyle: chartType === 'bar'
        ? {
            borderRadius: isStack
              ? (idx === yFields.length - 1 ? [6, 6, 0, 0] : [0, 0, 0, 0])
              : [6, 6, 0, 0],
            color: barGradient(idx, false)
          }
        : (chartType === 'line'
          ? {
              color: isDark.value ? '#0f172a' : '#FFFFFF',
              borderColor: lineColors[idx % lineColors.length],
              borderWidth: 2
            }
          : undefined)
    }))
  }
}

/** 数值展示格式化：保留最多两位小数并使用千分位，避免长数字挤压右侧列。 */
function formatMetricNumber(value: any): string {
  const num = Number(value)
  if (!Number.isFinite(num)) return String(value ?? '')
  return num.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

/** 横向柱状图进度排行数据：按结果行生成「名称 + 进度条 + 数值 + 占比」展示行。 */
function progressRowsOf(block: any): Array<{ key: string; label: string; fill: string; valueText: string; unit: string; ratioText: string; isChild: boolean }> {
  const rows = Array.isArray(block?.rows) ? block.rows : []
  if (!rows.length) return []
  const cols = resolveColumns(block)
  const config = block?.config || {}
  const unit = config.unit || block?.unit || ''
  const xField = config.xField && cols.includes(config.xField) ? config.xField : cols[0]
  const yFields: string[] = Array.isArray(config.yFields) && config.yFields.length
    ? config.yFields.filter((f: string) => cols.includes(f))
    : [config.yField && cols.includes(config.yField) ? config.yField : (cols[1] || cols[0])]
  const out: Array<{ key: string; label: string; fill: string; valueText: string; unit: string; ratioText: string; isChild: boolean }> = []
  yFields.forEach((yf) => {
    const values = rows.map((r: any) => {
      const num = Number(r?.[yf] ?? 0)
      return Number.isFinite(num) ? num : 0
    })
    const maxVal = Math.max(0, ...values)
    rows.forEach((r: any, idx: number) => {
      const val = values[idx]
      // 百分比口径直接按自身数值填充（0~100%），其余指标按本系列最大值归一化，保持排行条视觉效果
      const fill = unit === '%'
        ? Math.max(0, Math.min(100, val))
        : (maxVal > 0 ? Math.max(0, Math.min(100, (val / maxVal) * 100)) : 0)
      out.push({
        key: `${yf}-${idx}`,
        label: yFields.length > 1 ? `${String(r?.[xField] ?? '')} · ${yf}` : String(r?.[xField] ?? ''),
        fill: fill.toFixed(1),
        valueText: formatMetricNumber(r?.[yf]),
        unit,
        ratioText: unit === '%' ? '' : `${fill.toFixed(0)}%`,
        isChild: !!r?.__expandChild
      })
    })
  })
  return out
}

/** 表格行类名：子级行加缩进样式，不使用符号前缀 */
function tableRowClassName({ row }: { row: any }): string {
  return row?.__expandChild ? 'expand-child-row' : ''
}

/** 图表分类轴标签：子级分类用缩进空格标识，避免使用符号 */
function chartCategoryLabel(row: any, field: string): string {
  const text = String(row?.[field] ?? '')
  return row?.__expandChild ? `\u3000\u3000${text}` : text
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
      if (!CHART_RENDER_TYPES.has(String(block?.type || ''))) return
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
  // 清理已被刷新移除/不再支持展开的卡片展开状态
  const validExpandIds = new Set(
    (props.blocks || []).filter(b => expandableOf(b)).map(b => String(b.id))
  )
  Object.keys(expandStates.value).forEach(id => {
    if (!validExpandIds.has(id)) delete expandStates.value[id]
  })
  renderAll()
}, { deep: true })
// 筛选切换后本地过滤数据变化，重绘受影响图表
watch(filterSelections, () => nextTick(renderAll), { deep: true })
// 展开/收起后重绘受影响卡片
watch(expandStates, () => nextTick(renderAll), { deep: true })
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
.map-truncate-tip {
  margin-top: 6px;
  font-size: 11.5px;
  color: #B86A00;
  background: #FFF8EC;
  border: 1px solid #F5DFBF;
  border-radius: 6px;
  padding: 4px 8px;
  flex-shrink: 0;
}
.topic-board.theme-light {
  /* 浅灰蓝底 + 极淡几何网格纹理，对齐参考图的浅色科技看板背景 */
  background-color: #F3F7FD;
  background-image:
    linear-gradient(135deg, rgba(160, 194, 232, 0.1) 25%, transparent 25%, transparent 75%, rgba(160, 194, 232, 0.1) 75%),
    linear-gradient(45deg, rgba(160, 194, 232, 0.08) 25%, transparent 25%, transparent 75%, rgba(160, 194, 232, 0.08) 75%);
  background-size: 44px 44px;
  background-position: 0 0, 22px 22px;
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
  color: #8C9AAE;
  text-align: center;
  padding: 30px;
}
.topic-empty p { margin: 0; font-size: 15px; font-weight: 600; color: #24303C; }
.theme-command .topic-empty p { color: #e2e8f0; }
.topic-empty span { font-size: 12.5px; color: #8C9AAE; max-width: 480px; line-height: 1.6; }

/* 原地更新卡片的高亮反馈：短暂描边并淡出，不影响卡片尺寸与布局 */
.topic-block.is-updated {
  animation: topic-updated-flash 1.8s ease-out;
}
@keyframes topic-updated-flash {
  0% { box-shadow: 0 0 0 3px rgba(12, 132, 240, 0.65); }
  60% { box-shadow: 0 0 0 3px rgba(12, 132, 240, 0.3); }
  100% { box-shadow: 0 0 0 0 rgba(12, 132, 240, 0); }
}

.topic-block {
  height: 100%;
  width: 100%;
  display: flex;
  flex-direction: column;
  min-width: 0;
  border: 1px solid #D8E7F7;
  border-radius: 12px;
  /* 每张可视化卡片自带浅蓝白渐变底色，与页面背景图形成层次 */
  background: linear-gradient(180deg, #FFFFFF 0%, #F6FAFF 100%);
  padding: 12px 14px;
  box-shadow: 0 4px 16px rgba(20, 80, 150, 0.09);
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
  /* 卡片头部浅蓝色标题带（对齐参考图每张卡片的头部背景色） */
  width: calc(100% + 28px);
  margin: -12px -14px 8px;
  padding: 10px 14px 8px;
  background: linear-gradient(90deg, #EEF5FD 0%, #F6FAFF 100%);
  border-bottom: 1px solid #E3EDF9;
  border-radius: 12px 12px 0 0;
  flex-shrink: 0;
  min-width: 0;
  box-sizing: border-box;
  overflow: hidden;
  cursor: move;
  user-select: none;
}
.theme-command .topic-block-head {
  background: transparent;
  border-bottom-color: rgba(148, 163, 184, 0.2);
}
.topic-head-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
}
/* 卡片标题前使用参考图同款蓝色双箭头装饰；原拖拽点在视觉上由箭头替代，整条标题带仍可拖拽 */
.drag-dots { display: none; }
.topic-block-title::before {
  content: '»';
  color: #0C84F0;
  font-weight: 700;
  font-size: 14px;
  margin-right: 4px;
  letter-spacing: -1px;
}
.theme-command .topic-block-title::before { color: #38bdf8; }
.block-index-badge {
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: #E8F3FF;
  color: #0C6CA8;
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
  min-width: 0;
  font-size: 13px;
  font-weight: 600;
  color: #24303C;
  line-height: 1.3;
  /* 窄卡片标题最多展示两行，保证指标名称完整可读 */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  white-space: normal;
  word-break: break-word;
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
  color: #5B6B7F;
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
  /* 标题带下方独立白色内容面板，形成参考图的「浅蓝标题带 + 白色内容区」分区 */
  background: rgba(255, 255, 255, 0.92);
  border-radius: 8px;
  padding: 6px 6px 2px;
  box-sizing: border-box;
  container-type: inline-size;
}
.theme-command .topic-block-body { background: transparent; }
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
  background: linear-gradient(135deg, #F7FBFF 0%, #ECF5FF 100%);
  border: 1px solid #DCEBFA;
  border-left: 3.5px solid #0C84F0;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
.kpi-tile.good { border-left-color: #0C84F0; background: linear-gradient(135deg, #F2F9FF 0%, #E6F3FF 100%); }
.kpi-tile.warn { border-left-color: #E4900C; background: linear-gradient(135deg, #FFFBF3 0%, #FFF3DF 100%); }
.theme-command .kpi-tile {
  background: rgba(30, 41, 59, 0.72);
  border-color: rgba(56, 189, 248, 0.25);
}
.kpi-label { font-size: 11.5px; color: #5B6B7F; }
.theme-command .kpi-label { color: #94a3b8; }
.kpi-value { margin-top: 4px; font-size: 22px; font-weight: 700; color: #00489C; line-height: 1.1; }
.theme-command .kpi-value { color: #38bdf8; }
.kpi-value small { font-size: 12px; font-weight: 500; color: #5B6B7F; }
.kpi-delta { margin-top: 4px; font-size: 11px; color: #5B6B7F; }
.theme-command .kpi-delta { color: #cbd5e1; }
.block-metric {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  flex: 1;
  /* 单指标卡自带浅蓝渐变底色 */
  padding: 12px 14px;
  border-radius: 10px;
  background: linear-gradient(135deg, #F5FAFF 0%, #E9F4FF 100%);
  border: 1px solid #DCEBFA;
}
.theme-command .block-metric {
  background: rgba(30, 41, 59, 0.6);
  border-color: rgba(56, 189, 248, 0.25);
}
.metric-value { font-size: 30px; font-weight: 700; color: #00489C; line-height: 1; }
.theme-command .metric-value { color: #38bdf8; }
.metric-value small { font-size: 13px; font-weight: 500; color: #5B6B7F; }
.metric-extra { font-size: 12px; color: #5B6B7F; }
.block-filter-select {
  width: 96px;
}
.block-expand-btn {
  padding: 0 2px;
  font-size: 12px;
}
.block-hint-tip {
  margin: 4px 0 2px;
  padding: 4px 8px;
  border-radius: 6px;
  font-size: 11.5px;
  line-height: 1.5;
  color: #B86A00;
  background: #FFF8EC;
  border: 1px solid #F5DFBF;
}
.theme-command .block-hint-tip {
  color: #fcd34d;
  background: rgba(120, 53, 15, 0.25);
  border-color: rgba(251, 191, 36, 0.35);
}
.block-table-wrap { flex: 1; min-height: 0; width: 100%; }
.block-table-wrap :deep(.el-table th.el-table__cell) {
  background: #F2F7FD;
  color: #24303C;
  border-color: #E6EDF5;
  font-weight: 600;
}
.block-table-wrap :deep(.el-table td.el-table__cell) {
  border-color: #EDF3FA;
  color: #374151;
}
.block-table-wrap :deep(.el-table--border) {
  border-color: #E6EDF5;
}
.block-chart { flex: 1; min-height: 140px; width: 100%; }
/* ── 横向柱状图：进度排行列表布局（参考图左上卡片） ── */
.block-progress-list { flex: 1; min-height: 120px; width: 100%; display: flex; flex-direction: column; overflow-y: auto; }
.progress-row { display: flex; align-items: center; gap: 8px; padding: 7px 2px; border-bottom: 1px solid #E8F0FA; min-width: 0; }
.progress-row:last-child { border-bottom: none; }
.progress-label { flex: 0 1 32%; min-width: 56px; font-size: 12.5px; color: #24303C; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; box-sizing: border-box; }
.progress-row.is-child .progress-label { padding-left: 16px; }
.block-table-wrap :deep(.expand-child-row td.el-table__cell:first-child) { padding-left: 28px; }
.progress-track { flex: 1 1 auto; min-width: 36px; height: 8px; border-radius: 999px; background: #E8EDF4; overflow: hidden; }
.progress-fill { height: 100%; border-radius: 999px; background: linear-gradient(90deg, #00489C 0%, #0C84F0 55%, #6CCCFC 100%); }
.progress-value { flex: 0 0 auto; min-width: 54px; text-align: right; font-size: 16px; font-weight: 700; color: #1F2937; white-space: nowrap; }
.progress-value small { font-size: 11px; font-weight: 500; margin-left: 2px; color: #5B6B7F; }
.progress-ratio { flex: 0 0 40px; text-align: right; font-size: 12px; color: #5B6B7F; white-space: nowrap; }
.progress-empty { padding: 24px 0; text-align: center; color: #8C9AAE; font-size: 12px; }
.theme-command .progress-label,
.theme-command .progress-value { color: #f1f5f9; }
.theme-command .progress-value small,
.theme-command .progress-ratio { color: #94a3b8; }
.theme-command .progress-track { background: rgba(148, 163, 184, 0.25); }
/* 窄卡片自适应：进度排行收紧列宽避免溢出 */
@container (max-width: 320px) {
  .progress-row { gap: 6px; padding: 6px 0; }
  .progress-label { flex: 0 1 30%; min-width: 48px; font-size: 11.5px; }
  .progress-value { min-width: 42px; font-size: 13px; }
  .progress-ratio { flex: 0 0 32px; font-size: 11px; }
}
.block-summary-card {
  flex: 1;
  overflow-y: auto;
  padding: 12px 14px;
  border-radius: 8px;
  background: linear-gradient(135deg, #F7FBFF 0%, #E9F4FF 100%);
  border: 1px solid #D3E6FA;
  font-size: 13px;
  line-height: 1.8;
  color: #24303C;
  white-space: pre-wrap;
}
.theme-command .block-summary-card {
  background: rgba(30, 41, 59, 0.72);
  border-color: rgba(56, 189, 248, 0.3);
  color: #e2e8f0;
}
.block-text { font-size: 13px; line-height: 1.7; color: #24303C; white-space: pre-wrap; }
:deep(.vgl-item__resizer) {
  opacity: 0.55;
}
:deep(.vgl-item--placeholder) {
  background: rgba(12, 132, 240, 0.14) !important;
  border: 1px dashed #0C84F0;
  border-radius: 12px;
}
</style>
