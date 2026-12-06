<template>
  <div class="mcp-result">
    <!-- 结构化结果：对象数组 → 表格 + 图表 -->
    <template v-if="rows.length">
      <div v-if="chartOption" ref="chartRef" class="mcp-chart"></div>
      <el-table :data="rows" size="small" border max-height="280">
        <el-table-column
          v-for="col in columns"
          :key="col"
          :prop="col"
          :label="col"
          min-width="120"
          show-overflow-tooltip
        />
      </el-table>
    </template>
    <!-- 对象 → 键值对 -->
    <div v-else-if="kvEntries.length" class="mcp-kv">
      <div v-for="entry in kvEntries" :key="entry.key" class="mcp-kv-row">
        <span class="mcp-kv-key">{{ entry.key }}</span>
        <span class="mcp-kv-val">{{ entry.value }}</span>
      </div>
    </div>
    <!-- 标量/文本 -->
    <div v-else class="mcp-text">{{ displayText }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch, nextTick } from 'vue'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, PieChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent, TitleComponent } from 'echarts/components'
import * as echarts from 'echarts/core'

use([CanvasRenderer, BarChart, PieChart, LineChart, GridComponent, TooltipComponent, LegendComponent, TitleComponent])

const props = withDefaults(defineProps<{
  data?: any
  text?: string
}>(), {
  data: undefined,
  text: ''
})

const chartRef = ref<HTMLDivElement | null>(null)
let chartInstance: echarts.ECharts | null = null

// 归一化：优先取 structured，其次 data 本身
const normalized = computed<any>(() => {
  if (props.data && typeof props.data === 'object') return props.data
  return null
})

// 对象数组 → 表格行
const rows = computed<any[]>(() => {
  const d = normalized.value
  if (Array.isArray(d)) {
    const items = d.filter(item => item && typeof item === 'object' && !Array.isArray(item))
    return items.map(item => flattenRow(item))
  }
  // 形如 {list:[...], rows:[...], items:[...]}
  if (d && typeof d === 'object') {
    const arr = d.list ?? d.rows ?? d.items ?? d.data
    if (Array.isArray(arr)) return arr.filter(x => x && typeof x === 'object').map(flattenRow)
  }
  return []
})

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

const columns = computed<string[]>(() => {
  if (!rows.value.length) return []
  const keys = new Set<string>()
  rows.value.forEach(r => Object.keys(r).forEach(k => keys.add(k)))
  return Array.from(keys)
})

const kvEntries = computed<Array<{ key: string; value: string }>>(() => {
  const d = normalized.value
  if (d && typeof d === 'object' && !Array.isArray(d) && !rows.value.length) {
    return Object.entries(d)
      .filter(([k]) => k !== 'list' && k !== 'rows' && k !== 'items' && k !== 'data')
      .map(([k, v]) => ({ key: k, value: formatScalar(v) }))
  }
  return []
})

function formatScalar(v: any): string {
  if (v === null || v === undefined) return ''
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

const displayText = computed(() => {
  if (props.text) return props.text
  const d = props.data
  if (d === null || d === undefined) return ''
  if (typeof d === 'object') return JSON.stringify(d, null, 2)
  return String(d)
})

// 图表配置：对象数组 + 至少一列数值 → 柱图
const chartOption = computed<any>(() => {
  if (!rows.value.length) return null
  const cols = columns.value
  // 第一个非数值列作为 x 轴，其余数值列作为系列
  const numericCols = cols.filter(c => rows.value.every(r => isNumeric(r[c])))
  if (!numericCols.length) return null
  const categoryCol = cols.find(c => !numericCols.includes(c)) || cols[0]
  const series = numericCols.slice(0, 5).map(c => ({
    name: c,
    type: 'bar',
    data: rows.value.map(r => (r[c] === null || r[c] === undefined ? 0 : Number(r[c]))),
    barMaxWidth: 40
  }))
  return {
    tooltip: { trigger: 'axis' },
    legend: { bottom: 0 },
    grid: { left: 40, right: 20, top: 30, bottom: 50 },
    xAxis: { type: 'category', data: rows.value.map(r => String(r[categoryCol] ?? '')) },
    yAxis: { type: 'value' },
    series
  }
})

function isNumeric(v: any): boolean {
  if (v === null || v === undefined || v === '') return false
  return !Number.isNaN(Number(v))
}

const renderChart = () => {
  nextTick(() => {
    if (!chartRef.value) return
    if (!chartInstance) chartInstance = echarts.init(chartRef.value)
    chartInstance.setOption(chartOption.value || {}, true)
    chartInstance.resize()
  })
}

onMounted(renderChart)
watch(chartOption, renderChart)
</script>

<style scoped>
.mcp-result {
  min-width: 0;
  max-width: 100%;
}
.mcp-chart {
  width: 100%;
  height: 220px;
  margin-bottom: 12px;
}
.mcp-kv {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.mcp-kv-row {
  display: flex;
  gap: 12px;
  font-size: 13px;
  line-height: 1.6;
}
.mcp-kv-key {
  flex: 0 0 120px;
  color: #6b7280;
  word-break: break-all;
}
.mcp-kv-val {
  flex: 1;
  min-width: 0;
  color: #111827;
  word-break: break-all;
}
.mcp-text {
  font-size: 13px;
  line-height: 1.7;
  color: #374151;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
