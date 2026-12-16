<script setup>
import { computed, ref } from 'vue'
import api from '../api/client'
import { notify } from '../notify'
import { useAuthStore } from '../stores/auth'
import {
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  validateNewPassword,
} from '../utils/validation'

const auth = useAuthStore()

const nickname = ref(auth.user?.nickname || '')
const branch = ref(auth.user?.branch || '')
const isSavingProfile = ref(false)

const nicknameLength = computed(() => Array.from(nickname.value.trim()).length)
const branchLength = computed(() => Array.from(branch.value.trim()).length)

const validationMessage = computed(() => {
  if (nicknameLength.value < 1) return '请填写昵称'
  if (nicknameLength.value > 32) return '昵称不能超过 32 个字符'
  if (branchLength.value < 1) return '请填写支行'
  if (branchLength.value > 64) return '支行不能超过 64 个字符'
  return ''
})

async function save() {
  if (isSavingProfile.value) return
  if (validationMessage.value) {
    notify(validationMessage.value, 'error')
    return
  }
  isSavingProfile.value = true
  try {
    await auth.updateProfile({
      nickname: nickname.value.trim(),
      branch: branch.value.trim(),
    })
    nickname.value = auth.user?.nickname || ''
    branch.value = auth.user?.branch || ''
    notify('个人资料已保存', 'success')
  } catch {
    // toast shown by interceptor
  } finally {
    isSavingProfile.value = false
  }
}

// ---------------- 偏好设置 ----------------

const isSavingPreferences = ref(false)
const prefShowErrorHints = ref(auth.user?.show_error_hints !== false)
const prefAllowRevision = ref(auth.user?.allow_answer_revision !== false)

async function savePreferences() {
  if (isSavingPreferences.value) return
  isSavingPreferences.value = true
  try {
    await auth.updatePreferences({
      show_error_hints: prefShowErrorHints.value,
      allow_answer_revision: prefAllowRevision.value,
    })
    prefShowErrorHints.value = auth.user?.show_error_hints !== false
    prefAllowRevision.value = auth.user?.allow_answer_revision !== false
    notify('偏好设置已保存', 'success')
  } catch {
    // toast shown by interceptor; keep the form as-is
  } finally {
    isSavingPreferences.value = false
  }
}

// ---------------- 修改密码 ----------------

const isSavingPassword = ref(false)
const pwError = ref('')
const pwForm = ref({ current_password: '', new_password: '', confirmPassword: '' })

async function submitPassword() {
  if (isSavingPassword.value) return
  pwError.value = ''
  const { current_password, new_password, confirmPassword } = pwForm.value
  if (!current_password) {
    pwError.value = '请输入当前密码'
    return
  }
  const passwordError = validateNewPassword(new_password, confirmPassword, { current: current_password })
  if (passwordError) {
    pwError.value = passwordError
    return
  }
  isSavingPassword.value = true
  try {
    await api.post(
      '/auth/change-password',
      { current_password, new_password },
      { silent: true }
    )
    pwForm.value = { current_password: '', new_password: '', confirmPassword: '' }
    notify('密码已修改，下次请使用新密码登录', 'success')
  } catch (err) {
    pwError.value = err.apiMessage || '修改密码失败，请稍后重试'
  } finally {
    isSavingPassword.value = false
  }
}
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>个人中心</h1>
        <p>管理你的个人资料、答题偏好和登录密码。</p>
      </div>
    </div>

    <section class="card profile-card" aria-labelledby="profile-info-title">
      <h2 id="profile-info-title" class="card-title">个人资料</h2>

      <div class="form-row">
        <label class="form-label" for="profile-username">用户名</label>
        <input
          id="profile-username"
          class="input"
          type="text"
          :value="auth.user?.username || ''"
          disabled
          readonly
        />
        <div class="form-hint">用户名暂不支持修改。</div>
      </div>

      <div class="form-row">
        <label class="form-label" for="profile-nickname">昵称 *</label>
        <input
          id="profile-nickname"
          v-model="nickname"
          class="input"
          type="text"
          maxlength="32"
          placeholder="请输入昵称"
        />
        <div class="form-hint">{{ nicknameLength }} / 32</div>
      </div>

      <div class="form-row">
        <label class="form-label" for="profile-branch">支行 *</label>
        <input
          id="profile-branch"
          v-model="branch"
          class="input"
          type="text"
          maxlength="64"
          placeholder="请输入所属支行"
        />
        <div class="form-hint">{{ branchLength }} / 64</div>
      </div>

      <p v-if="validationMessage" class="form-error">{{ validationMessage }}</p>

      <div class="row-actions" style="margin-top: 16px">
        <button class="btn btn-primary" type="button" :disabled="isSavingProfile || !!validationMessage" @click="save">
          <span v-if="isSavingProfile" class="spinner"></span>保存
        </button>
        <RouterLink class="btn btn-ghost" to="/">返回</RouterLink>
      </div>
    </section>

    <section class="card profile-card" aria-labelledby="profile-prefs-title">
      <h2 id="profile-prefs-title" class="card-title">偏好设置</h2>

      <form @submit.prevent="savePreferences">
        <label class="pref-option" for="pref-error-hints">
          <input id="pref-error-hints" v-model="prefShowErrorHints" type="checkbox" />
          <span>
            <strong>练习时提示输入错误的位置</strong>
            <small class="muted">开启后，提交每行时立即用红色标出错误项并保留输入值；关闭后完成行只用中性色显示，结束后仍可查看详细结果。</small>
          </span>
        </label>
        <label class="pref-option" for="pref-allow-revision">
          <input id="pref-allow-revision" v-model="prefAllowRevision" type="checkbox" />
          <span>
            <strong>练习时允许退回修改已提交的题目</strong>
            <small class="muted">开启后，答题过程中可点击已完成题目的任一输入项返回并重新编辑该行，保存后按新输入重新计分；关闭后每行提交后不能再修改。</small>
          </span>
        </label>
        <p class="muted small">
          以上偏好用于普通练习和未单独设置对应选项的比赛。比赛创建者设置了比赛级选项时，将以比赛设置为准。
        </p>
        <div class="actions" style="margin-top: 16px">
          <button class="btn btn-primary" type="submit" :disabled="isSavingPreferences">
            <span v-if="isSavingPreferences" class="spinner"></span>保存偏好
          </button>
        </div>
      </form>
    </section>

    <section class="card profile-card" aria-labelledby="profile-password-title">
      <h2 id="profile-password-title" class="card-title">修改密码</h2>

      <form class="password-form" @submit.prevent="submitPassword">
        <div class="form-row">
          <label class="form-label" for="pw-current">当前密码</label>
          <input
            id="pw-current"
            v-model="pwForm.current_password"
            class="input"
            type="password"
            autocomplete="current-password"
            required
          />
        </div>
        <div class="form-row">
          <label class="form-label" for="pw-new">
            新密码（{{ PASSWORD_MIN_LENGTH }}–{{ PASSWORD_MAX_LENGTH }} 个字符）
          </label>
          <input
            id="pw-new"
            v-model="pwForm.new_password"
            class="input"
            type="password"
            autocomplete="new-password"
            :minlength="PASSWORD_MIN_LENGTH"
            :maxlength="PASSWORD_MAX_LENGTH"
            required
          />
        </div>
        <div class="form-row">
          <label class="form-label" for="pw-confirm">确认新密码</label>
          <input
            id="pw-confirm"
            v-model="pwForm.confirmPassword"
            class="input"
            type="password"
            autocomplete="new-password"
            :minlength="PASSWORD_MIN_LENGTH"
            :maxlength="PASSWORD_MAX_LENGTH"
            required
          />
        </div>
        <p v-if="pwError" class="form-error">{{ pwError }}</p>
        <div class="actions" style="margin-top: 16px">
          <button class="btn btn-primary" type="submit" :disabled="isSavingPassword">
            <span v-if="isSavingPassword" class="spinner"></span>保存新密码
          </button>
        </div>
      </form>
    </section>
  </div>
</template>

<style scoped>
.profile-card {
  max-width: 640px;
}

.password-form {
  max-width: 420px;
}

.pref-option {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  cursor: pointer;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  margin-bottom: 12px;
}

.pref-option input {
  margin-top: 3px;
  width: 16px;
  height: 16px;
  flex: 0 0 auto;
}

.pref-option span {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.pref-option small {
  line-height: 1.6;
}
</style>
