<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { api } from '@/api/client'
import { useSessionStore } from '@/stores/session'

interface AuthConfig {
  auth_mode: 'session' | 'demo' | 'oidc'
  provider_name: string
  login_url: string | null
}

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

const email = ref('manager@example.com')
const password = ref('')
const error = ref('')
const submitting = ref(false)
const config = ref<AuthConfig | null>(null)
const configLoaded = ref(false)
const configError = ref('')

onMounted(async () => {
  try {
    config.value = await api.get<AuthConfig>('/api/v1/auth/config')
  } catch {
    configError.value = '认证配置加载失败，请稍后重试'
  } finally {
    configLoaded.value = true
  }
  if (route.query.error === 'oidc_unavailable') error.value = 'SSO 服务暂不可用，请稍后重试'
  else if (route.query.error) error.value = 'SSO 登录失败，请重试'
})

async function onSubmit() {
  error.value = ''
  submitting.value = true
  try {
    await session.login(email.value.trim(), password.value)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    const safe = redirect.startsWith('/') && !redirect.startsWith('//') && !redirect.startsWith('/\\')
    await router.replace(safe ? redirect : '/')
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '登录失败'
  } finally {
    submitting.value = false
  }
}

function reload() {
  window.location.reload()
}
</script>

<template>
  <main class="login-page">
    <section class="login-card">
      <div class="login-brand">
        <span class="brand-mark">知</span>
        <div>
          <h1>智行</h1>
          <p>检后健康干预平台</p>
        </div>
      </div>

      <div v-if="!configLoaded" class="login-loading">正在检查认证方式…</div>

      <div v-else-if="configError" class="login-error" role="alert">
        {{ configError }}
        <button class="btn ghost" type="button" @click="reload">重试</button>
      </div>

      <div v-else-if="config?.auth_mode === 'oidc'" class="login-sso">
        <a class="btn primary login-submit" :href="config.login_url ?? '/api/v1/auth/oidc/login'">
          使用 {{ config.provider_name || '企业 SSO' }} 登录
        </a>
        <p class="login-hint">将跳转到企业身份提供商完成登录；账号需已在智行开通。</p>
        <p v-if="error" class="login-error" role="alert">{{ error }}</p>
      </div>

      <form v-else class="login-form" @submit.prevent="onSubmit">
        <label>
          <span>邮箱</span>
          <input v-model="email" type="email" autocomplete="username" required />
        </label>
        <label>
          <span>密码</span>
          <input v-model="password" type="password" autocomplete="current-password" required />
        </label>
        <p v-if="error" class="login-error" role="alert">{{ error }}</p>
        <button class="btn primary login-submit" type="submit" :disabled="submitting">
          {{ submitting ? '登录中…' : '登录' }}
        </button>
      </form>

      <p v-if="!configError && config?.auth_mode !== 'oidc'" class="login-hint">        演示账号：manager@example.com / consultant@example.com / reviewer@example.com<br />
        密码由部署者通过 <code>DEMO_PASSWORD</code> 设置；本地开发默认见 README。
      </p>
    </section>
  </main>
</template>
