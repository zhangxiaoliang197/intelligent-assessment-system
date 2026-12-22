import { createRouter, createWebHistory, RouteRecordRaw } from 'vue-router'
import Portal from '@/pages/Portal.vue'
import QAService from '@/pages/QAService.vue'
import IndicatorAnalysis from '@/pages/IndicatorAnalysis.vue'
import SolutionEvaluation from '@/pages/SolutionEvaluation.vue'
import KnowledgeBase from '@/pages/KnowledgeBase.vue'
import OntologyModel from '@/pages/OntologyModel.vue'
import OntologyEntry from '@/pages/OntologyEntry.vue'
import OntologyWorkbench from '@/pages/OntologyWorkbench.vue'
import OntologyBuild from '@/pages/OntologyBuild.vue'
import OntologyManualBuild from '@/pages/OntologyManualBuild.vue'
import OntologyMetaModelEdit from '@/pages/OntologyMetaModelEdit.vue'
import AdminSystem from '@/pages/AdminSystem.vue'
import InteractivePage from '@/pages/InteractivePage.vue'
import InteractiveView from '@/pages/InteractiveView.vue'
import SituationPageDialog from '@/pages/SituationPageDialog.vue'
import OntologyDetail from '@/pages/OntologyDetail.vue'
import TopicCustomize from '@/pages/TopicCustomize.vue'
import TopicView from '@/pages/TopicView.vue'
import TopicMapPage from '@/pages/TopicMapPage.vue'
import UnifiedChat from '@/pages/UnifiedChat.vue'

const routes: Array<RouteRecordRaw> = [
  {
    path: '/',
    name: 'Portal',
    component: Portal
  },
  {
    path: '/qa',
    name: 'QAService',
    component: QAService
  },
  {
    path: '/indicator',
    name: 'IndicatorAnalysis',
    component: IndicatorAnalysis
  },
  {
    path: '/evaluation',
    name: 'SolutionEvaluation',
    component: SolutionEvaluation
  },
  {
    path: '/knowledge',
    name: 'KnowledgeBase',
    component: KnowledgeBase
  },
  {
    path: '/ontology',
    name: 'OntologyEntry',
    component: OntologyEntry
  },
  {
    path: '/ontology/library',
    name: 'OntologyModel',
    component: OntologyModel
  },
  {
    // 新建本体模型
    path: '/ontology/ontology-model/new',
    name: 'OntologyMetaModelCreate',
    component: OntologyMetaModelEdit,
    meta: { title: '新建本体模型' }
  },
  {
    // 编辑本体模型
    path: '/ontology/ontology-model/:id/edit',
    name: 'OntologyMetaModelEdit',
    component: OntologyMetaModelEdit,
    meta: { title: '编辑本体模型' }
  },
  {
    path: '/ontology/:id',
    name: 'OntologyDetail',
    component: OntologyWorkbench,
    meta: { title: '动态本体工作台' }
  },
  {
    // 评估分析溯源/归因跳转：图谱高亮页（读取 sessionStorage 中的 ontology-focus）
    path: '/ontology-graph/:id',
    name: 'OntologyGraph',
    component: OntologyDetail,
    meta: { title: '动态本体图谱' }
  },
  {
    // 手动构建向导：?template={tplId} 触发本体模型预填骨架
    path: '/ontology/manual/:id',
    name: 'OntologyManualBuild',
    component: OntologyManualBuild,
    meta: { title: '手动构建本体' }
  },
  {
    path: '/ontology-build/:jobId',
    name: 'OntologyBuild',
    component: OntologyBuild,
    meta: { title: 'AI 构建' }
  },
  {
    path: '/admin',
    name: 'AdminSystem',
    component: AdminSystem
  },
  {
    // 态势页面主对话框（原"智能交互页面"门户入口）
    path: '/situation-page',
    name: 'SituationPageDialog',
    component: SituationPageDialog,
    meta: { title: '态势页面' }
  },
  {
    // 专题定制：左右分栏对话式生成可视化分析界面（板块化 dashboard）
    path: '/topic-customize',
    name: 'TopicCustomize',
    component: TopicCustomize,
    meta: { title: '专题定制' }
  },
  {
    // 专题共享访问（只读）
    path: '/topic/view/:id',
    name: 'TopicView',
    component: TopicView,
    meta: { title: '专题查看' }
  },
  {
    // 专题独立全屏地图页（新标签页打开，按 convId 同步当前会话地图图层）
    path: '/topic/map',
    name: 'TopicMap',
    component: TopicMapPage,
    meta: { title: '专题地图' }
  },
  {
    // 统一问答：一个入口覆盖知识问答/指标分析/评估分析所有场景
    path: '/unified',
    name: 'UnifiedChat',
    component: UnifiedChat,
    meta: { title: '统一问答' }
  },
  {
    // 态势页工作台（从主对话框"打开态势页面"进入；支持 ?pageId= 直达）
    path: '/interactive',
    name: 'InteractivePage',
    component: InteractivePage,
    meta: { title: '态势页面' }
  },
  {
    path: '/interactive/view/:pageId',
    name: 'InteractiveView',
    component: InteractiveView,
    meta: { title: '态势页面查看' }
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

export default router
