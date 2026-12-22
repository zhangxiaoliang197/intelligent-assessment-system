<template>
  <el-dialog
    v-model="visible"
    :title="`数据集注解：${datasetTitle}`"
    width="92%"
    top="4vh"
    destroy-on-close
    class="wf-dialog"
    @closed="reset"
  >
    <div class="wf-meta">
      <span>数据源：<b>{{ databaseName }}</b></span>
      <span>数据表：<b>{{ dataset?.tableName || '-' }}</b></span>
      <span>字段：<b>{{ columns.length }}</b></span>
      <span>当前状态：<b>{{ validatedText }}</b></span>
      <el-tag v-if="structureError" type="warning" size="small">{{ structureError }}</el-tag>
    </div>

    <!-- 注解：单页，修改后点右下角「应用」 -->
    <div class="wf-body">
      <div class="wf-left">
        <!-- 数据集级信息：描述 + 语义注解（整表级，非单个字段） -->
        <div class="ds-meta-card">
          <div class="ds-meta-head">
            <span class="ds-meta-title">数据集信息</span>
            <span class="wf-hint">整表级 · 首次进入自动 AI 补充缺失项</span>
            <el-button size="small" text type="primary" :loading="dsAiSuggesting"
                       @click="autoSuggestDataset()">AI 补充</el-button>
          </div>
          <div class="ds-meta-row">
            <label class="ds-meta-label">描述</label>
            <el-input v-model="dsDescription" size="small" type="textarea" :rows="2"
                      placeholder="这张表记录什么业务事实（如：红蓝双方飞机逐点航迹明细）" />
          </div>
          <div class="ds-meta-row ds-meta-grid">
            <label class="ds-meta-label">实体大类</label>
            <el-select v-model="dsSemantic.entityKind" size="small" clearable placeholder="未设置">
              <el-option v-for="e in ENTITY_KIND_OPTIONS" :key="e.value" :label="e.label" :value="e.value" />
            </el-select>
            <label class="ds-meta-label">默认符号</label>
            <el-select v-model="dsSemantic.symbolDefault" size="small" clearable placeholder="默认">
              <el-option-group v-for="g in SYMBOL_GROUPS" :key="g.key" :label="g.label">
                <el-option v-for="s in g.options" :key="s.value" :label="s.label" :value="s.value" />
              </el-option-group>
            </el-select>
          </div>
          <div class="ds-meta-row ds-meta-grid">
            <label class="ds-meta-label">轨迹几何</label>
            <el-select v-model="dsSemantic.pathSpec.mode" size="small" placeholder="不启用">
              <el-option v-for="m in PATH_MODE_OPTIONS" :key="m.value" :label="m.label" :value="m.value" />
            </el-select>
            <template v-if="dsSemantic.pathSpec.mode && dsSemantic.pathSpec.mode !== 'from_to'">
              <label class="ds-meta-label">几何列</label>
              <el-select v-model="dsSemantic.pathSpec.column" size="small" clearable filterable
                         placeholder="含轨迹的 JSON/WKT/GeoJSON 列">
                <el-option v-for="c in columnNames" :key="c" :label="c" :value="c" />
              </el-select>
            </template>
            <template v-if="dsSemantic.pathSpec.mode === 'json_array'">
              <label class="ds-meta-label">经度键</label>
              <el-input v-model="dsSemantic.pathSpec.pointKeys.lng" size="small"
                        placeholder="自动识别" style="width:120px" />
              <label class="ds-meta-label">纬度键</label>
              <el-input v-model="dsSemantic.pathSpec.pointKeys.lat" size="small"
                        placeholder="自动识别" style="width:120px" />
            </template>
          </div>
          <div v-if="dsAiSuggesting" class="wf-hint">AI 正在补充数据集描述与语义…</div>
        </div>
        <el-alert v-if="meaningHint" :title="meaningHint" type="info" :closable="false"
                  show-icon style="margin-bottom:8px" />
        <div class="wf-toolbar">
          <el-input v-model="fieldKeyword" size="small" placeholder="搜索字段/含义/备注"
                    clearable style="width:180px" />
          <el-radio-group v-model="fieldFilter" size="small">
            <el-radio-button label="all">全部字段</el-radio-button>
            <el-radio-button label="focus">需关注</el-radio-button>
          </el-radio-group>
          <el-button size="small" :loading="meaningSuggesting" @click="refreshMeanings">
            AI 补充缺失含义/角色
          </el-button>
          <el-button size="small" :loading="loading" @click="loadStructure">刷新表结构</el-button>
          <el-switch v-model="showAdvancedMapping" size="small" active-text="高级：值映射"
                     style="margin-left:auto" />
          <span v-if="meaningSuggesting" class="wf-hint">AI 正在根据字段名、现有含义与真实取值补充缺失含义/角色…</span>
          <span v-else-if="profileLoading" class="wf-hint">正在采样取值范围与数据示例…</span>
        </div>
        <el-table :data="visibleColumns" row-key="columnName" size="small" stripe max-height="470" class="wf-table">
          <el-table-column label="原始字段" width="160">
            <template #default="{ row }">
              <div style="display:flex;align-items:center;gap:4px">
                <span>{{ row.columnName }}</span>
                <el-tooltip v-if="columnWarningText(row)" :content="columnWarningText(row)" placement="top">
                  <span class="wf-warn" style="cursor:help">!</span>
                </el-tooltip>
              </div>
              <div class="wf-hint">{{ row.comment }}</div>
            </template>
          </el-table-column>
          <el-table-column prop="dataType" label="数据类型" width="110" />
          <el-table-column label="取值范围" width="170">
            <template #default="{ row }">
              <el-input v-model="row.valueRange" size="small" placeholder="采样取值/可修改"
                        @input="onRangeInput(row)" />
            </template>
          </el-table-column>
          <el-table-column label="数据示例" width="170">
            <template #default="{ row }">
              <el-input v-model="row.dataSample" size="small" placeholder="采样示例/可修改"
                        @input="onSampleInput(row)" />
            </template>
          </el-table-column>
          <el-table-column label="备注（字段解释、适用符号等）" min-width="270">
            <template #default="{ row }">
              <div class="wf-note-cell">
                <el-input v-model="row.businessMeaning" size="small" placeholder="字段解释（AI / Excel / 人工）"
                          @input="onMeaningInput(row)" />
                <div class="wf-note-line">
                  <el-select v-model="row.symbol" size="small" clearable placeholder="适用符号"
                             style="width:128px" @change="onSymbolChange(row)">
                    <el-option-group v-for="g in SYMBOL_GROUPS" :key="g.key" :label="g.label">
                      <el-option v-for="s in g.options" :key="s.value" :label="s.label" :value="s.value" />
                    </el-option-group>
                  </el-select>
                  <el-input v-model="row.annotation" size="small" placeholder="补充备注（可选）"
                            @input="onRemarkInput(row)" />
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column v-if="showMappingColumn" label="值映射" width="90">
            <template #default="{ row }">
              <el-button v-if="isMappingCandidate(row)" size="small" text type="primary" @click="openMapping(row)">
                编辑<template v-if="Object.keys(row.values).length">（{{ Object.keys(row.values).length }}）</template>
              </el-button>
              <span v-else class="wf-hint">不适用</span>
            </template>
          </el-table-column>
          <el-table-column label="身份" width="250">
            <template #default="{ row }">
              <div class="wf-identity-cell" :title="roleDesc(row.role)">
                <el-select v-model="row.identity" size="small" clearable placeholder="未设置"
                           style="width:92px" @change="onIdentityChange(row)">
                  <el-option v-for="i in IDENTITY_OPTIONS" :key="i.value" :label="i.label" :value="i.value" />
                </el-select>
                <el-select v-if="identitySubtypes(row.identity).length" v-model="row.roleSubtype" size="small"
                           placeholder="细分" style="width:92px" @change="onRoleSubtypeChange(row)">
                  <el-option v-for="s in identitySubtypes(row.identity)" :key="s.role || 'none'"
                             :label="s.label" :value="s.role" />
                </el-select>
                <el-select v-if="row.role === 'radius'" v-model="row.radiusKind" size="small"
                           clearable placeholder="圈类型" style="width:84px" @change="onRoleChange(row)">
                  <el-option label="打击范围" value="strike" />
                  <el-option label="侦察范围" value="recon" />
                </el-select>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="来源" width="86">
            <template #default="{ row }">
              <el-tag size="small" effect="plain" :type="sourceTagType(rowSource(row))"
                      :title="rowSource(row) === 'ai' ? (row.aiReason || 'AI 依据未记录') : ''">
                {{ sourceLabel(rowSource(row)) }}
              </el-tag>
            </template>
          </el-table-column>
        </el-table>
        <el-empty v-if="!visibleColumns.length" description="没有匹配的字段，可清空搜索或切换「全部字段」" :image-size="60" />
      </div>

    </div>

    <!-- 值映射编辑弹窗 -->
    <el-dialog v-model="mappingVisible" :title="`值映射：${mappingColumn?.columnName || ''}`" width="560px"
               append-to-body>
      <div class="wf-hint" style="margin-bottom:8px">
        原始值必须来自真实数据；含义用于页面展示与筛选。左列可编辑，右列必填。
      </div>
      <div v-if="mappingColumn?.sampled?.length" class="wf-samples">
        真实采样：
        <el-tag v-for="v in mappingColumn.sampled" :key="v" size="small" class="wf-sample-tag"
                @click="addMappingRow(v)">{{ v }}</el-tag>
      </div>
      <el-table :data="mappingRows" size="small" max-height="260">
        <el-table-column label="原始值" width="200">
          <template #default="{ row }">
            <el-input v-model="row.raw" size="small" placeholder="如 红方" />
          </template>
        </el-table-column>
        <el-table-column label="含义" min-width="180">
          <template #default="{ row }">
            <el-input v-model="row.label" size="small" placeholder="如 我方" />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="70">
          <template #default="{ $index }">
            <el-button size="small" text type="danger" @click="mappingRows.splice($index, 1)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="wf-toolbar" style="margin-top:8px">
        <el-button size="small" @click="mappingRows.push({ raw: '', label: '' })">新增一行</el-button>
        <el-button v-for="preset in MAPPING_PRESETS" :key="preset" size="small" plain
                   @click="addMappingRow(preset)">{{ preset }}</el-button>
      </div>
      <template #footer>
        <el-button size="small" @click="mappingVisible = false">取消</el-button>
        <el-button size="small" type="primary" @click="applyMapping">确定</el-button>
      </template>
    </el-dialog>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="saveAll">应用</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
// 数据集注解工作流：3 步（识别可跳过）→ 注解 → 校验保存。
// 打开时不自动调用 AI；AI 建议只写入本地表单，不直接生效。
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '@/services/api'
import { SYMBOL_GROUPS, ENTITY_KIND_OPTIONS } from '@/utils/symbolCatalog'

const props = defineProps<{
  modelValue: boolean
  dataset: any
  databases?: any[]
}>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved'): void
}>()

// ── 常量：与 semantic-schema.json 保持一致 ──
const ROLE_OPTIONS = [
  { label: '标识', value: 'id', desc: '唯一标识列：用于分组、去重与航迹拆分（如设备编号、目标 ID）' },
  { label: '名称', value: 'name', desc: '可读名称列：图上标注与图例展示用（如呼号、目标名称）' },
  { label: '时间', value: 'time', desc: '事件时间列：时间轴与回放按它排序聚合' },
  { label: '经度', value: 'lng', desc: '经度坐标：地图定位必需，取值一般在 -180 ~ 180；支持多组成对标注（如 origin_lng/origin_lat、dest_lng/dest_lat）' },
  { label: '纬度', value: 'lat', desc: '纬度坐标：地图定位必需，取值一般在 -90 ~ 90；支持多组成对标注，须与经度数量相等且前缀一致' },
  { label: '半径', value: 'radius', desc: '半径/覆盖范围（公里）：用于绘制能力圈、打击圈' },
  { label: '序号', value: 'seq', desc: '航迹点序号：同一实体按它排序串成航线' },
  { label: '度量', value: 'measure', desc: '数值度量：可聚合的指标值（如得分、数量、命中率）' },
  { label: '维度', value: 'dimension', desc: '分类维度：用于分组统计的枚举/文本列（如类型、区域）' },
  { label: '阵营', value: 'faction', desc: '阵营/归属列：敌我、合作方等互斥分组，用于配色与筛选条' },
  { label: '状态', value: 'status', desc: '状态列：映射为正常/告警/故障等三态视觉角标' },
  { label: '高度', value: 'altitude', desc: '高度列：态势整形时用于符号与信息展示' },
  { label: '速度', value: 'speed', desc: '速度列：态势整形时用于符号与信息展示' },
  { label: '航向', value: 'heading', desc: '航向角列：态势整形时用于符号朝向' },
  { label: '轨迹几何', value: 'path', desc: '轨迹几何列：JSON 点数组 / WKT / GeoJSON 线，一行一条轨迹' },
]

/**
 * 界面「身份」主选项（严格 7 项）及细分映射。
 * 底层 semanticJson.role 仍写旧 15 个机器角色，保证既有校验与下游取数逻辑不变。
 */
interface IdentitySubtype { label: string; role: string }
interface IdentityOption { label: string; value: string; role?: string; subtypes?: IdentitySubtype[] }

const IDENTITY_OPTIONS: IdentityOption[] = [
  { label: '主键', value: 'id', role: 'id' },
  { label: '名称', value: 'name', role: 'name' },
  {
    label: '度量', value: 'measure',
    subtypes: [
      { label: '度量', role: 'measure' },
      { label: '高度', role: 'altitude' },
      { label: '速度', role: 'speed' },
      { label: '航向', role: 'heading' },
    ],
  },
  {
    label: '位置', value: 'location',
    subtypes: [
      { label: '经度', role: 'lng' },
      { label: '纬度', role: 'lat' },
      { label: '半径', role: 'radius' },
      { label: '轨迹几何', role: 'path' },
    ],
  },
  { label: '时间', value: 'time', role: 'time' },
  {
    label: '类型', value: 'type',
    subtypes: [
      { label: '维度', role: 'dimension' },
      { label: '阵营', role: 'faction' },
      { label: '状态', role: 'status' },
    ],
  },
  {
    label: '其它', value: 'other',
    subtypes: [
      { label: '无', role: 'none' },
      { label: '序号', role: 'seq' },
    ],
  },
]

/** 旧机器角色 → 界面身份（空角色不设置身份）。 */
const ROLE_TO_IDENTITY: Record<string, string> = {
  id: 'id',
  name: 'name',
  measure: 'measure', altitude: 'measure', speed: 'measure', heading: 'measure',
  lng: 'location', lat: 'location', radius: 'location', path: 'location',
  time: 'time',
  dimension: 'type', faction: 'type', status: 'type',
  seq: 'other',
}

const MAPPING_PRESETS = ['红方', '蓝方', '我方', '敌方', '中立', '未知']

/** 数据集级「轨迹几何」解析方式（一行一条轨迹） */
const PATH_MODE_OPTIONS = [
  { label: '不启用', value: '' },
  { label: 'JSON 点数组', value: 'json_array' },
  { label: 'WKT 线', value: 'wkt' },
  { label: 'GeoJSON 线', value: 'geojson' },
  { label: '起终点连线', value: 'from_to' },
]

interface ColumnRow {
  columnName: string
  dataType: string
  comment: string
  isPrimaryKey: boolean
  isNullable: boolean
  annotation: string
  businessMeaning: string
  /** 持久化来源：manual / excel / ai / 空 */
  meaningSource: string
  /** 各单元格来源（用于汇总行级来源）：ai / manual / 空 */
  meaningOrigin: string
  roleOrigin: string
  symbolOrigin: string
  remarkOrigin: string
  mappingOrigin: string
  rangeOrigin: string
  sampleOrigin: string
  /** AI 补充时的依据（展示用，不落库） */
  aiReason: string
  dataCategory: string
  /** 取值范围 / 数据示例（未人工修改时展示实时采样值） */
  valueRange: string
  dataSample: string
  rangeCustom: boolean
  sampleCustom: boolean
  /** 界面身份（7 值）与细分，均由 role 反推 */
  identity: string
  roleSubtype: string
  role: string
  /** 半径类型（仅 role=radius）：strike / recon / 空 */
  radiusKind: string
  symbol: string
  values: Record<string, string>
  synonyms: Record<string, string>
  rawSemantic: Record<string, any>
  rawSemanticText: string
  dirty: boolean
  sampled: string[]
}

// ── 基础状态 ──
const loading = ref(false)
const structureError = ref('')
const columns = ref<ColumnRow[]>([])
/** 数据集级描述（整表级，独立于字段注解） */
const dsDescription = ref('')
/** 数据集级语义注解（对应数据集 semanticJson） */
const dsSemantic = ref<any>({
  entityKind: '', symbolDefault: '', trackGroupKey: [] as string[],
  eventTimeColumn: '', geometry: { lngColumn: '', latColumn: '', radiusColumn: '' },
  pathSpec: { mode: '', column: '' },
})
/** 原始数据集语义：保存时保留表单未覆盖的键（如 valueStyles），避免被清掉 */
const dsRawSemantic = ref<Record<string, any>>({})
const dsAiSuggesting = ref(false)
const columnNames = computed(() => columns.value.map((c) => c.columnName))
const datasetTitle = computed(() => props.dataset?.name || props.dataset?.tableName || '')
const databaseName = computed(() => {
  const db = (props.databases || []).find((d: any) => d.id === props.dataset?.databaseId)
  return db?.name || props.dataset?.databaseId || '未关联'
})
const validatedText = computed(() => {
  const at = props.dataset?.annotationValidatedAt
  return at ? `已校验 ${String(at).replace('T', ' ').slice(5, 16)}` : '未校验'
})

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

// ── 字段筛选 ──
const fieldFilter = ref<'focus' | 'all'>('all')
/** 字段/含义关键字过滤 */
const fieldKeyword = ref('')
/** AI 含义补充进行中（不阻塞表格渲染） */
const meaningSuggesting = ref(false)
const autoSuggested = ref(false)
/** 列画像采样（取值范围/数据示例）进行中，不阻塞注解与保存 */
const profileLoading = ref(false)
/** AI 无法补充时的轻提示（如未配置大模型） */
const meaningHint = ref('')
/** 高级项：值映射默认隐藏，仅枚举候选列或已配置过时展示 */
const showAdvancedMapping = ref(false)
const hasAnyMapping = computed(() =>
  columns.value.some((c) => Object.keys(c.values || {}).length || Object.keys(c.synonyms || {}).length))
const showMappingColumn = computed(() => showAdvancedMapping.value || hasAnyMapping.value)

// ── 保存状态 ──
const saving = ref(false)

// ── 值映射弹窗 ──
const mappingVisible = ref(false)
const mappingColumn = ref<ColumnRow | null>(null)
const mappingRows = ref<Array<{ raw: string; label: string }>>([])

// ── 工具函数 ──
function safeParse(raw: any): Record<string, any> {
  if (!raw) return {}
  if (typeof raw === 'object') return raw as Record<string, any>
  try {
    const parsed = JSON.parse(String(raw))
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
  } catch {
    return {}
  }
}

function reset() {
  loading.value = false
  structureError.value = ''
  columns.value = []
  fieldFilter.value = 'all'
  fieldKeyword.value = ''
  meaningSuggesting.value = false
  autoSuggested.value = false
  meaningHint.value = ''
  showAdvancedMapping.value = false
  mappingVisible.value = false
  mappingColumn.value = null
  mappingRows.value = []
  dsAiSuggesting.value = false
  profileLoading.value = false
}

// ── 数据集级：描述 + 语义注解 ──
function initDatasetMeta() {
  dsDescription.value = String(props.dataset?.description || '')
  const parsed = safeParse(props.dataset?.semanticJson)
  dsRawSemantic.value = parsed
  const geo = (parsed.geometry && typeof parsed.geometry === 'object') ? parsed.geometry : {}
  const ps = (parsed.pathSpec && typeof parsed.pathSpec === 'object') ? parsed.pathSpec : {}
  dsSemantic.value = {
    entityKind: String(parsed.entityKind || ''),
    symbolDefault: String(parsed.symbolDefault || ''),
    trackGroupKey: Array.isArray(parsed.trackGroupKey) ? [...parsed.trackGroupKey] : [],
    eventTimeColumn: String(parsed.eventTimeColumn || ''),
    geometry: {
      lngColumn: String(geo.lngColumn || ''),
      latColumn: String(geo.latColumn || ''),
      radiusColumn: String(geo.radiusColumn || ''),
    },
    pathSpec: {
      mode: String(ps.mode || ''),
      column: String(ps.column || ''),
      pointKeys: {
        lng: String(ps.pointKeys?.lng || ''),
        lat: String(ps.pointKeys?.lat || ''),
      },
      fromPairIndex: Number.isInteger(ps.fromPairIndex) ? ps.fromPairIndex : null,
      toPairIndex: Number.isInteger(ps.toPairIndex) ? ps.toPairIndex : null,
    },
  }
}

/** 当前是否已有任意数据集级语义（用于判断是否需要 AI 补充） */
function hasDatasetSemantic(): boolean {
  const s = dsSemantic.value
  return !!(s.entityKind || s.symbolDefault || s.eventTimeColumn
    || (s.trackGroupKey && s.trackGroupKey.length)
    || s.geometry?.lngColumn || s.geometry?.latColumn || s.geometry?.radiusColumn
    || s.pathSpec?.mode)
}

/** 只填充空字段，绝不覆盖已有值；列名必须真实存在（防 AI 编造列） */
function applyDatasetSemantic(parsed: Record<string, any>) {
  if (!parsed || typeof parsed !== 'object') return
  const s = dsSemantic.value
  const resolveCol = (name: any): string => {
    const target = String(name || '').trim().toLowerCase()
    if (!target) return ''
    return columnNames.value.find((c) => c.toLowerCase() === target) || ''
  }
  if (!s.entityKind && parsed.entityKind) s.entityKind = String(parsed.entityKind)
  if (!s.symbolDefault && parsed.symbolDefault) s.symbolDefault = String(parsed.symbolDefault)
  if (!s.eventTimeColumn) s.eventTimeColumn = resolveCol(parsed.eventTimeColumn)
  if (!s.trackGroupKey || !s.trackGroupKey.length) {
    if (Array.isArray(parsed.trackGroupKey)) {
      s.trackGroupKey = parsed.trackGroupKey.map(resolveCol).filter(Boolean)
    }
  }
  const geo = parsed.geometry && typeof parsed.geometry === 'object' ? parsed.geometry : {}
  if (!s.geometry.lngColumn) s.geometry.lngColumn = resolveCol(geo.lngColumn)
  if (!s.geometry.latColumn) s.geometry.latColumn = resolveCol(geo.latColumn)
  if (!s.geometry.radiusColumn) s.geometry.radiusColumn = resolveCol(geo.radiusColumn)
  // 轨迹几何建议：只填空值，列名必须真实存在（防 AI 编造列）
  const ps = parsed.pathSpec && typeof parsed.pathSpec === 'object' ? parsed.pathSpec : {}
  if (!s.pathSpec.mode && ps.mode) {
    const known = PATH_MODE_OPTIONS.some((m) => m.value === String(ps.mode))
    if (known) {
      s.pathSpec.mode = String(ps.mode)
      s.pathSpec.column = resolveCol(ps.column)
      const keys = ps.pointKeys && typeof ps.pointKeys === 'object' ? ps.pointKeys : {}
      s.pathSpec.pointKeys.lng = String(keys.lng || '')
      s.pathSpec.pointKeys.lat = String(keys.lat || '')
    }
  }
}

/** 组装非空的数据集级 semanticJson 对象 */
function buildDatasetSemantic(): Record<string, any> {
  const s = dsSemantic.value
  // 以原始语义为基底，保留表单未维护的键（如 valueStyles），再覆盖本表单负责的键
  const out: Record<string, any> = { ...dsRawSemantic.value }
  ;['entityKind', 'symbolDefault', 'trackGroupKey', 'eventTimeColumn', 'geometry', 'pathSpec']
    .forEach((key) => { delete out[key] })
  if (s.entityKind) out.entityKind = s.entityKind
  if (s.symbolDefault) out.symbolDefault = s.symbolDefault
  if (Array.isArray(s.trackGroupKey) && s.trackGroupKey.length) {
    out.trackGroupKey = s.trackGroupKey.filter(Boolean)
  }
  if (s.eventTimeColumn) out.eventTimeColumn = s.eventTimeColumn
  const geo: Record<string, any> = {}
  if (s.geometry?.lngColumn) geo.lngColumn = s.geometry.lngColumn
  if (s.geometry?.latColumn) geo.latColumn = s.geometry.latColumn
  if (s.geometry?.radiusColumn) geo.radiusColumn = s.geometry.radiusColumn
  if (Object.keys(geo).length) out.geometry = geo
  const ps = s.pathSpec || {}
  if (ps.mode) {
    const spec: Record<string, any> = { mode: ps.mode }
    if (ps.mode !== 'from_to' && ps.column) spec.column = ps.column
    // 点对象键名映射：仅 JSON 点数组有意义；空值不写，走自动识别
    if (ps.mode === 'json_array') {
      const keys: Record<string, any> = {}
      if (ps.pointKeys?.lng) keys.lng = ps.pointKeys.lng
      if (ps.pointKeys?.lat) keys.lat = ps.pointKeys.lat
      if (Object.keys(keys).length) spec.pointKeys = keys
    }
    if (ps.mode === 'from_to') {
      if (Number.isInteger(ps.fromPairIndex)) spec.fromPairIndex = ps.fromPairIndex
      if (Number.isInteger(ps.toPairIndex)) spec.toPairIndex = ps.toPairIndex
    }
    out.pathSpec = spec
  }
  return out
}

/** 首次进入/手动：AI 补充缺失的数据集描述与语义（只填空，不覆盖） */
async function autoSuggestDataset() {
  const id = props.dataset?.id
  if (!id) return
  const needDesc = !dsDescription.value.trim()
  const needSem = !hasDatasetSemantic()
  if (!needDesc && !needSem) return
  dsAiSuggesting.value = true
  try {
    const res: any = await api.post(`/admin/dataset/${id}/dataset-suggest`, {}, { timeout: 120000 })
    if (res?.success) {
      if (needDesc && res.description) dsDescription.value = String(res.description)
      if (needSem && res.semanticJson) applyDatasetSemantic(safeParse(res.semanticJson))
    } else if (res?.message) {
      console.warn('[annotation] 数据集级 AI 建议跳过：', res.message)
    }
  } catch (e: any) {
    console.warn('[annotation] 数据集级 AI 建议失败：', e?.serverMessage || e?.message)
  } finally {
    dsAiSuggesting.value = false
  }
}

// ── 初始化：加载结构 + 已生效注解 + 待审草稿（不调用 AI）──
async function init() {
  reset()
  if (!props.dataset?.id) return
  initDatasetMeta()
  await loadStructure()
  void autoSuggestDataset()
}

async function loadStructure() {
  if (!props.dataset?.id) return
  loading.value = true
  structureError.value = ''
  try {
    const res = await api.get(`/admin/dataset/${props.dataset.id}/structure`)
    if (res?.success && Array.isArray(res.columns) && res.columns.length) {
      columns.value = res.columns.map((c: any) => toColumnRow(c))
    } else {
      structureError.value = res?.message || '未能读取表结构，请检查数据库连接'
      columns.value = []
    }
  } catch (e: any) {
    structureError.value = e?.response?.data?.message || e?.serverMessage || '读取表结构失败'
    columns.value = []
  } finally {
    // 已生效字段注解回填（即使结构读取失败也尝试）
    try {
      const fa = await api.get(`/admin/dataset/${props.dataset.id}/fields`)
      applyFields(fa?.fields || [])
    } catch { /* 字段注解加载失败不阻断 */ }
    // Excel 翻译兜底展示（只填空，不覆盖人工注解）
    await loadExcelTranslations()
    loading.value = false
    // 后台补充列画像（取值范围/数据示例）与缺失含义：不 await，避免宽表打开被卡住
    void loadColumnProfiles()
    void autoSuggestMeanings(false)
  }
}

/** 加载列画像：只填空白的取值范围/数据示例，不覆盖人工已修改的值。 */
async function loadColumnProfiles() {
  const id = props.dataset?.id
  if (!id) return
  profileLoading.value = true
  try {
    const res: any = await api.get(`/admin/dataset/${id}/column-profile`, { timeout: 120000 })
    if (res?.success && res.profiles && typeof res.profiles === 'object') {
      const profiles = res.profiles as Record<string, any>
      const lowerMap = new Map<string, any>()
      Object.keys(profiles).forEach((key) => lowerMap.set(key.toLowerCase(), profiles[key]))
      columns.value.forEach((col) => {
        const p = profiles[col.columnName] || lowerMap.get(col.columnName.toLowerCase())
        if (!p) return
        const samples = Array.isArray(p.samples) ? p.samples.map((v: any) => String(v)) : []
        col.sampled = samples
        if (!col.rangeCustom) {
          col.valueRange = String(p.range || '')
          col.rangeOrigin = ''
        }
        if (!col.sampleCustom) {
          col.dataSample = samples.join('、')
          col.sampleOrigin = ''
        }
      })
    }
  } catch {
    // 列画像采样失败不阻断注解流程
  } finally {
    profileLoading.value = false
  }
}

/** 读取 Excel 导入的字段翻译，只回填当前含义为空的列，来源标记为 excel。 */
async function loadExcelTranslations() {
  const ds = props.dataset
  if (!ds?.id || !ds?.databaseId || !ds?.tableName) return
  try {
    const res: any = await api.get('/admin/annotation/translation/list', {
      params: { databaseId: ds.databaseId, tableName: ds.tableName },
    })
    const items = Array.isArray(res?.items) ? res.items : []
    const mapping = new Map<string, string>()
    items.forEach((item: any) => {
      if (item?.columnName && item?.text) {
        mapping.set(String(item.columnName).toLowerCase(), String(item.text))
      }
    })
    columns.value.forEach((col) => {
      const text = mapping.get(col.columnName.toLowerCase())
      if (text && !col.businessMeaning.trim()) {
        col.businessMeaning = text
        col.meaningSource = 'excel'
        col.meaningOrigin = 'manual'
      }
    })
  } catch {
    // 翻译接口不可用时不阻断注解流程
  }
}

/**
 * 让 AI 根据"字段名 + 数据类型 + 现有含义 + 真实取值"补充缺失含义与缺失角色。
 *
 * 只填充当前含义/角色为空的列，人工/Excel 已有值不覆盖；已有含义但缺角色的列
 * 也会提交给 AI，由现有含义辅助其判断角色。失败只记控制台，不打扰用户。
 */
async function autoSuggestMeanings(force = false) {
  const id = props.dataset?.id
  if (!id) return
  // 缺含义或缺角色都参与补充：前者同时补含义与角色，后者仅补角色
  const targets = columns.value
    .filter((col) => !col.businessMeaning.trim() || !col.role)
    .map((col) => col.columnName)
  if (!targets.length) return
  meaningSuggesting.value = true
  try {
    const res: any = await api.post(`/admin/dataset/${id}/meaning-suggest`, {
      columns: targets,
      force,
    }, { timeout: 120000 })
    if (res?.success && Array.isArray(res.items)) {
      const byName = new Map<string, any>()
      res.items.forEach((item: any) => {
        if (item?.columnName) byName.set(String(item.columnName).toLowerCase(), item)
      })
      columns.value.forEach((col) => {
        const item = byName.get(col.columnName.toLowerCase())
        if (!item) return
        if (!col.businessMeaning.trim() && item.meaning) {
          col.businessMeaning = String(item.meaning || '')
          col.meaningSource = 'ai'
          col.meaningOrigin = 'ai'
          col.aiReason = String(item.reason || '')
          col.dirty = true
        }
        // 角色只补空值：人工/已保存的角色优先级更高
        if (item.role && !col.role) {
          col.role = String(item.role)
          col.roleOrigin = 'ai'
          applyRoleToIdentity(col)
          // 已有含义的列由含义辅助判断角色，记录依据便于人工审核
          if (!col.aiReason && item.reason) col.aiReason = String(item.reason)
          col.dirty = true
        }
      })
      autoSuggested.value = true
      meaningHint.value = ''
    } else if (res?.message) {
      meaningHint.value = res.message
      console.warn('[annotation] AI 含义补充跳过：', res.message)
    }
  } catch (e: any) {
    meaningHint.value = 'AI 含义补充失败：' + (e?.serverMessage || e?.message || '网络异常')
    console.warn('[annotation] AI 含义补充失败：', e?.serverMessage || e?.message)
  } finally {
    meaningSuggesting.value = false
  }
}

/** 手动触发：忽略缓存重新补充缺失含义/角色。 */
async function refreshMeanings() {
  await autoSuggestMeanings(true)
  if (autoSuggested.value) {
    ElMessage.success('已补充缺失含义/角色')
  } else {
    ElMessage.info('没有可补充的字段，或 AI 未返回建议')
  }
}

function onMeaningInput(row: any) {
  row.meaningOrigin = String(row.businessMeaning || '').trim() ? 'manual' : ''
  row.dirty = true
}

function onRemarkInput(row: any) {
  row.remarkOrigin = String(row.annotation || '').trim() ? 'manual' : ''
  row.dirty = true
}

function onSymbolChange(row: any) {
  row.symbolOrigin = row.symbol ? 'manual' : ''
  row.dirty = true
}

function onRangeInput(row: any) {
  row.rangeCustom = true
  row.rangeOrigin = String(row.valueRange || '').trim() ? 'manual' : ''
  row.dirty = true
}

function onSampleInput(row: any) {
  row.sampleCustom = true
  row.sampleOrigin = String(row.dataSample || '').trim() ? 'manual' : ''
  row.dirty = true
}

/** 人工修改角色/圈类型：来源标记为人工，避免被下次 AI 补充覆盖。 */
function onRoleChange(row: any) {
  row.roleOrigin = row.role ? 'manual' : ''
  // 半径类型只对 role=radius 有意义，切走时清空，避免残留脏数据
  if (row.role !== 'radius') row.radiusKind = ''
  row.dirty = true
}

/** 身份主选项变更：映射为旧机器角色，未选细分时给默认细分。 */
function onIdentityChange(row: any) {
  const option = IDENTITY_OPTIONS.find((item) => item.value === row.identity)
  if (!option) {
    row.identity = ''
    row.roleSubtype = ''
    row.role = ''
    row.radiusKind = ''
    row.roleOrigin = 'manual'
    row.dirty = true
    return
  }
  if (option.subtypes && option.subtypes.length) {
    row.roleSubtype = option.subtypes[0].role
    row.role = row.roleSubtype === 'none' ? '' : row.roleSubtype
  } else {
    row.roleSubtype = ''
    row.role = option.role || ''
  }
  if (row.role !== 'radius') row.radiusKind = ''
  row.roleOrigin = 'manual'
  row.dirty = true
}

/** 细分变更：同步回旧机器角色。 */
function onRoleSubtypeChange(row: any) {
  row.role = row.roleSubtype === 'none' ? '' : String(row.roleSubtype || '')
  if (row.role !== 'radius') row.radiusKind = ''
  row.roleOrigin = row.identity ? 'manual' : ''
  row.dirty = true
}

/** 取某身份的可选细分。 */
function identitySubtypes(identity: string): IdentitySubtype[] {
  return IDENTITY_OPTIONS.find((item) => item.value === identity)?.subtypes || []
}

/** 由旧机器角色反推界面身份与细分（无角色时保留持久化的“其它”等展示身份）。 */
function applyRoleToIdentity(row: any, persistedIdentity = '') {
  const role = String(row.role || '')
  row.identity = role ? (ROLE_TO_IDENTITY[role] || '') : String(persistedIdentity || '')
  const subtypes = identitySubtypes(row.identity)
  if (subtypes.length) {
    if (role) {
      row.roleSubtype = role
    } else if (row.identity === 'other') {
      row.roleSubtype = 'none'
    } else {
      row.roleSubtype = subtypes[0]?.role || ''
    }
  } else {
    row.roleSubtype = ''
  }
}

/** 汇总字段行来源：任一单元格 AI → ai；存在人工/Excel→人工；否则未标注。 */
function rowSource(row: any): string {
  const origins = [row.meaningOrigin, row.roleOrigin, row.symbolOrigin, row.remarkOrigin,
    row.mappingOrigin, row.rangeOrigin, row.sampleOrigin]
  if (origins.includes('ai')) return 'ai'
  if (origins.includes('manual')) return 'manual'
  if (row.meaningSource === 'ai') return 'ai'
  if (row.meaningSource === 'manual' || row.meaningSource === 'excel') return 'manual'
  return ''
}

/** 角色悬停说明。 */
function roleDesc(role: string): string {
  const item = ROLE_OPTIONS.find((r) => r.value === role)
  return item ? item.desc : '未设置角色：不参与地图/时间轴等机器语义'
}

function sourceLabel(source: string): string {
  if (source === 'ai') return 'AI'
  if (source === 'manual' || source === 'excel') return '人工'
  return '未标注'
}

function sourceTagType(source: string): 'primary' | 'success' | 'info' | 'warning' | 'danger' {
  if (source === 'ai') return 'warning'
  if (source === 'manual' || source === 'excel') return 'primary'
  return 'info'
}

function toColumnRow(c: any): ColumnRow {
  return {
    columnName: String(c.columnName || c.name || ''),
    dataType: String(c.dataType || c.columnType || ''),
    comment: String(c.comment || c.columnComment || ''),
    isPrimaryKey: !!c.isPrimaryKey,
    isNullable: c.isNullable !== false,
    annotation: '',
    businessMeaning: '',
    meaningSource: '',
    meaningOrigin: '',
    roleOrigin: '',
    symbolOrigin: '',
    remarkOrigin: '',
    mappingOrigin: '',
    rangeOrigin: '',
    sampleOrigin: '',
    aiReason: '',
    dataCategory: '',
    valueRange: '',
    dataSample: '',
    rangeCustom: false,
    sampleCustom: false,
    identity: '',
    roleSubtype: '',
    role: '',
    radiusKind: '',
    symbol: '',
    values: {},
    synonyms: {},
    rawSemantic: {},
    rawSemanticText: '',
    dirty: false,
    sampled: [],
  }
}

function applyFields(fields: any[]) {
  fields.forEach((fa: any) => {
    const col = columns.value.find((c) => c.columnName === fa.columnName)
      || columns.value.find((c) => c.columnName.toLowerCase() === String(fa.columnName || '').toLowerCase())
    if (!col) return
    col.annotation = fa.annotation || ''
    col.businessMeaning = fa.businessMeaning || ''
    col.meaningSource = fa.meaningSource || ''
    // 历史来源为空时保持“未标注”，不因字段已有内容而误显示为人工
    col.meaningOrigin = col.meaningSource === 'ai' ? 'ai'
      : (col.meaningSource === 'manual' || col.meaningSource === 'excel' ? 'manual' : '')
    col.roleOrigin = ''
    col.symbolOrigin = ''
    col.remarkOrigin = ''
    col.mappingOrigin = ''
    col.dataCategory = fa.dataCategory || ''
    col.valueRange = String(fa.valueRange || '')
    col.dataSample = String(fa.dataSample || '')
    col.rangeCustom = !!col.valueRange.trim()
    col.sampleCustom = !!col.dataSample.trim()
    col.rangeOrigin = col.rangeCustom ? 'manual' : ''
    col.sampleOrigin = col.sampleCustom ? 'manual' : ''
    const parsed = safeParse(fa.semanticJson)
    col.rawSemantic = parsed
    col.rawSemanticText = fa.semanticJson || ''
    col.role = String(parsed.role || '')
    col.radiusKind = String(parsed.radiusKind || '')
    applyRoleToIdentity(col, String(parsed.identity || ''))
    col.symbol = String(parsed.symbol || '')
    // 单位不再单独维护：历史注解里的单位迁移进备注（单位不是每个字段都有）
    const unitText = String(parsed.unit || '').trim()
    if (unitText && !col.annotation.includes(unitText)) {
      col.annotation = col.annotation ? `${col.annotation}；单位：${unitText}` : `单位：${unitText}`
    }
    col.values = parsed.values && typeof parsed.values === 'object' ? { ...parsed.values } : {}
    col.synonyms = parsed.synonyms && typeof parsed.synonyms === 'object' ? { ...parsed.synonyms } : {}
    col.dirty = false
  })
}




// ── 字段与按能力裁剪 ──
/** 判断字段是否为「值映射候选列」：枚举/状态列，或已配置过映射。
 *  普通数值、时间、ID、自由文本列不需要值映射，因此不展示编辑入口。 */
function isMappingCandidate(row: any): boolean {
  if (Object.keys(row.values || {}).length || Object.keys(row.synonyms || {}).length) return true
  if (row.role === 'dimension' || row.role === 'faction' || row.role === 'status') return true
  const text = `${row.columnName || ''} ${row.businessMeaning || ''} ${row.annotation || ''} ${row.comment || ''}`.toLowerCase()
  return /faction|status|type|kind|class|level|result|camp|side|阵营|状态|类型|类别|等级|种类|分类|归属/.test(text)
}

const visibleColumns = computed(() => {
  const keyword = fieldKeyword.value.trim().toLowerCase()
  return columns.value.filter((c) => {
    if (keyword) {
      const hay = `${c.columnName} ${c.dataType} ${c.comment} ${c.businessMeaning} ${c.annotation} ${c.valueRange} ${c.dataSample}`
        .toLowerCase()
      if (!hay.includes(keyword)) return false
    }
    if (fieldFilter.value === 'all') return true
    // 需关注：缺含义、已有机器语义、或存在告警
    return !c.businessMeaning.trim() || c.role || c.symbol
      || Object.keys(c.values).length || Object.keys(c.synonyms).length
      || c.dirty || c.sampled.length || columnWarnings(c).length
  })
})

function containsAny(text: string, words: string[]): boolean {
  return words.some((word) => text.includes(word))
}

function columnWarnings(row: any): string[] {
  const warnings: string[] = []
  const text = `${row.columnName} ${row.comment}`.toLowerCase()
  if (row.role === 'time' && containsAny(text, ['服役', '成立', '创建', '出生', 'commission', 'create', 'found'])) {
    warnings.push('疑似档案时间，不建议作为事件时间')
  }
  if ((row.role === 'dimension' || row.role === 'faction')
      && containsAny(text, ['说明', '备注', '描述', '摘要', 'note', 'remark', 'desc'])) {
    warnings.push('说明性文本不建议作为维度')
  }
  if (row.values?.['红方'] === 'blue' || row.values?.['蓝方'] === 'red') {
    warnings.push('红蓝映射方向可能与语义色相反，请确认')
  }
  if (row.values?.['我方'] === 'hostile' || row.values?.['敌方'] === 'friendly') {
    warnings.push('我敌映射方向可能相反，请确认')
  }
  return warnings
}

/** 告警合并成一句话，供字段名称旁的悬浮提示使用。 */
function columnWarningText(row: any): string {
  return columnWarnings(row).join('；')
}

// ── 值映射 ──
function openMapping(row: any) {
  mappingColumn.value = row
  mappingRows.value = Object.entries(row.values || {}).map(([raw, label]) => ({ raw, label: String(label) }))
  if (!mappingRows.value.length) mappingRows.value = [{ raw: '', label: '' }]
  mappingVisible.value = true
}

function addMappingRow(raw: string) {
  if (mappingRows.value.some((row) => row.raw === raw)) return
  const empty = mappingRows.value.find((row) => !row.raw)
  if (empty) {
    empty.raw = raw
  } else {
    mappingRows.value.push({ raw, label: raw })
  }
}

function applyMapping() {
  if (!mappingColumn.value) return
  const values: Record<string, string> = {}
  mappingRows.value.forEach((row) => {
    const raw = row.raw.trim()
    const label = row.label.trim()
    if (raw && label) values[raw] = label
  })
  mappingColumn.value.values = values
  mappingColumn.value.mappingOrigin = Object.keys(values).length ? 'manual' : ''
  mappingColumn.value.dirty = true
  mappingVisible.value = false
}

// ── 语义组装与差异 ──
function buildFieldSemanticSnapshot(row: ColumnRow): string {
  const known = ['role', 'identity', 'radiusKind', 'symbol', 'unit', 'values', 'synonyms']
  const out: Record<string, any> = { ...row.rawSemantic }
  known.forEach((key) => delete out[key])
  if (row.identity) out.identity = row.identity
  if (row.role) out.role = row.role
  if (row.role === 'radius' && row.radiusKind) out.radiusKind = row.radiusKind
  if (row.symbol) out.symbol = row.symbol
  if (Object.keys(row.values).length) out.values = { ...row.values }
  if (Object.keys(row.synonyms).length) out.synonyms = { ...row.synonyms }
  return Object.keys(out).length ? JSON.stringify(out) : ''
}

async function saveAll() {
  if (!props.dataset?.id) return
  saving.value = true
  try {
    // 保存字段注解（全量替换；语义以当前表单为准）
    if (columns.value.length) {
      const payload = columns.value.map((row) => ({
        columnName: row.columnName,
        columnType: row.dataType,
        isPrimaryKey: row.isPrimaryKey,
        isNullable: row.isNullable,
        columnComment: row.comment,
        annotation: row.annotation || '',
        businessMeaning: row.businessMeaning || '',
        meaningSource: rowSource(row),
        dataCategory: row.dataCategory || '',
        valueRange: row.rangeCustom ? String(row.valueRange || '') : '',
        dataSample: row.sampleCustom ? String(row.dataSample || '') : '',
        semanticJson: buildFieldSemanticSnapshot(row),
      }))
      await api.post(`/admin/dataset/${props.dataset.id}/fields`, payload)
    }
    // 保存数据集级描述与语义注解（描述走数据集更新；语义走独立校验接口）
    const dsId = props.dataset.id
    const nextDesc = dsDescription.value.trim()
    if (nextDesc !== String(props.dataset?.description || '').trim()) {
      await api.put(`/admin/dataset/${dsId}`, { description: nextDesc })
    }
    const semantic = buildDatasetSemantic()
    const semanticJson = Object.keys(semantic).length ? JSON.stringify(semantic) : ''
    const prevSemantic = String(props.dataset?.semanticJson || '').trim()
    if (semanticJson || prevSemantic) {
      const r: any = await api.put(`/admin/dataset/${dsId}/semantic`, { semanticJson })
      if (r && r.success === false) throw new Error(r.message || '数据集语义保存失败')
    }
    ElMessage.success('注解已保存并生效')
    emit('saved')
    visible.value = false
  } catch (e: any) {
    const errors = e?.response?.data?.errors ?? e?.errors
    const detail = Array.isArray(errors) && errors.length ? `\n${errors.join('\n')}` : ''
    await ElMessageBox.alert(
      `${e?.response?.data?.message || e?.serverMessage || e?.message || '保存失败'}${detail}`,
      '保存失败',
      { confirmButtonText: '知道了', type: 'error' },
    ).catch(() => { /* 关闭提示不算异常 */ })
  } finally {
    saving.value = false
  }
}

watch(() => props.modelValue, (value) => {
  if (value) init()
})
</script>

<style scoped>
.wf-dialog :deep(.el-dialog__body) {
  padding-top: 8px;
}
.wf-steps {
  margin-bottom: 10px;
}
.wf-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 8px 10px;
  margin-bottom: 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 12px;
  color: #475569;
}
.wf-body {
  min-height: 360px;
}
.wf-two-col {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(300px, 1fr);
  gap: 16px;
}
.ds-meta-card {
  border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px;
  margin: 4px 0 10px; background: #f8fafc;
}
.ds-meta-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.ds-meta-title { font-weight: 600; color: #1f2937; font-size: 13px; }
.ds-meta-head .wf-hint { flex: 1; }
.ds-meta-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.ds-meta-row:last-child { margin-bottom: 0; }
.ds-meta-label { font-size: 12px; color: #64748b; flex-shrink: 0; width: 64px; }
.ds-meta-row > :deep(.el-input),
.ds-meta-row > :deep(.el-textarea) { flex: 1; min-width: 200px; }
.ds-meta-grid :deep(.el-select) { width: 150px; }
.wf-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 10px 0;
  flex-wrap: wrap;
}
.wf-hint {
  color: #94a3b8;
  font-size: 12px;
}
.wf-section-title {
  margin: 14px 0 8px;
  font-weight: 600;
  color: #1e293b;
  font-size: 13px;
}
.wf-table {
  width: 100%;
}
.wf-note-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.wf-note-line {
  display: flex;
  align-items: center;
  gap: 4px;
}
.wf-note-line > :deep(.el-input) {
  flex: 1;
}
.wf-identity-cell {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.wf-card {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 10px;
  background: #fff;
}
.wf-card-ignored {
  opacity: 0.55;
}
.wf-card-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.wf-card-actions {
  margin-left: auto;
}
.wf-card-body {
  margin-top: 8px;
  font-size: 13px;
  color: #334155;
}
.wf-line {
  line-height: 1.8;
}
.wf-error {
  color: #dc2626;
  font-size: 12px;
}
.wf-warn {
  color: #d97706;
  font-size: 12px;
}
.wf-json {
  margin-top: 8px;
}
.wf-json pre {
  margin: 0;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  background: #f8fafc;
  padding: 8px;
  border-radius: 4px;
}
.wf-preview {
  padding: 10px;
  background: #f8fafc;
  border: 1px dashed #cbd5e1;
  border-radius: 6px;
  margin-top: 8px;
}
.wf-samples {
  margin-bottom: 8px;
  font-size: 12px;
  color: #475569;
}
.wf-sample-tag {
  margin-right: 6px;
  cursor: pointer;
}
</style>
