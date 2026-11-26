<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { DEMO_IDENTITIES, useSessionStore } from '@/stores/session'

import { NAV_ITEMS, isNavActive } from './nav'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

const activePath = computed(
  () => NAV_ITEMS.find((item) => isNavActive(item.path, route.path))?.path ?? '',
)
const pageTitle = computed(() => (route.meta?.title as string | undefined) ?? '智行')
const selectedEmail = computed(() => session.user?.email ?? '')

// 不引额外 icon 依赖：5 个导航用内联 SVG path，颜色跟随菜单项
const NAV_ICONS: Record<string, string> = {
  Odometer: 'M4 15a8 8 0 1 1 16 0 M12 15l3-4',
  Document: 'M7 3h7l4 4v14H7z M14 3v5h5 M9 13h6 M9 17h6',
  Search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M20 20l-4-4',
  List: 'M8 6h12 M8 12h12 M8 18h12 M4 6h.01 M4 12h.01 M4 18h.01',
  Collection: 'M4 5h16v14H4z M4 10h16 M9 5v14',
}

onMounted(() => {
  void session.loadMe()
})

function onSelect(path: string) {
  if (path !== route.path) void router.push(path)
}

function onIdentityChange(event: Event) {
  const email = (event.target as HTMLSelectElement).value
  void session.switchTo(email)
}

async function onLogout() {
  try {
    await session.logout()
  } finally {
    await router.replace('/login')
  }
}
</script>

<template>
  <el-container class="shell">
    <el-aside width="236px" class="shell-side">
      <div class="brand">
        <span class="brand-mark">知</span>
        <div class="brand-text">
          <strong>智行</strong>
          <small>检后健康干预平台</small>
        </div>
      </div>

      <div class="nav-caption">工作区</div>
      <el-menu :default-active="activePath" class="shell-menu" @select="onSelect">
        <el-menu-item v-for="item in NAV_ITEMS" :key="item.path" :index="item.path">
          <svg class="nav-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
               stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path :d="NAV_ICONS[item.icon] ?? NAV_ICONS.List" />
          </svg>
          <span>{{ item.label }}</span>
        </el-menu-item>
      </el-menu>

      <div class="shell-side-foot">
        <div class="side-status"><span class="status-dot" />v0.10 · 本地演示</div>
        <a href="/docs" target="_blank" rel="noopener">API 文档</a>
      </div>
    </el-aside>

    <el-container>
      <el-header height="56px" class="shell-top">
        <div class="shell-title">{{ pageTitle }}</div>
        <div class="shell-top-right">
          <span class="org">{{ session.orgName || '—' }}</span>
          <span class="user">{{ session.userName }}</span>
          <span v-if="session.roleLabel" class="role-badge">{{ session.roleLabel }}</span>
          <span v-if="session.error" class="identity-error" :title="session.error">身份不可用</span>
          <template v-if="session.authMode === 'demo'">
            <select
              class="identity-select"
              :value="selectedEmail"
              aria-label="演示身份切换"
              @change="onIdentityChange"
            >
              <option v-for="identity in DEMO_IDENTITIES" :key="identity.email" :value="identity.email">
                {{ identity.label }}
              </option>
            </select>
            <span class="demo-note">演示身份（非安全边界）</span>
          </template>
          <button v-else class="btn ghost logout-btn" type="button" @click="onLogout">退出登录</button>
        </div>
      </el-header>

      <el-main class="shell-main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>
