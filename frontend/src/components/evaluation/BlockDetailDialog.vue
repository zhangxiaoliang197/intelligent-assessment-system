<!--
  文件定位：专题定制画布卡片的「数据表与 SQL」下钻弹窗组件。
  作用：展示卡片涉及的数据表（结构 + 前 20 行样本，多表页签切换）与当前 SQL，
       支持手动修改 SQL 并测试保存，错误时给出中文提示。
-->
<template>
  <el-dialog
    :model-value="modelValue"
    :title="dialogTitle"
    width="880px"
    top="6vh"
    append-to-body
    destroy-on-close
    @update:model-value="(val: boolean) => $emit('update:modelValue', val)"
  >
    <div v-loading="loading" class="detail-body">
      <el-alert v-if="loadError" type="error" :closable="false" :title="loadError" show-icon />

      <!-- 数据表区域：多表页签切换 -->
      <template v-if="!loadError">
        <div class="section-title">涉及数据表</div>
        <div v-if="tables.length" class="table-section">
          <el-tabs v-model="activeTable" class="table-tabs">
            <el-tab-pane v-for="table in tables" :key="table.tableName" :label="table.tableName" :name="table.tableName">
              <div class="table-meta">
                <div class="table-name-line">
                  <span class="table-name">{{ table.tableName }}</span>
                  <el-tag v-if="table.datasetName" size="small" effect="plain">{{ table.datasetName }}</el-tag>
                  <el-tag v-if="!table.registered" size="small" type="warning" effect="plain">未登记数据集</el-tag>
                </div>
                <div v-if="table.description" class="table-desc">{{ table.description }}</div>
              </div>

              <div class="sub-title">字段结构（{{ table.columns?.length || 0 }}）</div>
              <el-table :data="table.columns || []" size="small" border max-height="200" empty-text="暂无字段信息">
                <el-table-column prop="name" label="字段名" width="160" show-overflow-tooltip />
                <el-table-column prop="dataType" label="类型" width="110" show-overflow-tooltip />
                <el-table-column label="中文含义" min-width="200" show-overflow-tooltip>
                  <template #default="{ row }">
                    {{ [row.comment, row.meaning].filter(Boolean).join('；') || '-' }}
                  </template>
                </el-table-column>
                <el-table-column prop="role" label="角色" width="100" show-overflow-tooltip />
              </el-table>

              <div class="sub-title">样本数据（前 {{ previewLimit }} 行）</div>
              <el-alert v-if="table.previewError" type="warning" :closable="false" :title="table.previewError" show-icon />
              <el-table
                v-else
                :data="table.previewRows || []"
                size="small"
                border
                max-height="220"
                empty-text="该表暂无样本数据"
              >
                <el-table-column
                  v-for="col in previewColumns(table)"
                  :key="col"
                  :prop="col"
                  :label="col"
                  min-width="120"
                  show-overflow-tooltip
                />
              </el-table>
            </el-tab-pane>
          </el-tabs>
        </div>
        <el-empty v-else :image-size="60" description="未能识别到该卡片涉及的数据表" />
      </template>

      <!-- 地图多图层：选择要查看/编辑 SQL 的图层 -->
      <div v-if="layers.length > 1" class="layer-select-row">
        <span class="section-title">地图图层</span>
        <el-select
          v-model="selectedLayerId"
          size="small"
          style="width: 260px"
          :disabled="loading || saving"
          @change="onLayerChange"
        >
          <el-option v-for="layer in layers" :key="layer.id" :label="layer.name" :value="layer.id" />
        </el-select>
      </div>

      <!-- SQL 区域：可编辑保存 -->
      <div class="section-title">
        查询 SQL
        <el-tag size="small" effect="plain" class="source-tag">{{ sourceLabel }}</el-tag>
      </div>
      <el-input
        v-model="sqlText"
        type="textarea"
        :rows="10"
        resize="vertical"
        spellcheck="false"
        class="sql-editor"
        placeholder="仅支持单条只读 SELECT / WITH 查询语句"
        :disabled="loading"
      />
      <el-alert v-if="saveError" type="error" :closable="false" :title="saveError" show-icon class="save-error" />
      <div class="sql-tip">保存前会在卡片绑定的数据源上试跑；失败不会改动卡片与已保存 SQL。</div>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <el-button @click="$emit('update:modelValue', false)">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="loading || !sqlText.trim()" @click="saveSql">
          保存并执行
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '@/services/api'

const props = withDefaults(defineProps<{
  modelValue: boolean
  block?: any
  conversationId?: string
  topicId?: string
  /** 地图多图层场景：打开时直接定位的图层 id（每层数据库符号/溯源标志使用） */
  initialLayerId?: string
}>(), {
  block: null,
  conversationId: '',
  topicId: '',
  initialLayerId: ''
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved', block: any): void
}>()

const previewLimit = 20
const loading = ref(false)
const loadError = ref('')
const tables = ref<any[]>([])
const activeTable = ref('')
const sqlText = ref('')
const sqlSource = ref('generated')
const saving = ref(false)
const saveError = ref('')
const layers = ref<Array<{ id: string; name: string }>>([])
const selectedLayerId = ref('')

const dialogTitle = computed(() => {
  const title = props.block?.title
  return title ? `数据表与 SQL · ${title}` : '数据表与 SQL'
})

const sourceLabel = computed(() => {
  if (sqlSource.value === 'custom') return '自定义 SQL'
  if (sqlSource.value === 'generated') return '生成 SQL'
  if (sqlSource.value === 'prebuilt') return '旧版预置 SQL'
  return '查询 SQL'
})

function previewColumns(table: any): string[] {
  // 优先使用后端按字段结构对齐后的列顺序，保证样本数据列与字段结构严格一致
  if (Array.isArray(table?.previewColumns) && table.previewColumns.length) {
    return table.previewColumns
  }
  if (Array.isArray(table?.columns) && table.columns.length) {
    return table.columns.map((c: any) => c.name).filter(Boolean)
  }
  const first = (table?.previewRows || [])[0]
  return first && typeof first === 'object' ? Object.keys(first) : []
}

async function loadDetail() {
  if (!props.block?.id) return
  loading.value = true
  loadError.value = ''
  saveError.value = ''
  try {
    const res: any = await api.post('/topic/blocks/detail', {
      blockId: props.block.id,
      conversationId: props.conversationId || '',
      topicId: props.topicId || '',
      layerId: selectedLayerId.value || props.initialLayerId || ''
    })
    const data = res?.data || {}
    tables.value = Array.isArray(data.tables) ? data.tables : []
    activeTable.value = tables.value[0]?.tableName || ''
    sqlText.value = data.sql || ''
    sqlSource.value = data.sqlSource || props.block?.querySpec?.sqlSource || 'generated'
    layers.value = Array.isArray(data.layers) ? data.layers : []
    if (data.selectedLayerId) selectedLayerId.value = String(data.selectedLayerId)
    else if (layers.value.length === 1) selectedLayerId.value = layers.value[0].id
  } catch (e: any) {
    loadError.value = e?.serverMessage || e?.message || '加载卡片详情失败'
    tables.value = []
  } finally {
    loading.value = false
  }
}

function onLayerChange(layerId: string) {
  selectedLayerId.value = layerId
  loadDetail()
}

async function saveSql() {
  const sql = sqlText.value.trim()
  if (!sql || !props.block?.id || saving.value) return
  await postSave(sql, false)
}

async function postSave(sql: string, allowEmpty: boolean) {
  if (!props.block?.id) return
  saving.value = true
  saveError.value = ''
  try {
    const res: any = await api.post('/topic/blocks/sql', {
      blockId: props.block.id,
      sql,
      conversationId: props.conversationId || '',
      topicId: props.topicId || '',
      layerId: selectedLayerId.value || '',
      allowEmpty
    }, { timeout: 120000 })
    const updated = res?.data?.block
    if (updated) {
      emit('saved', updated)
      emit('update:modelValue', false)
      ElMessage.success('SQL 已保存并执行成功')
    } else {
      saveError.value = '保存失败：后端未返回更新后的卡片'
    }
  } catch (e: any) {
    const msg = String(e?.serverMessage || e?.message || 'SQL 保存失败')
    // 试跑返回 0 行时后端默认阻止覆盖原卡片：二次确认后允许保存空结果
    if (!allowEmpty && msg.includes('EMPTY_RESULT')) {
      saving.value = false
      const cleanMsg = msg.replace(/EMPTY_RESULT:?/g, '').trim()
      try {
        await ElMessageBox.confirm(cleanMsg, 'SQL 返回 0 行数据', {
          confirmButtonText: '仍要保存空结果',
          cancelButtonText: '返回修改',
          type: 'warning'
        })
      } catch {
        saveError.value = cleanMsg
        return
      }
      await postSave(sql, true)
      return
    }
    saveError.value = msg
    ElMessage.error(saveError.value)
  } finally {
    saving.value = false
  }
}

watch(
  () => [props.modelValue, props.block?.id, props.initialLayerId] as const,
  ([visible, blockId]) => {
    if (visible && blockId) {
      layers.value = []
      selectedLayerId.value = props.initialLayerId || ''
      loadDetail()
    }
  },
  { immediate: true }
)
</script>

<style scoped>
.detail-body { display: flex; flex-direction: column; gap: 10px; }
.section-title { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 600; color: #111827; }
.layer-select-row { display: flex; align-items: center; gap: 10px; }
.source-tag { font-weight: 400; }
.table-section { border: 1px solid #eef2f6; border-radius: 10px; padding: 6px 12px 12px; background: #fafcff; }
.table-tabs :deep(.el-tabs__header) { margin-bottom: 10px; }
.table-meta { margin-bottom: 8px; }
.table-name-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.table-name { font-size: 13px; font-weight: 600; color: #1f2937; font-family: Consolas, Monaco, monospace; }
.table-desc { margin-top: 4px; font-size: 12px; color: #6b7280; }
.sub-title { font-size: 12px; font-weight: 600; color: #475569; margin: 8px 0 6px; }
.sql-editor :deep(textarea) { font-family: Consolas, Monaco, 'Courier New', monospace; font-size: 12.5px; line-height: 1.6; }
.save-error { margin-top: 2px; }
.sql-tip { font-size: 12px; color: #94a3b8; }
.dialog-footer { display: flex; justify-content: flex-end; gap: 8px; }
</style>
