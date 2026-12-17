<template>
  <div class="login-page">
    <section class="login-hero">
      <div>
        <div class="brand">
          <div class="brand-logo">📚</div>
          <div>
            <div class="brand-name">BookAgent</div>
            <div class="brand-sub">智能图书整理助手</div>
          </div>
        </div>
      </div>

      <div>
        <h1>把豆瓣的书目分类能力，搬进你的本地书库</h1>
        <p class="lead">
          基于多 Agent 架构的本地电子书整理工具：扫描目录、到豆瓣匹配图书与标签，
          自动创建分类目录，单分类移动、多标签复制到每个类别目录，并在修改文件前请你确认。
        </p>
        <ul class="hero-points">
          <li><span class="dot">🔎</span><span>自动识别文件名中的书名 / 作者 / ISBN，到豆瓣匹配条目与标签</span></li>
          <li><span class="dot">🗂</span><span>智能筛选分类标签，过滤作者、出版社等噪声；多标签复制到每个类别目录</span></li>
          <li><span class="dot">🛡</span><span>执行前生成整理计划并等待人工确认（HitL），支持取消且不改动文件</span></li>
          <li><span class="dot">💬</span><span>整理完成后生成报告，可直接追问分类原因、未匹配图书与历史记录</span></li>
        </ul>
      </div>

      <div class="hero-foot">FastAPI · LangGraph · SSE · MCP · Vue 3</div>
    </section>

    <section class="login-panel">
      <div class="login-card">
        <h2>登录 BookAgent</h2>
        <p class="sub">使用演示账号进入工作台</p>

        <form @submit.prevent="submit">
          <div class="form-field">
            <label for="login-username">用户名</label>
            <input
              id="login-username"
              v-model="username"
              type="text"
              autocomplete="username"
              placeholder="请输入用户名"
            />
          </div>
          <div class="form-field">
            <label for="login-password">密码</label>
            <input
              id="login-password"
              v-model="password"
              type="password"
              autocomplete="current-password"
              placeholder="请输入密码"
            />
          </div>

          <div v-if="error" class="form-error">{{ error }}</div>

          <button class="btn btn-primary btn-lg login-submit" type="submit" :disabled="busy">
            <span v-if="busy" class="spinner"></span>
            {{ busy ? '登录中…' : '登录' }}
          </button>
        </form>

        <div v-if="demoAccounts.length" class="form-field">
          <label>演示账号（点击填充）</label>
          <div class="demo-accounts">
            <button
              v-for="acc in demoAccounts"
              :key="acc.username"
              type="button"
              class="demo-chip"
              @click="fill(acc)"
            >
              {{ acc.username }} / {{ acc.password }}（{{ acc.display_name }}）
            </button>
          </div>
          <div class="field-hint">也可在「使用指南」中查看全部功能说明。</div>
        </div>

        <div v-if="authEnabled === false" class="form-success">
          当前后端已关闭登录认证，<a href="#/" @click.prevent="enterDirect">直接进入工作台</a>。
        </div>

        <div class="login-tip">
          提示：整理操作只会作用于后端所在机器可访问的本地目录；默认请先查看整理计划，再确认执行。
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { auth, login } from '../auth'

const route = useRoute()
const router = useRouter()

const username = ref('student01')
const password = ref('')
const busy = ref(false)
const error = ref('')

const demoAccounts = computed(() => auth.meta?.demo_accounts || [])
const authEnabled = computed(() => {
  if (!auth.meta) return true
  return auth.meta.auth_enabled !== false
})

function fill(acc) {
  username.value = acc.username
  password.value = acc.password
  error.value = ''
}

function redirectTarget() {
  const target = route.query.redirect
  if (typeof target === 'string' && target.startsWith('/') && !target.startsWith('/login')) {
    return target
  }
  return '/'
}

async function submit() {
  if (busy.value) return
  error.value = ''
  if (!username.value.trim() || !password.value) {
    error.value = '请输入用户名和密码'
    return
  }
  busy.value = true
  try {
    await login(username.value.trim(), password.value)
    await router.replace(redirectTarget())
  } catch (err) {
    error.value = (err && err.message) || '登录失败，请稍后重试'
  } finally {
    busy.value = false
  }
}

function enterDirect() {
  router.replace('/')
}
</script>
