<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import {
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  validateNewPassword,
} from '../utils/validation'

const router = useRouter()
const auth = useAuthStore()

const username = ref('')
const nickname = ref('')
const branch = ref('')
const password = ref('')
const confirmPassword = ref('')
const error = ref('')
const submitting = ref(false)

async function submit() {
  error.value = ''
  const name = username.value.trim()
  if (!/^[A-Za-z0-9_.-]{3,32}$/.test(name)) {
    error.value = '用户名须为 3–32 位字母、数字、下划线、点或短横线'
    return
  }
  if (!nickname.value.trim() || !branch.value.trim()) {
    error.value = '请填写昵称和支行'
    return
  }
  const passwordError = validateNewPassword(password.value, confirmPassword.value)
  if (passwordError) {
    error.value = passwordError
    return
  }
  submitting.value = true
  try {
    await auth.register({
      username: name,
      password: password.value,
      nickname: nickname.value.trim(),
      branch: branch.value.trim(),
    })
    router.replace('/')
  } catch {
    // toast shown by interceptor
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="auth-wrap">
    <h1 class="auth-title">注册账号</h1>
    <p class="auth-subtitle">注册后即可创建题库并开始练习</p>
    <div class="card">
      <form @submit.prevent="submit">
        <div class="form-row">
          <label class="form-label" for="reg-username">用户名</label>
          <input
            id="reg-username"
            v-model="username"
            class="input"
            autocomplete="username"
            placeholder="3–32 位字母、数字、下划线、点或短横线"
            required
            autofocus
          />
        </div>
        <div class="form-row">
          <label class="form-label" for="reg-nickname">昵称</label>
          <input id="reg-nickname" v-model="nickname" class="input" maxlength="32" required />
        </div>
        <div class="form-row">
          <label class="form-label" for="reg-branch">支行</label>
          <input id="reg-branch" v-model="branch" class="input" maxlength="64" required />
        </div>
        <div class="form-row">
          <label class="form-label" for="reg-password">
            密码（{{ PASSWORD_MIN_LENGTH }}–{{ PASSWORD_MAX_LENGTH }} 个字符）
          </label>
          <input
            id="reg-password"
            v-model="password"
            type="password"
            class="input"
            autocomplete="new-password"
            :placeholder="`${PASSWORD_MIN_LENGTH}–${PASSWORD_MAX_LENGTH} 个字符`"
            :minlength="PASSWORD_MIN_LENGTH"
            :maxlength="PASSWORD_MAX_LENGTH"
            required
          />
        </div>
        <div class="form-row">
          <label class="form-label" for="reg-confirm">确认密码</label>
          <input
            id="reg-confirm"
            v-model="confirmPassword"
            type="password"
            class="input"
            autocomplete="new-password"
            :minlength="PASSWORD_MIN_LENGTH"
            :maxlength="PASSWORD_MAX_LENGTH"
            required
          />
        </div>
        <p v-if="error" class="form-error">{{ error }}</p>
        <button class="btn btn-primary" style="width: 100%" type="submit" :disabled="submitting">
          <span v-if="submitting" class="spinner"></span>{{ submitting ? '注册中…' : '注册并登录' }}
        </button>
      </form>
      <p class="auth-footer">
        已有账号？<RouterLink to="/login">返回登录</RouterLink>
      </p>
    </div>
  </div>
</template>
