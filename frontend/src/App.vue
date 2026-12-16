<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api from './api/client'
import { useAuthStore } from './stores/auth'
import { dismissToast, notify, toasts } from './notify'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const showChrome = computed(() => auth.isAuthenticated && !route.meta.public)

const showPasswordModal = ref(false)
const pwSaving = ref(false)
const pwError = ref('')
const pwForm = ref({ current_password: '', new_password: '', confirm: '' })

const showPrefsModal = ref(false)
const prefsSaving = ref(false)
const prefShowErrorHints = ref(true)
const prefAllowRevision = ref(true)

function openPrefsModal() {
  prefShowErrorHints.value = auth.user?.show_error_hints !== false
  prefAllowRevision.value = auth.user?.allow_answer_revision !== false
  showPrefsModal.value = true
}

function closePrefsModal() {
  if (prefsSaving.value) return
  showPrefsModal.value = false
}

async function savePreferences() {
  if (prefsSaving.value) return
  prefsSaving.value = true
  try {
    await auth.updatePreferences({
      show_error_hints: prefShowErrorHints.value,
      allow_answer_revision: prefAllowRevision.value,
    })
    showPrefsModal.value = false
    notify('偏好设置已保存', 'success')
  } catch {
    // toast shown by interceptor; keep the modal open
  } finally {
    prefsSaving.value = false
  }
}

function openPasswordModal() {
  pwForm.value = { current_password: '', new_password: '', confirm: '' }
  pwError.value = ''
  showPasswordModal.value = true
}

function closePasswordModal() {
  if (pwSaving.value) return
  showPasswordModal.value = false
}

async function submitPassword() {
  if (pwSaving.value) return
  pwError.value = ''
  const { current_password, new_password, confirm } = pwForm.value
  if (!current_password) {
    pwError.value = '请输入当前密码'
    return
  }
  if (new_password.length < 8 || new_password.length > 128) {
    pwError.value = '新密码长度须为 8–128 个字符'
    return
  }
  if (new_password !== confirm) {
    pwError.value = '两次输入的新密码不一致'
    return
  }
  if (new_password === current_password) {
    pwError.value = '新密码不能与当前密码相同'
    return
  }
  pwSaving.value = true
  try {
    await api.post(
      '/auth/change-password',
      { current_password, new_password },
      { silent: true }
    )
    showPasswordModal.value = false
    notify('密码已修改，下次请使用新密码登录', 'success')
  } catch (err) {
    pwError.value = err.apiMessage || '修改密码失败，请稍后重试'
  } finally {
    pwSaving.value = false
  }
}

async function handleLogout() {
  await auth.logout()
  router.push({ name: 'login' })
}
</script>

<template>
  <div class="app-shell">
    <header v-if="showChrome" class="topbar">
      <div class="topbar-inner">
        <RouterLink class="brand" to="/">⌨️ 录入竞技场</RouterLink>
        <nav class="nav">
          <RouterLink to="/" exact-active-class="active">练习</RouterLink>
          <RouterLink to="/banks" active-class="active">题库</RouterLink>
          <RouterLink to="/competitions" active-class="active">比赛</RouterLink>
          <RouterLink to="/history" active-class="active">历史</RouterLink>
          <RouterLink to="/scoring" active-class="active">计分说明</RouterLink>
          <template v-if="auth.isAdmin">
            <RouterLink to="/admin/reviews" active-class="active">审核</RouterLink>
            <RouterLink to="/admin/sets" active-class="active">套题</RouterLink>
            <RouterLink to="/admin/users" active-class="active">用户</RouterLink>
            <RouterLink to="/admin/audit" active-class="active">日志</RouterLink>
          </template>
        </nav>
        <div class="user-menu">
          <RouterLink class="user-meta user-profile-link" to="/profile" title="编辑个人资料">
            {{ auth.user?.nickname }}
            <small v-if="auth.isAdmin" class="role-badge">管理员</small>
          </RouterLink>
          <button class="btn btn-ghost btn-sm" type="button" @click="openPrefsModal">偏好设置</button>
          <button class="btn btn-ghost btn-sm" type="button" @click="openPasswordModal">修改密码</button>
          <button class="btn btn-ghost btn-sm" type="button" @click="handleLogout">退出</button>
        </div>
      </div>
    </header>

    <main class="main">
      <RouterView />
    </main>

    <div class="toast-container" aria-live="polite">
      <div v-for="t in toasts" :key="t.id" class="toast" :class="`toast-${t.type}`" role="status">
        <span class="toast-message">{{ t.message }}</span>
        <button
          class="toast-close"
          type="button"
          aria-label="关闭消息"
          title="关闭消息"
          @click="dismissToast(t.id)"
        >
          ×
        </button>
      </div>
    </div>

    <div v-if="showPasswordModal" class="modal-backdrop" @click.self="closePasswordModal">
      <div class="modal" style="max-width: 440px" role="dialog" aria-modal="true" aria-label="修改密码">
        <div class="modal-header">
          <h2>修改密码</h2>
          <button class="modal-close" type="button" aria-label="关闭" :disabled="pwSaving" @click="closePasswordModal">
            ×
          </button>
        </div>
        <form @submit.prevent="submitPassword">
          <div class="field">
            <label class="label" for="pw-current">当前密码</label>
            <input
              id="pw-current"
              v-model="pwForm.current_password"
              class="input"
              type="password"
              autocomplete="current-password"
              required
            />
          </div>
          <div class="field">
            <label class="label" for="pw-new">新密码（8–128 个字符）</label>
            <input
              id="pw-new"
              v-model="pwForm.new_password"
              class="input"
              type="password"
              autocomplete="new-password"
              minlength="8"
              maxlength="128"
              required
            />
          </div>
          <div class="field">
            <label class="label" for="pw-confirm">确认新密码</label>
            <input
              id="pw-confirm"
              v-model="pwForm.confirm"
              class="input"
              type="password"
              autocomplete="new-password"
              minlength="8"
              maxlength="128"
              required
            />
          </div>
          <p v-if="pwError" class="form-error">{{ pwError }}</p>
          <div class="actions" style="margin-top: 18px">
            <button class="btn btn-primary" type="submit" :disabled="pwSaving">
              <span v-if="pwSaving" class="spinner"></span>保存新密码
            </button>
            <button class="btn btn-ghost" type="button" :disabled="pwSaving" @click="closePasswordModal">取消</button>
          </div>
        </form>
      </div>
    </div>

    <div v-if="showPrefsModal" class="modal-backdrop" @click.self="closePrefsModal">
      <div class="modal" style="max-width: 480px" role="dialog" aria-modal="true" aria-label="偏好设置">
        <div class="modal-header">
          <h2>偏好设置</h2>
          <button class="modal-close" type="button" aria-label="关闭" :disabled="prefsSaving" @click="closePrefsModal">
            ×
          </button>
        </div>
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
              <small class="muted">开启后，答题过程中可点击已完成题目的题号返回并重新编辑该行，保存后按新输入重新计分；关闭后每行提交后不能再修改。</small>
            </span>
          </label>
          <p class="muted small">
            以上偏好用于普通练习和未单独设置对应选项的比赛。比赛创建者设置了比赛级选项时，将以比赛设置为准。
          </p>
          <div class="actions" style="margin-top: 18px">
            <button class="btn btn-primary" type="submit" :disabled="prefsSaving">
              <span v-if="prefsSaving" class="spinner"></span>保存偏好
            </button>
            <button class="btn btn-ghost" type="button" :disabled="prefsSaving" @click="closePrefsModal">取消</button>
          </div>
        </form>
      </div>
    </div>
  </div>
</template>

<style scoped>
.user-profile-link {
  border-radius: 6px;
  padding: 3px 6px;
  transition: color 0.12s ease, background 0.12s ease;
}

.user-profile-link:hover {
  color: var(--text);
  background: var(--surface-2);
  text-decoration: none;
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
