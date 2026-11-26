import { createRouter, createWebHistory } from 'vue-router'

import AppShell from './layouts/AppShell.vue'
import { useSessionStore } from './stores/session'

export const routes = [
  {
    path: '/login',
    name: 'login',
    component: () => import('./pages/LoginPage.vue'),
    meta: { title: '登录' },
  },
  {
    path: '/',
    component: AppShell,
    children: [
      { path: '', name: 'dashboard', component: () => import('./pages/DashboardPage.vue'), meta: { title: '工作台' } },
      { path: 'reports', name: 'reports', component: () => import('./pages/ReportsPage.vue'), meta: { title: '体检报告' } },
      {
        path: 'reports/:id',
        name: 'report-detail',
        component: () => import('./pages/ReportDetailPage.vue'),
        meta: { title: '报告核对' },
      },
      { path: 'search', name: 'search', component: () => import('./pages/SearchPage.vue'), meta: { title: '检索调试台' } },
      { path: 'plans', name: 'plans', component: () => import('./pages/PlansPage.vue'), meta: { title: '干预方案' } },
      {
        path: 'plans/:id',
        name: 'plan-detail',
        component: () => import('./pages/PlanDetailPage.vue'),
        meta: { title: '方案详情' },
      },
      {
        path: 'customers/:id/review',
        name: 'review',
        component: () => import('./pages/ReviewPage.vue'),
        meta: { title: '复评对比' },
      },
      { path: 'guidelines', name: 'guidelines', component: () => import('./pages/GuidelinesPage.vue'), meta: { title: '指南库' } },
      {
        path: ':pathMatch(.*)*',
        name: 'not-found',
        component: () => import('./pages/NotFoundPage.vue'),
        meta: { title: '页面不存在' },
      },
    ],
  },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach(async (to) => {
  const session = useSessionStore()
  if (!session.initialized) {
    await session.loadMe()
  }
  if (to.name === 'login') {
    return session.user ? { path: '/' } : true
  }
  if (!session.user) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  return true
})
