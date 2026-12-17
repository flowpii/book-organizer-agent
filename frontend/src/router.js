import { createRouter, createWebHashHistory } from 'vue-router'

import LoginView from './views/LoginView.vue'

const routes = [
  {
    path: '/login',
    name: 'login',
    component: LoginView,
    meta: { title: '登录', public: true },
  },
  {
    path: '/',
    name: 'dashboard',
    component: () => import('./views/DashboardView.vue'),
    meta: { title: '首页', subtitle: '工作台总览 · 最近整理与数据统计' },
  },
  {
    path: '/chat',
    name: 'chat',
    component: () => import('./views/ChatView.vue'),
    meta: { title: '智能问答', subtitle: '自然语言下达整理指令，或基于整理报告提问' },
  },
  {
    path: '/organize',
    name: 'organize',
    component: () => import('./views/OrganizeView.vue'),
    meta: { title: '目录整理', subtitle: '填写目录与选项，生成计划并确认执行' },
  },
  {
    path: '/reports',
    name: 'reports',
    component: () => import('./views/ReportsView.vue'),
    meta: { title: '整理报告', subtitle: '每次整理执行的完整记录' },
  },
  {
    path: '/reports/:id',
    name: 'report-detail',
    component: () => import('./views/ReportDetailView.vue'),
    meta: { title: '报告详情', subtitle: '逐本明细、分类分布与执行结果' },
  },
  {
    path: '/history',
    name: 'history',
    component: () => import('./views/HistoryView.vue'),
    meta: { title: '历史会话', subtitle: '查看、继续或删除历史对话' },
  },
  {
    path: '/guide',
    name: 'guide',
    component: () => import('./views/GuideView.vue'),
    meta: { title: '使用指南', subtitle: '功能说明、示例指令与常见问题' },
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHashHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

export default router
