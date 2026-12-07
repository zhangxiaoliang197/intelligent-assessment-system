<template>
  <div class="mcp-result">
    <!-- 顶部摘要与可视化样式切换栏 -->
    <div v-if="title || summary || availableModes.length > 1" class="mcp-result-toolbar">
      <div class="mcp-toolbar-info">
        <div v-if="title" class="mcp-result-title">{{ title }}</div>
        <div v-if="summary" class="mcp-result-summary">{{ summary }}</div>
      </div>
      <div v-if="availableModes.length > 1" class="mcp-mode-switcher">
        <el-radio-group v-model="activeMode" size="small">
          <el-radio-button v-for="m in availableModes" :key="m.value" :value="m.value">
            {{ m.label }}
          </el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <!-- KPI 指标卡横条（当返回含 kpis 时始终展示，或处于 kpi 视图时大卡展示） -->
    <div v-if="kpis.length && (activeMode === 'kpi' || activeMode !== 'json')" class="mcp-kpi-row" :class="{ large: activeMode === 'kpi' }">
      <div v-for="(k, idx) in kpis" :key="idx" class="mcp-kpi-card" :class="k.status || 'info'">
        <div class="mcp-kpi-label">{{ k.label }}</div>
        <div class="mcp-kpi-val">
          {{ k.value }}<small v-if="k.unit"> {{ k.unit }}</small>
        </div>
      </div>
    </div>

    <!-- 地理态势地图视图 -->
    <div v-if="activeMode === 'map' && hasMapData" class="mcp-map-box">
      <GeoMap
        :points="geoPoints"
        :circles="geoCircles"
        :routes="geoRoutes"
        :areas="geoAreas"
      />
    </div>

    <!-- ECharts 图表视图（柱状 / 折线 / 饼图 / 雷达图） -->
    <div
      v-else-if="['bar', 'line', 'pie', 'radar'].includes(activeMode) && chartOption"
      ref="chartRef"
      class="mcp-chart"
    ></div>

    <!-- 明细表格视图（table 模式下为主视图；图表/地图模式下可折叠展开） -->
    <template v-if="rows.length">
      <el-table
        v-if="activeMode === 'table'"
        :data="rows"
        size="small"
        border
        stripe
        max-height="320"
      >
        <el-table-column
          v-for="col in columns"
          :key="col"
          :prop="col"
          :label="col"
          min-width="115"
          show-overflow-tooltip
        />
      </el-table>
      <details v-else-if="activeMode !== 'json'" class="mcp-table-collapse">
        <summary>查看结构化明细数据（{{ rows.length }} 条）</summary>
        <el-table :data="rows" size="small" border stripe max-height="240" style="margin-top: 8px">
          <el-table-column
            v-for="col in columns"
            :key="col"
            :prop="col"
            :label="col"
            min-width="110"
            show-overflow-tooltip
          />
        </el-table>
      </details>
    </template>

    <!-- 键值对视图（普通对象无 rows） -->
    <div v-else-if="kvEntries.length && activeMode !== 'json'" class="mcp-kv">
      <div v-for="entry in kvEntries" :key="entry.key" class="mcp-kv-row">
        <span class="mcp-kv-key">{{ entry.key }}</span>
        <span class="mcp-kv-val">{{ entry.value }}</span>
      </div>
    </div>

    <!-- 原始 JSON 视图 -->
    <pre v-if="activeMode === 'json'" class="mcp-json-pre">{{ displayText }}</pre>

    <!-- 纯文本兜底 -->
    <div v-else-if="!rows.length && !kvEntries.length && !hasMapData && !kpis.length" class="mcp-text">
      {{ displayText }}
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, PieChart, LineChart, RadarChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  RadarComponent
} from 'echarts/components'
import * as echarts from 'echarts/core'
import GeoMap from '@/components/GeoMap.vue'

use([
  CanvasRenderer,
  BarChart,
  PieChart,
  LineChart,
  RadarChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  RadarComponent
])

const props = withDefaults(defineProps<{
  data?: any
  text?: string
  visualType?: string
  supportedVisualTypes?: string[]
}>(), {
  data: undefined,
  text: '',
  visualType: '',
  supportedVisualTypes: () => []
})

const chartRef = ref<HTMLDivElement | null>(null)
let chartInstance: echarts.ECharts | null = null
let chartResizeObserver: ResizeObserver | null = null

const MODE_LABELS: Record<string, string> = {
  map: '地图态势',
  radar: '雷达图',
  line: '折线图',
  bar: '柱状图',
  pie: '饼图',
  kpi: '指标卡',
  table: '数据表',
  json: 'JSON'
}

const PALETTE = ['#2563eb', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#06b6d4']

const normalized = computed<any>(() => {
  if (props.data && typeof props.data === 'object') return props.data
  if (props.text) {
    try {
      const parsed = JSON.parse(props.text)
      if (parsed && typeof parsed === 'object') return parsed
    } catch {
      return null
    }
  }
  return null
})

const title = computed(() => String(normalized.value?.title || ''))
const summary = computed(() => String(normalized.value?.summary || ''))
const kpis = computed<any[]>(() => Array.isArray(normalized.value?.kpis) ? normalized.value.kpis : [])
const geoPoints = computed<any[]>(() => Array.isArray(normalized.value?.geoPoints) ? normalized.value.geoPoints : [])
const geoCircles = computed<any[]>(() => {
  const raw = normalized.value?.circles
  if (!Array.isArray(raw)) return []
  return raw
    .map((c: any) => {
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
})
const geoRoutes = computed<any[]>(() => Array.isArray(normalized.value?.routes) ? normalized.value.routes : [])
const geoAreas = computed<any[]>(() => Array.isArray(normalized.value?.areas) ? normalized.value.areas : [])
const hasMapData = computed(() => !!(geoPoints.value.length || geoCircles.value.length || geoRoutes.value.length || geoAreas.value.length))
const hasRadarData = computed(() => Array.isArray(normalized.value?.indicators) && normalized.value.indicators.length > 0 && Array.isArray(normalized.value?.series))

function flattenRow(item: any): Record<string, any> {
  if (item && typeof item === 'object' && !Array.isArray(item)) {
    const out: Record<string, any> = {}
    for (const [k, v] of Object.entries(item)) {
      out[k] = v && typeof v === 'object' ? JSON.stringify(v) : v
    }
    return out
  }
  return { 值: item }
}

const rows = computed<any[]>(() => {
  const d = normalized.value
  if (Array.isArray(d)) {
    return d.filter(item => item && typeof item === 'object' && !Array.isArray(item)).map(flattenRow)
  }
  if (d && typeof d === 'object') {
    const arr = d.rows ?? d.list ?? d.items ?? d.data
    if (Array.isArray(arr)) return arr.filter(x => x && typeof x === 'object').map(flattenRow)
  }
  return []
})

const columns = computed<string[]>(() => {
  if (!rows.value.length) return []
  const keys = new Set<string>()
  rows.value.forEach(r => Object.keys(r).forEach(k => keys.add(k)))
  return Array.from(keys)
})

const kvEntries = computed<Array<{ key: string; value: string }>>(() => {
  const d = normalized.value
  if (d && typeof d === 'object' && !Array.isArray(d) && !rows.value.length) {
    const skip = new Set(['list', 'rows', 'items', 'data', 'kpis', 'geoPoints', 'circles', 'routes', 'areas', 'indicators', 'series', 'visualType', 'supportedVisualTypes', 'title', 'summary'])
    return Object.entries(d)
      .filter(([k]) => !skip.has(k))
      .map(([k, v]) => ({ key: k, value: typeof v === 'object' ? JSON.stringify(v) : String(v ?? '') }))
  }
  return []
})

const displayText = computed(() => {
  if (normalized.value) return JSON.stringify(normalized.value, null, 2)
  if (props.text) return props.text
  return ''
})

function isNumeric(v: any): boolean {
  if (v === null || v === undefined || v === '') return false
  return !Number.isNaN(Number(v))
}

const numericCols = computed<string[]>(() =>
  columns.value.filter(c => rows.value.length > 0 && rows.value.every(r => isNumeric(r[c])))
)

const categoryCol = computed<string>(() => {
  const xHint = normalized.value?.xField
  if (xHint && columns.value.includes(xHint)) return xHint
  return columns.value.find(c => !numericCols.value.includes(c)) || columns.value[0] || ''
})

const selectedYCols = computed<string[]>(() => {
  const yHints = normalized.value?.yFields
  if (Array.isArray(yHints) && yHints.length) {
    const valid = yHints.filter((c: string) => numericCols.value.includes(c))
    if (valid.length) return valid
  }
  return numericCols.value.slice(0, 4)
})

const recommendedMode = computed<string>(() => {
  const explicit = props.visualType || normalized.value?.visualType || ''
  if (explicit === 'map' && hasMapData.value) return 'map'
  if (explicit === 'radar' && hasRadarData.value) return 'radar'
  if (['bar', 'line', 'pie'].includes(explicit) && numericCols.value.length) return explicit
  if (explicit === 'kpi' && kpis.value.length) return 'kpi'
  if (explicit === 'table' && rows.value.length) return 'table'

  if (hasMapData.value) return 'map'
  if (hasRadarData.value) return 'radar'
  if (numericCols.value.length) return 'bar'
  if (kpis.value.length) return 'kpi'
  if (rows.value.length) return 'table'
  return 'json'
})

const availableModes = computed<Array<{ value: string; label: string }>>(() => {
  const modes: string[] = []
  if (hasMapData.value) modes.push('map')
  if (hasRadarData.value) modes.push('radar')
  if (numericCols.value.length) {
    modes.push('bar', 'line', 'pie')
  }
  if (kpis.value.length) modes.push('kpi')
  if (rows.value.length) modes.push('table')
  if (normalized.value) modes.push('json')
  // 将推荐视图排在第一位
  const ordered = [
    ...(modes.includes(recommendedMode.value) ? [recommendedMode.value] : []),
    ...modes.filter(m => m !== recommendedMode.value)
  ]
  return ordered.map(v => ({ value: v, label: MODE_LABELS[v] || v }))
})

const activeMode = ref<string>(recommendedMode.value)

watch(recommendedMode, (val) => {
  activeMode.value = val
}, { immediate: true })

const chartOption = computed<any>(() => {
  const mode = activeMode.value
  const unit = normalized.value?.unit || ''

  if (mode === 'radar' && hasRadarData.value) {
    const indicators = normalized.value.indicators
    const seriesList = normalized.value.series
    return {
      color: ['#dc2626', '#2563eb', '#10b981'],
      tooltip: { trigger: 'item' },
      legend: { bottom: 0 },
      radar: {
        indicator: indicators,
        radius: '62%',
        center: ['50%', '46%'],
        axisName: { color: '#374151', fontSize: 12 }
      },
      series: [{
        type: 'radar',
        data: seriesList.map((s: any, idx: number) => ({
          name: s.name,
          value: s.values || s.value || [],
          areaStyle: { opacity: idx === 0 ? 0.22 : 0.14 }
        }))
      }]
    }
  }

  if (!rows.value.length || !selectedYCols.value.length) return null

  if (mode === 'pie') {
    const yCol = selectedYCols.value[0]
    return {
      color: PALETTE,
      tooltip: { trigger: 'item', formatter: `{b}: {c}${unit} ({d}%)` },
      legend: { bottom: 0, type: 'scroll' },
      series: [{
        type: 'pie',
        radius: ['38%', '66%'],
        center: ['50%', '44%'],
        itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
        data: rows.value.map(r => ({
          name: String(r[categoryCol.value] ?? ''),
          value: Number(r[yCol] ?? 0)
        }))
      }]
    }
  }

  if (mode === 'bar' || mode === 'line') {
    const xData = rows.value.map(r => String(r[categoryCol.value] ?? ''))
    return {
      color: PALETTE,
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, type: 'scroll' },
      grid: { left: 46, right: 20, top: 24, bottom: 48, containLabel: true },
      xAxis: {
        type: 'category',
        data: xData,
        axisLabel: { rotate: xData.length > 5 ? 22 : 0, fontSize: 11 }
      },
      yAxis: { type: 'value' },
      series: selectedYCols.value.map(c => ({
        name: c,
        type: mode,
        smooth: mode === 'line',
        areaStyle: mode === 'line' ? { opacity: 0.12 } : undefined,
        barMaxWidth: 34,
        itemStyle: mode === 'bar' ? { borderRadius: [4, 4, 0, 0] } : undefined,
        data: rows.value.map(r => Number(r[c] ?? 0))
      }))
    }
  }

  return null
})

const renderChart = () => {
  nextTick(() => {
    if (!chartRef.value || !chartOption.value) {
      chartResizeObserver?.disconnect()
      chartResizeObserver = null
      chartInstance?.dispose()
      chartInstance = null
      return
    }
    if (!chartInstance || chartInstance.getDom() !== chartRef.value) {
      chartInstance?.dispose()
      chartInstance = echarts.init(chartRef.value)
    }
    chartInstance.setOption(chartOption.value, true)
    chartInstance.resize()
    if (typeof ResizeObserver !== 'undefined') {
      chartResizeObserver?.disconnect()
      chartResizeObserver = new ResizeObserver(() => {
        chartInstance?.resize()
      })
      chartResizeObserver.observe(chartRef.value)
    }
  })
}

onMounted(renderChart)
watch([chartOption, activeMode], renderChart)
onBeforeUnmount(() => {
  chartResizeObserver?.disconnect()
  chartResizeObserver = null
  chartInstance?.dispose()
  chartInstance = null
})
</script>

<style scoped>
.mcp-result {
  min-width: 0;
  max-width: 100%;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.mcp-result-toolbar {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.mcp-toolbar-info {
  flex: 1;
  min-width: 200px;
}
.mcp-result-title {
  font-size: 14px;
  font-weight: 600;
  color: #111827;
}
.mcp-result-summary {
  margin-top: 3px;
  font-size: 12.5px;
  line-height: 1.55;
  color: #4b5563;
}
.mcp-mode-switcher {
  flex-shrink: 0;
}
.mcp-kpi-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
  gap: 8px;
}
.mcp-kpi-card {
  padding: 10px 12px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-left: 3px solid #3b82f6;
}
.mcp-kpi-card.good { border-left-color: #10b981; }
.mcp-kpi-card.warn { border-left-color: #f59e0b; }
.mcp-kpi-card.danger { border-left-color: #ef4444; }
.mcp-kpi-label {
  font-size: 11.5px;
  color: #6b7280;
}
.mcp-kpi-val {
  margin-top: 4px;
  font-size: 19px;
  font-weight: 700;
  color: #111827;
}
.mcp-kpi-row.large .mcp-kpi-val {
  font-size: 26px;
}
.mcp-kpi-val small {
  font-size: 12px;
  font-weight: 500;
  color: #6b7280;
}
.mcp-chart {
  width: 100%;
  height: 260px;
  background: #fff;
  border: 1px solid #eef2f6;
  border-radius: 8px;
  padding: 6px;
}
.mcp-map-box {
  width: 100%;
  height: 320px;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid #e5e7eb;
}
.mcp-table-collapse {
  font-size: 12.5px;
  color: #4b5563;
  background: #fff;
  border: 1px solid #eef2f6;
  border-radius: 8px;
  padding: 8px 10px;
}
.mcp-table-collapse summary {
  cursor: pointer;
  font-weight: 500;
  color: #2563eb;
}
.mcp-kv {
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: #fff;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #eef2f6;
}
.mcp-kv-row {
  display: flex;
  gap: 12px;
  font-size: 13px;
  line-height: 1.6;
}
.mcp-kv-key {
  flex: 0 0 130px;
  color: #6b7280;
  word-break: break-all;
}
.mcp-kv-val {
  flex: 1;
  min-width: 0;
  color: #111827;
  word-break: break-all;
}
.mcp-json-pre {
  margin: 0;
  padding: 10px 12px;
  max-height: 300px;
  overflow: auto;
  border-radius: 8px;
  background: #0f172a;
  color: #e2e8f0;
  font-size: 12px;
  line-height: 1.5;
}
.mcp-text {
  font-size: 13px;
  line-height: 1.7;
  color: #374151;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
