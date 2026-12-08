<template>
  <Layout>
    <div class="topic-view">
      <div class="view-head">
        <div class="view-title-wrap">
          <el-button text :icon="ArrowLeft" @click="goBack">返回</el-button>
          <h2 class="view-title">{{ topic?.title || '专题' }}</h2>
          <el-tag v-if="topic" size="small" effect="plain">{{ topic.blocks?.length || 0 }} 个板块</el-tag>
        </div>
        <div class="view-meta">
          <span v-if="topic?.createdAt">创建于 {{ topic.createdAt }}</span>
        </div>
      </div>
      <div v-loading="loading" class="view-body">
        <TopicBoard :blocks="topic?.blocks || []" :theme="topic?.theme || 'light'" readonly />
      </div>
    </div>
  </Layout>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { ArrowLeft } from '@element-plus/icons-vue'
import Layout from '@/components/Layout.vue'
import TopicBoard from '@/components/evaluation/TopicBoard.vue'
import api from '@/services/api'

const route = useRoute()
const router = useRouter()

const topic = ref<any>(null)
const loading = ref(true)

onMounted(async () => {
  const id = route.params.id as string
  if (!id) { loading.value = false; return }
  try {
    const res: any = await api.get(`/topic/${id}`)
    topic.value = res?.data || null
  } catch {
    ElMessage.warning('专题不存在或已删除')
  } finally {
    loading.value = false
  }
})

const goBack = () => router.push('/topic-customize')
</script>

<style scoped>
.topic-view { height: 100%; display: flex; flex-direction: column; padding: 16px 24px; }
.view-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.view-title-wrap { display: flex; align-items: center; gap: 10px; min-width: 0; }
.view-title { margin: 0; font-size: 18px; font-weight: 600; color: #111827; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.view-meta { font-size: 12px; color: #94a3b8; }
.view-body { flex: 1; min-height: 0; }
</style>
