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
      <el-button size="small" type="primary" :loading="dsAiSuggesting || meaningSuggesting"
                 @click="runAiSupplement">AI 补充注解</el-button>
      <el-tag v-if="structureError" type="warning" size="small">{{ structureError }}</el-tag>
    </div>

    <!-- 注解：单页，修改后点右下角「应用」 -->
    <div class="wf-body">
      <div class="wf-left">
        <!-- 数据集级信息：描述 + 语义注解（整表级，非单个字段） -->
        <div class="ds-meta-card">
          <div class="ds-meta-head">
            <span class="ds-meta-title">数据集信息</span>
            <span class="wf-hint">整表级 · 点击顶部「AI 补充注解」补充缺失项</span>
          </div>
          <div class="ds-meta-row">
            <label class="ds-meta-label">描述</label>
            <el-input v-model="dsDescription" size="small" type="textarea" :rows="2"
                      :class="{ 'wf-ai-text': dsDescriptionAi }"
                      placeholder="这张表记录什么业务事实（如：红蓝双方飞机逐点航迹明细）"
                      @input="clearDsDescriptionAi" />
          </div>
          <div class="ds-meta-row ds-meta-grid">
            <label class="ds-meta-label">实体大类</label>
            <el-select v-model="dsSemantic.entityKind" size="small" clearable placeholder="未设置"
                       :class="{ 'wf-ai-text': dsSemanticAi.entityKind }"
                       @change="clearDsSemanticAi('entityKind')">
              <el-option v-for="e in ENTITY_KIND_OPTIONS" :key="e.value" :label="e.label" :value="e.value" />
            </el-select>
            <label class="ds-meta-label">默认符号</label>
            <el-select v-model="dsSemantic.symbolDefault" size="small" clearable placeholder="默认"
                       :class="{ 'wf-ai-text': dsSemanticAi.symbolDefault }"
                       @change="clearDsSemanticAi('symbolDefault')">
              <el-option-group v-for="g in SYMBOL_GROUPS" :key="g.key" :label="g.label">
                <el-option v-for="s in g.options" :key="s.value" :label="s.label" :value="s.value" />
              </el-option-group>
            </el-select>
          </div>
          <div class="ds-meta-row ds-meta-grid">
            <label class="ds-meta-label">轨迹几何</label>
            <el-select v-model="dsSemantic.pathSpec.mode" size="small" placeholder="不启用"
                       :class="{ 'wf-ai-text': dsSemanticAi.pathSpecMode }"
                       @change="clearDsSemanticAi('pathSpecMode')">
              <el-option v-for="m in PATH_MODE_OPTIONS" :key="m.value" :label="m.label" :value="m.value" />
            </el-select>
            <template v-if="dsSemantic.pathSpec.mode && dsSemantic.pathSpec.mode !== 'from_to'">
              <label class="ds-meta-label">几何列</label>
              <el-select v-model="dsSemantic.pathSpec.column" size="small" clearable filterable
                         :class="{ 'wf-ai-text': dsSemanticAi.pathSpecColumn }"
                         placeholder="含轨迹的 JSON/WKT/GeoJSON 列"
                         @change="clearDsSemanticAi('pathSpecColumn')">
                <el-option v-for="c in columnNames" :key="c" :label="c" :value="c" />
              </el-select>
            </template>
            <template v-if="dsSemantic.pathSpec.mode === 'json_array'">
              <label class="ds-meta-label">经度键</label>
              <el-input v-model="dsSemantic.pathSpec.pointKeys.lng" size="small"
                        :class="{ 'wf-ai-text': dsSemanticAi.pointKeyLng }"
                        placeholder="自动识别" style="width:120px"
                        @input="clearDsSemanticAi('pointKeyLng')" />
              <label class="ds-meta-label">纬度键</label>
              <el-input v-model="dsSemantic.pathSpec.pointKeys.lat" size="small"
                        :class="{ 'wf-ai-text': dsSemanticAi.pointKeyLat }"
                        placeholder="自动识别" style="width:120px"
                        @input="clearDsSemanticAi('pointKeyLat')" />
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
          <el-button size="small" :loading="loading" @click="loadStructure()">刷新表结构</el-button>
          <el-switch v-model="showAdvancedMapping" size="small" active-text="高级：值映射"
                     style="margin-left:auto" />
          <span v-if="meaningSuggesting" class="wf-hint">AI 正在根据字段名、现有含义与真实取值补充缺失含义/角色/符号…</span>
          <span v-else-if="profileLoading" class="wf-hint">正在采样取值范围与数据示例…</span>
        </div>
        <el-table :data="visibleColumns" row-key="columnName" size="small" stripe max-height="470" class="wf-table">
          <el-table-column label="原始字段" width="170">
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
          <el-table-column prop="dataType" label="数据类型" width="100" />
          <el-table-column label="取值范围" width="210">
            <template #default="{ row }">
              <el-input v-model="row.valueRange" size="small" placeholder="采样取值/可修改"
                        @input="onRangeInput(row)" />
            </template>
          </el-table-column>
          <el-table-column label="数据示例" width="190">
            <template #default="{ row }">
              <el-input v-model="row.dataSample" size="small" placeholder="采样示例/可修改"
                        @input="onSampleInput(row)" />
            </template>
          </el-table-column>
          <el-table-column label="字段解释" min-width="190">
            <template #default="{ row }">
              <el-input v-model="row.businessMeaning" size="small" placeholder="字段解释（AI / Excel / 人工）"
                        :class="{ 'wf-ai-text': row.meaningOrigin === 'ai' }"
                        :title="row.meaningOrigin === 'ai' ? (row.aiReason || 'AI 依据未记录') : ''"
                        @input="onMeaningInput(row)" />
            </template>
          </el-table-column>
          <el-table-column label="身份" :width="identityColumnWidth">
            <template #default="{ row }">
              <div class="wf-identity-cell" :title="roleDesc(row.role)">
                <el-select v-model="row.identity" size="small" clearable placeholder="未设置"
                           style="width:92px;flex:none" :class="{ 'wf-ai-text': row.roleOrigin === 'ai' }"
                           :title="row.roleOrigin === 'ai' ? (row.aiReason || 'AI 依据未记录') : ''"
                           @change="onIdentityChange(row)">
                  <el-option v-for="i in IDENTITY_OPTIONS" :key="i.value" :label="i.label" :value="i.value" />
                </el-select>
                <el-select v-if="identitySubtypes(row.identity).length" v-model="row.roleSubtype" size="small"
                           placeholder="细分" style="width:92px;flex:none"
                           :class="{ 'wf-ai-text': row.roleOrigin === 'ai' }"
                           :title="row.roleOrigin === 'ai' ? (row.aiReason || 'AI 依据未记录') : ''"
                           @change="onRoleSubtypeChange(row)">
                  <el-option v-for="s in identitySubtypes(row.identity)" :key="s.role || 'none'"
                             :label="s.label" :value="s.role" />
                </el-select>
                <el-select v-if="row.role === 'radius'" v-model="row.radiusKind" size="small"
                           clearable placeholder="圈类型" style="width:84px;flex:none"
                           :class="{ 'wf-ai-text': row.roleOrigin === 'ai' }"
                           :title="row.roleOrigin === 'ai' ? (row.aiReason || 'AI 依据未记录') : ''"
                           @change="onRoleChange(row)">
                  <el-option label="打击范围" value="strike" />
                  <el-option label="侦察范围" value="recon" />
                </el-select>
                <el-input v-if="isMultiRole(row.role)" v-model="row.qualifier" size="small"
                          clearable placeholder="区分键(可选)" title="同一实体组归属键，如 killer/victim；不填按列名前缀推导"
                          style="width:104px;flex:none" @input="onQualifierInput(row)" />
                <el-input v-if="row.role" v-model="row.unit" size="small"
                          clearable placeholder="单位" title="字段单位（如 m、km/h、deg），页面弹窗与表头会展示"
                          style="width:68px;flex:none" @input="onUnitInput(row)" />
              </div>
            </template>
          </el-table-column>
          <el-table-column label="适用符号" width="150">
            <template #default="{ row }">
              <el-select v-model="row.symbol" size="small" clearable placeholder="适用符号"
                         style="width:100%" :class="{ 'wf-ai-text': row.symbolOrigin === 'ai' }"
                         :title="row.symbolOrigin === 'ai' ? (row.aiReason || 'AI 依据未记录') : ''"
                         @change="onSymbolChange(row)">
                <el-option-group v-for="g in SYMBOL_GROUPS" :key="g.key" :label="g.label">
                  <el-option v-for="s in g.options" :key="s.value" :label="s.label" :value="s.value" />
                </el-option-group>
              </el-select>
            </template>
          </el-table-column>
          <el-table-column label="来源" width="84">
            <template #default="{ row }">
              <el-tag size="small" effect="plain" :type="sourceTagType(rowSource(row))"
                      :title="rowSource(row) === 'ai' ? (row.aiReason || 'AI 依据未记录') : ''">
                {{ sourceLabel(rowSource(row)) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="补充备注" min-width="180">
            <template #default="{ row }">
              <el-input v-model="row.annotation" size="small" placeholder="补充备注（可选）"
                        :class="{ 'wf-ai-text': row.remarkOrigin === 'ai' }"
                        @input="onRemarkInput(row)" />
            </template>
          </el-table-column>
          <el-table-column v-if="showMappingColumn" label="值映射" width="96">
            <template #default="{ row }">
              <el-button v-if="isMappingCandidate(row)" size="small" text type="primary" @click="openMapping(row)">
                编辑<template v-if="Object.keys(row.values).length">（{{ Object.keys(row.values).length }}）</template>
              </el-button>
              <span v-else class="wf-hint">不适用</span>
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
// 打开时不自动调用 AI；点击顶部「AI 补充注解」时只把建议写入本地表单，用户确认后点「应用」才生效。
import { computed, reactive, ref, watch } from 'vue'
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
  { label: '状态', value: 'status', desc: '状态列：映射为正常/告警/故障等三态视觉角标；可多列标注并按区分键/列名前缀归属不同实体' },
  { label: '高度', value: 'altitude', desc: '高度列：态势整形时用于符号与信息展示；可多列标注（如 KILLER_ALT/VICTIM_ALT），按区分键或列名前缀对应坐标组' },
  { label: '速度', value: 'speed', desc: '速度列：态势整形时用于符号与信息展示；可多列标注，按区分键或列名前缀对应坐标组' },
  { label: '航向', value: 'heading', desc: '航向角列：态势整形时用于符号朝向；可多列标注，按区分键或列名前缀对应坐标组' },
  { label: '轨迹几何', value: 'path', desc: '轨迹几何列：JSON 点数组 / WKT / GeoJSON 线，一行一条轨迹' },
]

/** 区分键对所有已设置角色的字段开放（任意角色都可用 qualifier 归属实体组） */
function isMultiRole(role: string): boolean {
  return !!String(role || '').trim()
}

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

/** 允许 AI 建议适用符号的类型类角色（与后端 AnnotationDraftService 口径一致） */
const SYMBOL_AI_ROLES = ['dimension', 'faction', 'status']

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
  /** 区分键（任意角色可填）：同类角色多列时用于区分归属，空则按列名前缀推导 */
  qualifier: string
  /** 字段单位（m/km/h/deg 等）：随注解保存并在页面弹窗/表头展示 */
  unit: string
  symbol: string
  values: Record<string, string>
  synonyms: Record<string, string>
  rawSemantic: Record<string, any>
  rawSemanticText: string
  /** 持久化还原的 provenance 原文（保留未知扩展键，便于无感回写） */
  provenance: Record<string, any>
  dirty: boolean
  sampled: string[]
}

// ── 基础状态 ──
/** 异步请求序号：切换数据集/关闭弹窗/刷新结构时递增，用于丢弃过期响应 */
let requestSeq = 0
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
/** 数据集语义各可见键的 AI 填充标记（key 为模板中使用的字段名） */
const dsSemanticAi = reactive<Record<string, boolean>>({})
/** 原始数据集语义：保存时保留表单未覆盖的键（如 valueStyles），避免被清掉 */
const dsRawSemantic = ref<Record<string, any>>({})
const dsAiSuggesting = ref(false)
/** 数据集级 AI 填充标记：仅本次弹窗内用于橙色提示（未落库），人工改动后清除 */
const dsDescriptionAi = ref(false)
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
  // 作废所有在途请求，避免旧数据集的响应回写到新表单
  requestSeq += 1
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
/** 清除数据集描述的 AI 标记（用户手动编辑后恢复默认色） */
function clearDsDescriptionAi() {
  dsDescriptionAi.value = false
}

/** 清除数据集语义某一键的 AI 标记（用户手动改动后恢复默认色） */
function clearDsSemanticAi(key: string) {
  delete dsSemanticAi[key]
}

function initDatasetMeta() {
  dsDescriptionAi.value = false
  Object.keys(dsSemanticAi).forEach((key) => delete dsSemanticAi[key])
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
  if (!s.entityKind && parsed.entityKind) {
    s.entityKind = String(parsed.entityKind)
    dsSemanticAi.entityKind = true
  }
  if (!s.symbolDefault && parsed.symbolDefault) {
    s.symbolDefault = String(parsed.symbolDefault)
    dsSemanticAi.symbolDefault = true
  }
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
      dsSemanticAi.pathSpecMode = true
      s.pathSpec.column = resolveCol(ps.column)
      if (s.pathSpec.column) dsSemanticAi.pathSpecColumn = true
      const keys = ps.pointKeys && typeof ps.pointKeys === 'object' ? ps.pointKeys : {}
      s.pathSpec.pointKeys.lng = String(keys.lng || '')
      if (s.pathSpec.pointKeys.lng) dsSemanticAi.pointKeyLng = true
      s.pathSpec.pointKeys.lat = String(keys.lat || '')
      if (s.pathSpec.pointKeys.lat) dsSemanticAi.pointKeyLat = true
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

/** 手动 AI 补充的数据集级部分：只填空，不覆盖已有值；返回是否有字段被补充。 */
async function autoSuggestDataset(token: number) {
  const id = props.dataset?.id
  if (!id) return false
  const stale = () => token !== requestSeq || props.dataset?.id !== id
  const needDesc = !dsDescription.value.trim()
  const needSem = !hasDatasetSemantic()
  if (!needDesc && !needSem) return false
  dsAiSuggesting.value = true
  let changed = false
  try {
    const res: any = await api.post(`/admin/dataset/${id}/dataset-suggest`, {}, { timeout: 120000 })
    if (stale()) return false
    if (res?.success) {
      if (needDesc && res.description) {
        dsDescription.value = String(res.description)
        dsDescriptionAi.value = true
        changed = true
      }
      if (needSem && res.semanticJson) {
        applyDatasetSemantic(safeParse(res.semanticJson))
        changed = true
      }
    } else if (res?.message) {
      console.warn('[annotation] 数据集级 AI 建议跳过：', res.message)
    }
  } catch (e: any) {
    console.warn('[annotation] 数据集级 AI 建议失败：', e?.serverMessage || e?.message)
  } finally {
    if (!stale()) dsAiSuggesting.value = false
  }
  return changed
}

// ── 初始化：加载结构 + 已生效注解（不自动调用 AI）──
async function init() {
  reset()
  if (!props.dataset?.id) return
  initDatasetMeta()
  await loadStructure(++requestSeq)
}

async function loadStructure(presetToken?: number) {
  const id = props.dataset?.id
  if (!id) return
  const myToken = presetToken ?? ++requestSeq
  const stale = () => myToken !== requestSeq || props.dataset?.id !== id
  loading.value = true
  structureError.value = ''
  try {
    try {
      const res = await api.get(`/admin/dataset/${id}/structure`)
      if (stale()) return
      if (res?.success && Array.isArray(res.columns) && res.columns.length) {
        columns.value = res.columns.map((c: any) => toColumnRow(c))
      } else {
        structureError.value = res?.message || '未能读取表结构，请检查数据库连接'
        columns.value = []
      }
    } catch (e: any) {
      if (stale()) return
      structureError.value = e?.response?.data?.message || e?.serverMessage || '读取表结构失败'
      columns.value = []
    }
    // 已生效字段注解回填（即使结构读取失败也尝试）
    try {
      const fa = await api.get(`/admin/dataset/${id}/fields`)
      if (stale()) return
      applyFields(fa?.fields || [])
    } catch { /* 字段注解加载失败不阻断 */ }
    // Excel 翻译兜底展示（只填空，不覆盖人工注解）
    await loadExcelTranslations(myToken)
  } finally {
    if (!stale()) loading.value = false
  }
  if (stale()) return
  // 列画像（取值范围/数据示例）后台加载，不阻塞表格与保存
  void loadColumnProfiles(myToken)
}

/** 加载列画像：只填空白的取值范围/数据示例，不覆盖人工已修改的值。 */
async function loadColumnProfiles(token: number) {
  const id = props.dataset?.id
  if (!id) return
  const stale = () => token !== requestSeq || props.dataset?.id !== id
  profileLoading.value = true
  try {
    const res: any = await api.get(`/admin/dataset/${id}/column-profile`, { timeout: 120000 })
    if (stale()) return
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
          col.dataSample = samples.slice(0, 3).join('、')
          col.sampleOrigin = ''
        }
      })
    }
  } catch {
    // 列画像采样失败不阻断注解流程
  } finally {
    if (!stale()) profileLoading.value = false
  }
}

/** 读取 Excel 导入的字段翻译，只回填当前含义为空的列，来源标记为 excel。 */
async function loadExcelTranslations(token: number) {
  const ds = props.dataset
  if (!ds?.id || !ds?.databaseId || !ds?.tableName) return
  const id = ds.id
  try {
    const res: any = await api.get('/admin/annotation/translation/list', {
      params: { databaseId: ds.databaseId, tableName: ds.tableName },
    })
    if (token !== requestSeq || props.dataset?.id !== id) return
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
        col.meaningOrigin = 'excel'
      }
    })
  } catch {
    // 翻译接口不可用时不阻断注解流程
  }
}

/**
 * 手动点击「AI 补充注解」的一部分：根据“字段名 + 数据类型 + 现有含义 + 真实取值”
 * 补充缺失含义与缺失角色。
 *
 * 只填充当前含义/角色为空的列，人工/Excel 已有值不覆盖；用户显式选择的“其它/无身份”
 * 不再提交角色补充；返回是否有字段被补充。
 */
async function autoSuggestMeanings(force: boolean, token: number) {
  const id = props.dataset?.id
  if (!id) return false
  const stale = () => token !== requestSeq || props.dataset?.id !== id
  // 缺含义、缺角色/身份，或类型类角色缺适用符号时才参与补充
  const targets = columns.value
    .filter((col) => !col.businessMeaning.trim() || (!col.role && !col.identity)
      || (SYMBOL_AI_ROLES.includes(col.role) && !col.symbol))
    .map((col) => col.columnName)
  if (!targets.length) return false
  meaningSuggesting.value = true
  let changed = false
  try {
    const res: any = await api.post(`/admin/dataset/${id}/meaning-suggest`, {
      columns: targets,
      force,
    }, { timeout: 120000 })
    if (stale()) return false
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
          changed = true
        }
        // 角色只补空值：人工/已保存的角色与显式“其它”身份优先级更高
        if (item.role && !col.role && !col.identity) {
          col.role = String(item.role)
          col.roleOrigin = 'ai'
          applyRoleToIdentity(col)
          // 已有含义的列由含义辅助判断角色，记录依据便于人工审核
          if (!col.aiReason && item.reason) col.aiReason = String(item.reason)
          col.dirty = true
          changed = true
        }
        // 适用符号只补空值，且仅类型/阵营/状态类角色接受（后端已按符号注册表白名单校验）
        if (item.symbol && !col.symbol && SYMBOL_AI_ROLES.includes(col.role)) {
          col.symbol = String(item.symbol)
          col.symbolOrigin = 'ai'
          if (!col.aiReason && item.reason) col.aiReason = String(item.reason)
          col.dirty = true
          changed = true
        }
      })
      autoSuggested.value = changed
      meaningHint.value = ''
    } else if (res?.message) {
      meaningHint.value = res.message
      console.warn('[annotation] AI 含义补充跳过：', res.message)
    }
  } catch (e: any) {
    if (!stale()) meaningHint.value = 'AI 含义补充失败：' + (e?.serverMessage || e?.message || '网络异常')
    console.warn('[annotation] AI 含义补充失败：', e?.serverMessage || e?.message)
  } finally {
    if (!stale()) meaningSuggesting.value = false
  }
  return changed
}

/** 手动点击顶部「AI 补充注解」：同时补充缺失的数据集描述/语义与字段含义/身份，只填空不覆盖。 */
async function runAiSupplement() {
  const id = props.dataset?.id
  if (!id) return
  const token = requestSeq
  const [dsChanged, fieldsChanged] = await Promise.all([
    autoSuggestDataset(token),
    autoSuggestMeanings(true, token),
  ])
  if (token !== requestSeq || props.dataset?.id !== id) return
  if (dsChanged || fieldsChanged) {
    ElMessage.success('已补充缺失的数据集信息与字段注解，请检查后点击「应用」保存')
  } else {
    ElMessage.info('没有可补充的项，或 AI 未返回建议')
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
  if (!isMultiRole(row.role)) row.qualifier = ''
  row.dirty = true
}

function onQualifierInput(row: any) {
  row.roleOrigin = row.role ? 'manual' : ''
  row.dirty = true
}

function onUnitInput(row: any) {
  row.roleOrigin = row.role ? 'manual' : ''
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
    row.qualifier = ''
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
  if (!isMultiRole(row.role)) row.qualifier = ''
  row.roleOrigin = 'manual'
  row.dirty = true
}

/** 细分变更：同步回旧机器角色。 */
function onRoleSubtypeChange(row: any) {
  row.role = row.roleSubtype === 'none' ? '' : String(row.roleSubtype || '')
  if (row.role !== 'radius') row.radiusKind = ''
  if (!isMultiRole(row.role)) row.qualifier = ''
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

/** 归一化单元格来源：仅接受 ai / manual / excel / 空。 */
function normalizeOrigin(value: any): string {
  const raw = String(value || '').trim().toLowerCase()
  return raw === 'ai' || raw === 'manual' || raw === 'excel' ? raw : ''
}

/** 组装单元格级来源 JSON（持久化到 provenance_json）。 */
function buildProvenance(row: ColumnRow): string {
  const prov: Record<string, string> = { ...row.provenance }
  const fields: Array<[string, string]> = [
    ['meaning', normalizeOrigin(row.meaningOrigin)],
    ['role', normalizeOrigin(row.roleOrigin)],
    ['symbol', normalizeOrigin(row.symbolOrigin)],
    ['remark', normalizeOrigin(row.remarkOrigin)],
    ['mapping', normalizeOrigin(row.mappingOrigin)],
    ['range', normalizeOrigin(row.rangeOrigin)],
    ['sample', normalizeOrigin(row.sampleOrigin)],
  ]
  fields.forEach(([key, value]) => {
    if (value) prov[key] = value
    else delete prov[key]
  })
  if (row.aiReason) prov.aiReason = row.aiReason
  else delete prov.aiReason
  return Object.keys(prov).length ? JSON.stringify(prov) : ''
}

/** 汇总字段行来源：任一单元格 AI → ai；存在人工/Excel→人工；否则未标注。 */
function rowSource(row: any): string {
  const origins = [row.meaningOrigin, row.roleOrigin, row.symbolOrigin, row.remarkOrigin,
    row.mappingOrigin, row.rangeOrigin, row.sampleOrigin].map(normalizeOrigin)
  if (origins.includes('ai')) return 'ai'
  if (origins.includes('manual') || origins.includes('excel')) return 'manual'
  // 兼容未保存过 provenance 的旧行：退回 meaningSource 判断
  if (!Object.keys(row.provenance || {}).length) {
    if (row.meaningSource === 'ai') return 'ai'
    if (row.meaningSource === 'manual' || row.meaningSource === 'excel') return 'manual'
  }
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
    qualifier: '',
    unit: '',
    symbol: '',
    values: {},
    synonyms: {},
    rawSemantic: {},
    rawSemanticText: '',
    provenance: {},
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
    col.dataCategory = fa.dataCategory || ''
    col.valueRange = String(fa.valueRange || '')
    col.dataSample = String(fa.dataSample || '')
    col.rangeCustom = !!col.valueRange.trim()
    col.sampleCustom = !!col.dataSample.trim()
    const provText = String(fa.provenanceJson || '').trim()
    col.provenance = safeParse(provText)
    const hasProv = !!provText && Object.keys(col.provenance).length > 0
    if (hasProv) {
      // 单元格级来源持久化：重新打开后仍能区分 AI / 人工 / Excel 分别填了哪一格
      col.meaningOrigin = normalizeOrigin(col.provenance.meaning)
      col.roleOrigin = normalizeOrigin(col.provenance.role)
      col.symbolOrigin = normalizeOrigin(col.provenance.symbol)
      col.remarkOrigin = normalizeOrigin(col.provenance.remark)
      col.mappingOrigin = normalizeOrigin(col.provenance.mapping)
      col.rangeOrigin = normalizeOrigin(col.provenance.range)
      col.sampleOrigin = normalizeOrigin(col.provenance.sample)
      if (col.rangeCustom && !col.rangeOrigin) col.rangeOrigin = 'manual'
      if (col.sampleCustom && !col.sampleOrigin) col.sampleOrigin = 'manual'
      col.aiReason = String(col.provenance.aiReason || '')
    } else {
      // 历史数据无 provenance：按旧 meaningSource 还原，其余保持未标注
      col.meaningOrigin = normalizeOrigin(col.meaningSource)
      col.roleOrigin = ''
      col.symbolOrigin = ''
      col.remarkOrigin = ''
      col.mappingOrigin = ''
      col.rangeOrigin = col.rangeCustom ? 'manual' : ''
      col.sampleOrigin = col.sampleCustom ? 'manual' : ''
      col.aiReason = ''
    }
    const parsed = safeParse(fa.semanticJson)
    col.rawSemantic = parsed
    col.rawSemanticText = fa.semanticJson || ''
    col.role = String(parsed.role || '')
    col.radiusKind = String(parsed.radiusKind || '')
    col.qualifier = String(parsed.qualifier || '')
    applyRoleToIdentity(col, String(parsed.identity || ''))
    col.symbol = String(parsed.symbol || '')
    // 单位保留在语义注解中（页面可用），同时兼容旧数据把单位补齐到备注展示
    col.unit = String(parsed.unit || '').trim()
    const unitText = col.unit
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
      || c.dirty || columnWarnings(c).length
  })
})

/**
 * 身份列宽：按全部行中实际出现的角色附属控件动态计算，
 * 默认只有身份下拉；出现细分/圈类型/区分键/单位时按需加宽，避免固定宽度浪费或布局被挤压。
 */
const identityColumnWidth = computed(() => {
  let max = 92
  for (const row of columns.value) {
    let width = 92
    if (identitySubtypes(row.identity).length) width += 4 + 92
    if (row.role === 'radius') width += 4 + 84
    if (isMultiRole(row.role)) width += 4 + 104
    if (row.role) width += 4 + 68
    if (width > max) max = width
  }
  return max + 26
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
  const known = ['role', 'identity', 'radiusKind', 'qualifier', 'symbol', 'unit', 'values', 'synonyms']
  const out: Record<string, any> = { ...row.rawSemantic }
  known.forEach((key) => delete out[key])
  if (row.identity) out.identity = row.identity
  if (row.role) out.role = row.role
  if (row.role === 'radius' && row.radiusKind) out.radiusKind = row.radiusKind
  if (row.role && String(row.qualifier || '').trim()) {
    out.qualifier = String(row.qualifier).trim()
  }
  if (String(row.unit || '').trim()) out.unit = String(row.unit).trim()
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
        provenanceJson: buildProvenance(row),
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
/* AI 补充的注解用橙色与人工内容区分（人工改动后 origin 变为 manual，自动恢复默认色）；校验错误仍为红色 */
.wf-ai-text :deep(.el-input__inner),
.wf-ai-text :deep(.el-textarea__inner),
.wf-ai-text :deep(.el-select__selected-item),
.wf-ai-text :deep(.el-select__placeholder) {
  color: #d97706;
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
