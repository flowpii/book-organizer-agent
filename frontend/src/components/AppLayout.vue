<template>
  <div class="app-shell">
    <aside class="sidebar">
      <div class="brand" @click="$router.push('/')">
        <div class="brand-logo">📚</div>
        <div class="brand-text">
          <div class="brand-name">BookAgent</div>
          <div class="brand-sub">智能图书整理助手</div>
        </div>
      </div>

      <nav class="side-nav">
        <div class="nav-section">工作台</div>
        <router-link
          v-for="item in mainNav"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ active: isActive(item) }"
        >
          <span class="nav-icon">{{ item.icon }}</span>
          <span>{{ item.label }}</span>
        </router-link>

        <div class="nav-section">帮助</div>
        <router-link to="/guide" class="nav-item" :class="{ active: isActive({ to: '/guide' }) }">
          <span class="nav-icon">🧭</span>
          <span>使用指南</span>
        </router-link>
      </nav>

      <div class="side-footer">
        <div class="agent-pill">🤖 双 Agent 在线 · MCP 工具已连接</div>
        <div class="user-box">
          <div class="avatar">{{ initial }}</div>
          <div class="user-meta">
            <div class="user-name">{{ user?.display_name || user?.username || '用户' }}</div>
            <div class="user-role">{{ roleText }}</div>
          </div>
          <button v-if="authEnabled" class="logout-btn" title="退出登录" @click="$emit('logout')">
            ⏻
          </button>
        </div>
      </div>
    </aside>

    <div class="main-wrap">
      <header class="topbar">
        <div>
          <div class="page-title">{{ pageTitle }}</div>
          <div class="page-sub">{{ pageSub }}</div>
        </div>
        <div class="topbar-right">
          <span class="pill">{{ authEnabled ? '已登录' : '本地模式' }}</span>
          <span v-if="meta" class="pill pill-blue">
            {{ meta.llm_enabled ? 'LLM 增强' : '离线规则模式' }}
          </span>
          <span class="topbar-user">👤 {{ user?.display_name || user?.username }}</span>
        </div>
      </header>
      <main class="content">
        <slot />
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const props = defineProps({
  user: { type: Object, default: null },
  meta: { type: Object, default: null },
})
defineEmits(['logout'])

const route = useRoute()

const mainNav = [
  { to: '/', label: '首页', icon: '🏠' },
  { to: '/chat', label: '智能问答', icon: '💬' },
  { to: '/organize', label: '目录整理', icon: '📂' },
  { to: '/reports', label: '整理报告', icon: '📊' },
  { to: '/history', label: '历史会话', icon: '🕘' },
]

const initial = computed(() => {
  const name = props.user?.display_name || props.user?.username || 'U'
  return String(name).trim().charAt(0).toUpperCase()
})

const roleText = computed(() => {
  const role = props.user?.role
  if (role === 'admin') return '管理员'
  if (props.meta && !props.meta.auth_enabled) return '本地免登录'
  return '普通用户'
})

const authEnabled = computed(() => !props.meta || props.meta.auth_enabled !== false)

const pageTitle = computed(() => route.meta.title || 'BookAgent')
const pageSub = computed(() => route.meta.subtitle || '')

function isActive(item) {
  if (item.to === '/') return route.path === '/'
  if (item.to === '/reports') return route.path.startsWith('/reports')
  return route.path === item.to || route.path.startsWith(item.to + '/')
}
</script>
