<template>
  <div v-if="!auth.ready" class="boot-screen">
    <span class="spinner"></span>
    <span>正在加载 BookAgent…</span>
  </div>
  <router-view v-else-if="isLoginRoute" />
  <AppLayout v-else-if="auth.user || !authEnabled" :user="auth.user" :meta="auth.meta" @logout="handleLogout">
    <router-view />
  </AppLayout>
  <div v-else class="boot-screen">
    <span class="spinner"></span>
    <span>正在跳转到登录页…</span>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppLayout from './components/AppLayout.vue'
import { auth, bootstrapAuth, logout } from './auth'

const route = useRoute()
const router = useRouter()

const isLoginRoute = computed(() => route.path === '/login')
const authEnabled = computed(() => !auth.meta || auth.meta.auth_enabled !== false)

function guard() {
  if (!auth.ready) return
  if (!authEnabled.value) {
    if (route.path === '/login') router.replace('/')
    return
  }
  if (!auth.user && route.path !== '/login') {
    router.replace({ path: '/login', query: { redirect: route.fullPath } })
  } else if (auth.user && route.path === '/login') {
    router.replace('/')
  }
}

function handleLogout() {
  logout()
  router.replace('/login')
}

function handleUnauthorized() {
  logout()
  if (route.path !== '/login') router.replace('/login')
}

watch(() => route.fullPath, () => guard())

onMounted(async () => {
  window.addEventListener('bookagent:unauthorized', handleUnauthorized)
  await bootstrapAuth()
  guard()
})

onBeforeUnmount(() => {
  window.removeEventListener('bookagent:unauthorized', handleUnauthorized)
})
</script>
