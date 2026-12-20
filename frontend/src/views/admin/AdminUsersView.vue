<script setup>
import { onMounted, ref } from 'vue'
import api from '../../api/client'
import { useAuthStore } from '../../stores/auth'
import { notify } from '../../notify'
import { formatDateTime } from '../../utils/format'
import PaginationBar from '../../components/PaginationBar.vue'
import { usePagination } from '../../composables/usePagination'
import {
  PASSWORD_MAX_LENGTH,
  PASSWORD_MIN_LENGTH,
  validateNewPassword,
} from '../../utils/validation'
import { confirmAction } from '../../utils/confirm'

const auth = useAuthStore()

const users = ref([])
const q = ref('')
const busyUuid = ref('')
const resetTarget = ref(null)
const submitting = ref(false)
const resetError = ref('')
const resetForm = ref({ password: '', confirmPassword: '' })

const { isLoading, page, pagination, load, goPage, setFirstPage } = usePagination(async (p) => {
  const params = { page: p, page_size: 10 }
  if (q.value.trim()) params.q = q.value.trim()
  const { data } = await api.get('/admin/users', { params })
  users.value = data.items
  return data.pagination
})

function applyFilter() {
  setFirstPage()
  load()
}

async function changeRole(user, event) {
  const role = event.target.value
  if (role === user.role) return
  busyUuid.value = user.uuid
  try {
    await api.patch(`/admin/users/${user.uuid}`, { role })
    notify(`已将 ${user.nickname} 的角色调整为${ROLE_LABELS[role] || role}`, 'success')
    await load()
  } catch {
    event.target.value = user.role
  } finally {
    busyUuid.value = ''
  }
}

async function toggleActive(user) {
  if (busyUuid.value) return
  const next = !user.is_active
  const verb = next ? '启用' : '禁用'
  const confirmed = await confirmAction(
    `确定${verb}用户「${user.nickname}」（${user.username}）吗？`,
    { title: `${verb}用户`, confirmText: verb, danger: !next }
  )
  if (!confirmed) return
  busyUuid.value = user.uuid
  try {
    await api.patch(`/admin/users/${user.uuid}`, { is_active: next })
    notify(`已${verb}用户 ${user.nickname}`, 'success')
    await load()
  } catch {
    // toast shown by interceptor
  } finally {
    busyUuid.value = ''
  }
}

async function clearLimits(user) {
  if (busyUuid.value) return
  const confirmed = await confirmAction(
    `确定清除用户「${user.nickname}」（${user.username}）的登录、修改密码和邀请码等限流记录吗？`,
    { title: '清除限流记录', confirmText: '清除', danger: true }
  )
  if (!confirmed) return
  busyUuid.value = user.uuid
  try {
    const { data } = await api.post(`/admin/users/${user.uuid}/clear-limits`)
    notify(
      data.cleared > 0
        ? `已清除 ${user.nickname} 的 ${data.cleared} 项限流记录`
        : `${user.nickname} 当前没有被限流的记录`,
      'success'
    )
    await load()
  } catch {
    // toast shown by interceptor
  } finally {
    busyUuid.value = ''
  }
}

function isSelf(user) {
  return user.uuid === auth.user?.uuid
}

const ROLE_LABELS = {
  user: '普通用户',
  reviewer: '审核员',
  admin: '管理员',
}

function openResetPassword(user) {
  if (busyUuid.value) return
  resetTarget.value = user
  resetForm.value = { password: '', confirmPassword: '' }
  resetError.value = ''
}

function closeResetPassword() {
  if (submitting.value) return
  resetTarget.value = null
}

async function submitResetPassword() {
  if (submitting.value || !resetTarget.value) return
  resetError.value = ''
  const { password, confirmPassword } = resetForm.value
  const passwordError = validateNewPassword(password, confirmPassword)
  if (passwordError) {
    resetError.value = passwordError
    return
  }
  submitting.value = true
  try {
    await api.post(
      `/admin/users/${resetTarget.value.uuid}/reset-password`,
      { new_password: password },
      { silent: true }
    )
    notify(`已重置 ${resetTarget.value.nickname} 的登录密码`, 'success')
    resetTarget.value = null
  } catch (err) {
    resetError.value = err.apiMessage || '重置密码失败，请稍后重试'
  } finally {
    submitting.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>用户管理</h1>
        <p>查看全部用户，启用 / 禁用账号、调整角色（普通用户 / 审核员 / 管理员）、重置密码或清除登录限流等受控状态。不能禁用或降级当前登录的管理员账号。</p>
      </div>
      <div class="actions">
        <input
          v-model="q"
          class="input"
          style="width: 220px"
          placeholder="搜索用户名 / 昵称"
          @keydown.enter.prevent="applyFilter"
        />
        <button class="btn" type="button" @click="applyFilter">搜索</button>
      </div>
    </div>

    <div class="card">
      <div v-if="isLoading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="users.length === 0" class="empty">没有找到用户。</div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>用户名</th>
              <th>昵称</th>
              <th>支行</th>
              <th>角色</th>
              <th>状态</th>
              <th>注册时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="user in users" :key="user.uuid">
              <td>
                <span class="mono small">{{ user.username }}</span>
                <span v-if="isSelf(user)" class="tag" style="margin-left: 4px">当前账号</span>
              </td>
              <td>{{ user.nickname }}</td>
              <td class="small">{{ user.branch }}</td>
              <td>
                <select
                  class="select"
                  style="width: 112px; padding: 4px 8px"
                  :value="user.role"
                  :disabled="isSelf(user) || busyUuid === user.uuid"
                  @change="changeRole(user, $event)"
                >
                  <option value="user">普通用户</option>
                  <option value="reviewer">审核员</option>
                  <option value="admin">管理员</option>
                </select>
              </td>
              <td>
                <span class="tag" :class="user.is_active ? 'tag-approved' : 'tag-rejected'">
                  {{ user.is_active ? '正常' : '已禁用' }}
                </span>
              </td>
              <td class="num small muted">{{ formatDateTime(user.created_at) }}</td>
              <td>
                <div class="actions" style="flex-wrap: nowrap">
                  <button
                    class="btn btn-sm"
                    :class="user.is_active ? 'btn-danger' : 'btn-primary'"
                    type="button"
                    :disabled="isSelf(user) || busyUuid === user.uuid"
                    @click="toggleActive(user)"
                  >
                    {{ user.is_active ? '禁用' : '启用' }}
                  </button>
                  <button
                    class="btn btn-sm"
                    type="button"
                    :disabled="busyUuid === user.uuid || submitting"
                    @click="openResetPassword(user)"
                  >
                    重置密码
                  </button>
                  <button
                    class="btn btn-sm"
                    type="button"
                    :disabled="busyUuid === user.uuid || submitting"
                    title="清除该用户的登录失败、修改密码、邀请码等限流记录"
                    @click="clearLimits(user)"
                  >
                    清除限制
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <PaginationBar
        :page="page"
        :pages="pagination.pages"
        :total="pagination.total"
        unit="位用户"
        @change="goPage"
      />
    </div>

    <div v-if="resetTarget" class="modal-backdrop" @click.self="closeResetPassword">
      <div class="modal" style="max-width: 440px" role="dialog" aria-modal="true" aria-label="重置用户密码">
        <div class="modal-header">
          <h2>重置密码</h2>
          <button class="modal-close" type="button" aria-label="关闭" :disabled="submitting" @click="closeResetPassword">
            ×
          </button>
        </div>
        <p class="muted" style="margin-top: 0">
          为用户 <strong>{{ resetTarget.nickname }}</strong>（{{ resetTarget.username }}）设置新的登录密码，请线下告知用户并提醒其尽快修改。
        </p>
        <form @submit.prevent="submitResetPassword">
          <div class="form-row">
            <label class="form-label" for="reset-pw">
              新密码（{{ PASSWORD_MIN_LENGTH }}–{{ PASSWORD_MAX_LENGTH }} 个字符）
            </label>
            <input
              id="reset-pw"
              v-model="resetForm.password"
              class="input"
              type="password"
              autocomplete="new-password"
              :minlength="PASSWORD_MIN_LENGTH"
              :maxlength="PASSWORD_MAX_LENGTH"
              required
            />
          </div>
          <div class="form-row">
            <label class="form-label" for="reset-pw-confirm">确认新密码</label>
            <input
              id="reset-pw-confirm"
              v-model="resetForm.confirmPassword"
              class="input"
              type="password"
              autocomplete="new-password"
              :minlength="PASSWORD_MIN_LENGTH"
              :maxlength="PASSWORD_MAX_LENGTH"
              required
            />
          </div>
          <p v-if="resetError" class="form-error">{{ resetError }}</p>
          <div class="actions" style="margin-top: 18px">
            <button class="btn btn-primary" type="submit" :disabled="submitting">
              <span v-if="submitting" class="spinner"></span>确认重置
            </button>
            <button class="btn btn-ghost" type="button" :disabled="submitting" @click="closeResetPassword">取消</button>
          </div>
        </form>
      </div>
    </div>
  </div>
</template>
