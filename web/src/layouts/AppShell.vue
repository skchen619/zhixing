<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useSessionStore } from '@/stores/session'

import { NAV_ITEMS, isNavActive } from './nav'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

const activePath = computed(
  () => NAV_ITEMS.find((item) => isNavActive(item.path, route.path))?.path ?? '',
)
const pageTitle = computed(() => (route.meta?.title as string | undefined) ?? '知衡')

function onSelect(path: string) {
  if (path !== route.path) void router.push(path)
}
</script>

<template>
  <el-container class="shell">
    <el-aside width="212px" class="shell-side">
      <div class="brand">
        <span class="brand-mark">知</span>
        <div class="brand-text">
          <strong>知衡</strong>
          <small>检后健康干预平台</small>
        </div>
      </div>

      <el-menu :default-active="activePath" class="shell-menu" @select="onSelect">
        <el-menu-item v-for="item in NAV_ITEMS" :key="item.path" :index="item.path">
          {{ item.label }}
        </el-menu-item>
      </el-menu>

      <div class="shell-side-foot">
        <a href="/legacy/" target="_blank" rel="noopener">旧版界面（回滚兜底）</a>
        <a href="/docs" target="_blank" rel="noopener">API 文档</a>
      </div>
    </el-aside>

    <el-container>
      <el-header height="56px" class="shell-top">
        <div class="shell-title">{{ pageTitle }}</div>
        <div class="shell-top-right">
          <span class="org">{{ session.orgName }}</span>
          <span class="user">{{ session.userName }}</span>
        </div>
      </el-header>

      <el-main class="shell-main">
        <router-view />
      </el-main>
    </el-container>
  </el-container>
</template>
