<script setup>
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const username = ref('')
const password = ref('')
const remember = ref(false)
const submitting = ref(false)

async function submit() {
  if (!username.value.trim() || !password.value) return
  submitting.value = true
  try {
    await auth.login({ username: username.value.trim(), password: password.value, remember: remember.value })
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    router.replace(redirect.startsWith('/') ? redirect : '/')
  } catch {
    // toast is shown by the API interceptor
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="auth-wrap">
    <h1 class="auth-title">录入竞技场</h1>
    <p class="auth-subtitle">登录后开始业务录入练习、比赛与题库管理</p>
    <div class="card">
      <form @submit.prevent="submit">
        <div class="form-row">
          <label class="form-label" for="login-username">用户名</label>
          <input
            id="login-username"
            v-model="username"
            class="input"
            autocomplete="username"
            autofocus
            required
          />
        </div>
        <div class="form-row">
          <label class="form-label" for="login-password">密码</label>
          <input
            id="login-password"
            v-model="password"
            type="password"
            class="input"
            autocomplete="current-password"
            required
          />
        </div>
        <div class="form-row row-actions">
          <label class="row-actions" style="cursor: pointer">
            <input v-model="remember" type="checkbox" />
            <span class="small">记住登录</span>
          </label>
        </div>
        <button class="btn btn-primary" style="width: 100%" type="submit" :disabled="submitting">
          <span v-if="submitting" class="spinner"></span>{{ submitting ? '登录中…' : '登录' }}
        </button>
      </form>
      <p class="auth-footer">
        还没有账号？<RouterLink to="/register">立即注册</RouterLink>
      </p>
    </div>
  </div>
</template>
