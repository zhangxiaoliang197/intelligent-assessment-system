<template>
  <div class="topic-board">
    <div v-if="!blocks.length" class="topic-empty">
      <el-icon :size="40" color="#cbd5e1"><DataAnalysis /></el-icon>
      <p>右侧将实时展示你定制的可视化板块</p>
      <span>在左侧输入，例如「展示红方各基地战备完好率柱状图」</span>
    </div>
    <div v-else class="topic-grid">
      <div v-for="block in blocks" :key="block.id" class="topic-block" :class="`block-${block.type}`">
        <div class="topic-block-head">
          <span class="topic-block-title">{{ block.title }}</span>
          <el-button v-if="!readonly" link size="small" type="danger" :icon="Delete" @click="$emit('remove', block.id)" />
        </div>

        <!-- 指标卡 -->
        <div v-if="block.type === 'metric'" class="block-metric">
          <div class="metric-value">{{ block.value }}<small v-if="block.unit"> {{ block.unit }}</small></div>
          <div v-if="block.extra" class="metric-extra">{{ block.extra }}</div>
        </div>

        <!-- 表格 -->
        <el-table v-else-if="block.type === 'table'" :data="block.rows || []" size="small" border max-height="260">
          <el-table-column
            v-for="col in block.columns"
            :key="col"
            :prop="col"
            :label="col"
            min-width="110"
            show-overflow-tooltip
          />
        </el-table>

        <!-- 图表（柱/折线/饼） -->
        <div v-else-if="['bar', 'line', 'pie'].includes(block.type)" class="block-chart" :ref="el => setChartRef(block.id, el)"></div>

        <!-- 地图态势 -->
        <div v-else-if="block.type === 'map'" class="block-map">
          <GeoMap
            v-if="hasMapData(block)"
            :points="block.geoPoints || []"
            :routes="block.routes || []"
            :areas="block.areas || []"
            :circles="block.circles || []"
          />
          <div v-else class="map-hint">{{ block.hint || '暂无地理数据' }}</div>
        </div>

        <!-- 文本 -->
        <div v-else class="block-text">{{ block.text }}</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { nextTick, onMounted, watch } from 'vue'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart, PieChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent, TitleComponent } from 'echarts/components'
import * as echarts from 'echarts/core'
import { DataAnalysis, Delete } from '@element-plus/icons-vue'
import GeoMap from '@/components/GeoMap.vue'

use([CanvasRenderer, BarChart, PieChart, LineChart, GridComponent, TooltipComponent, LegendComponent, TitleComponent])

const props = withDefaults(defineProps<{ blocks: any[]; readonly?: boolean }>(), { readonly: false })
defineEmits<{ (e: 'remove', id: string): void }>()

const chartInstances = new Map<string, echarts.ECharts>()

function hasMapData(block: any): boolean {
  return !!(block.geoPoints?.length || block.routes?.length || block.areas?.length || block.circles?.length)
}

function setChartRef(id: string, el: any) {
  if (!el) {
    chartInstances.get(id)?.dispose()
    chartInstances.delete(id)
    return
  }
  const block = props.blocks.find(b => b.id === id)
  if (!block) return
  const option = buildChartOption(block)
  if (!option) return
  let instance = chartInstances.get(id)
  if (!instance) {
    instance = echarts.init(el)
    chartInstances.set(id, instance)
  }
  instance.setOption(option, true)
}

function buildChartOption(block: any): any {
  const rows = block.rows || []
  const config = block.config || {}
  const xField = config.xField || '基地'
  const yField = config.yField || '数值'
  const unit = config.unit || ''
  if (!rows.length) return null

  if (block.type === 'pie') {
    return {
      tooltip: { trigger: 'item', formatter: `{b}: {c}${unit} ({d}%)` },
      legend: { bottom: 0 },
      series: [{
        type: 'pie',
        radius: ['40%', '68%'],
        data: rows.map((r: any) => ({ name: String(r[xField] ?? ''), value: Number(r[yField] ?? 0) }))
      }]
    }
  }

  const chartType = block.type === 'line' ? 'line' : 'bar'
  return {
    tooltip: { trigger: 'axis', valueFormatter: (v: any) => `${v}${unit}` },
    grid: { left: 44, right: 20, top: 30, bottom: 40 },
    xAxis: { type: 'category', data: rows.map((r: any) => String(r[xField] ?? '')), axisLabel: { rotate: rows.length > 5 ? 25 : 0 } },
    yAxis: { type: 'value' },
    series: [{
      type: chartType,
      data: rows.map((r: any) => Number(r[yField] ?? 0)),
      barMaxWidth: 40,
      smooth: chartType === 'line'
    }]
  }
}

const renderAll = () => {
  nextTick(() => {
    props.blocks.forEach(block => {
      if (!['bar', 'line', 'pie'].includes(block.type)) return
      const instance = chartInstances.get(block.id)
      if (instance) instance.setOption(buildChartOption(block) || {}, true)
    })
  })
}

onMounted(renderAll)
watch(() => props.blocks.map(b => b.id), renderAll)
watch(() => props.blocks, renderAll, { deep: true })
</script>

<style scoped>
.topic-board { min-width: 0; max-width: 100%; height: 100%; overflow-y: auto; }
.topic-empty { height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: #94a3b8; text-align: center; }
.topic-empty p { margin: 0; font-size: 14px; color: #64748b; }
.topic-empty span { font-size: 12px; color: #94a3b8; }
.topic-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; padding: 4px; }
.topic-block { min-width: 0; border: 1px solid #e5e7eb; border-radius: 12px; background: #fff; padding: 12px 14px; box-shadow: 0 1px 3px rgba(17,24,39,.04); }
.topic-block-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
.topic-block-title { font-size: 13px; font-weight: 600; color: #111827; }
.block-metric { display: flex; flex-direction: column; gap: 4px; padding: 8px 0; }
.metric-value { font-size: 30px; font-weight: 700; color: #1d4ed8; line-height: 1; }
.metric-value small { font-size: 13px; font-weight: 500; color: #6b7280; }
.metric-extra { font-size: 12px; color: #6b7280; }
.block-chart { width: 100%; height: 240px; }
.block-map { width: 100%; height: 260px; border-radius: 8px; overflow: hidden; }
.map-hint { height: 100%; display: flex; align-items: center; justify-content: center; color: #94a3b8; font-size: 12px; }
.block-text { font-size: 13px; line-height: 1.7; color: #374151; white-space: pre-wrap; }
@media (max-width: 900px) {
  .topic-grid { grid-template-columns: 1fr; }
}
</style>
