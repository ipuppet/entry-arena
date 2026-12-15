<script setup>
import { onMounted, ref } from 'vue'
import api from '../../api/client'
import { useAuthStore } from '../../stores/auth'
import { notify } from '../../notify'
import { formatDateTime } from '../../utils/format'

const PAGE_SIZE = 10
const auth = useAuthStore()

const loading = ref(true)
const users = ref([])
const q = ref('')
const page = ref(1)
const pagination = ref({ page: 1, page_size: PAGE_SIZE, total: 0, pages: 0 })
const busyUuid = ref('')
const resetTarget = ref(null)
const resetSaving = ref(false)
const resetError = ref('')
const resetForm = ref({ password: '', confirm: '' })

async function load() {
  loading.value = true
  try {
    const params = { page: page.value, page_size: PAGE_SIZE }
    if (q.value.trim()) params.q = q.value.trim()
    const { data } = await api.get('/admin/users', { params })
    users.value = data.items
    pagination.value = data.pagination
  } catch {
    // toast shown by interceptor
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  load()
}

function goPage(next) {
  if (next < 1 || next > pagination.value.pages || next === page.value) return
  page.value = next
  load()
}

async function changeRole(user, event) {
  const role = event.target.value
  if (role === user.role) return
  busyUuid.value = user.uuid
  try {
    await api.patch(`/admin/users/${user.uuid}`, { role })
    notify(`已将 ${user.nickname} 的角色调整为${role === 'admin' ? '管理员' : '普通用户'}`, 'success')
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
  if (!window.confirm(`确定${verb}用户「${user.nickname}」（${user.username}）吗？`)) return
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
  if (
    !window.confirm(
      `确定清除用户「${user.nickname}」（${user.username}）的登录、修改密码和邀请码等限流记录吗？`
    )
  )
    return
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

function openResetPassword(user) {
  if (busyUuid.value) return
  resetTarget.value = user
  resetForm.value = { password: '', confirm: '' }
  resetError.value = ''
}

function closeResetPassword() {
  if (resetSaving.value) return
  resetTarget.value = null
}

async function submitResetPassword() {
  if (resetSaving.value || !resetTarget.value) return
  resetError.value = ''
  const { password, confirm } = resetForm.value
  if (password.length < 8 || password.length > 128) {
    resetError.value = '新密码长度须为 8–128 个字符'
    return
  }
  if (password !== confirm) {
    resetError.value = '两次输入的密码不一致'
    return
  }
  resetSaving.value = true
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
    resetSaving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>用户管理</h1>
        <p>查看全部用户，启用 / 禁用账号、调整角色、重置密码或清除登录限流等受控状态。不能禁用或降级当前登录的管理员账号。</p>
      </div>
      <div class="actions">
        <input
          v-model="q"
          class="input"
          style="width: 220px"
          placeholder="搜索用户名 / 昵称"
          @keydown.enter.prevent="search"
        />
        <button class="btn" type="button" @click="search">搜索</button>
      </div>
    </div>

    <div class="card">
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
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
                    :disabled="busyUuid === user.uuid || resetSaving"
                    @click="openResetPassword(user)"
                  >
                    重置密码
                  </button>
                  <button
                    class="btn btn-sm"
                    type="button"
                    :disabled="busyUuid === user.uuid || resetSaving"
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

      <div v-if="pagination.pages > 1" class="pagination">
        <button class="btn btn-sm" type="button" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
        <span>第 {{ page }} / {{ pagination.pages }} 页，共 {{ pagination.total }} 位用户</span>
        <button class="btn btn-sm" type="button" :disabled="page >= pagination.pages" @click="goPage(page + 1)">
          下一页
        </button>
      </div>
    </div>

    <div v-if="resetTarget" class="modal-backdrop" @click.self="closeResetPassword">
      <div class="modal" style="max-width: 440px" role="dialog" aria-modal="true" aria-label="重置用户密码">
        <div class="modal-header">
          <h2>重置密码</h2>
          <button class="modal-close" type="button" aria-label="关闭" :disabled="resetSaving" @click="closeResetPassword">
            ×
          </button>
        </div>
        <p class="muted" style="margin-top: 0">
          为用户 <strong>{{ resetTarget.nickname }}</strong>（{{ resetTarget.username }}）设置新的登录密码，请线下告知用户并提醒其尽快修改。
        </p>
        <form @submit.prevent="submitResetPassword">
          <div class="field">
            <label class="label" for="reset-pw">新密码（8–128 个字符）</label>
            <input
              id="reset-pw"
              v-model="resetForm.password"
              class="input"
              type="password"
              autocomplete="new-password"
              minlength="8"
              maxlength="128"
              required
            />
          </div>
          <div class="field">
            <label class="label" for="reset-pw-confirm">确认新密码</label>
            <input
              id="reset-pw-confirm"
              v-model="resetForm.confirm"
              class="input"
              type="password"
              autocomplete="new-password"
              minlength="8"
              maxlength="128"
              required
            />
          </div>
          <p v-if="resetError" class="form-error">{{ resetError }}</p>
          <div class="actions" style="margin-top: 18px">
            <button class="btn btn-primary" type="submit" :disabled="resetSaving">
              <span v-if="resetSaving" class="spinner"></span>确认重置
            </button>
            <button class="btn btn-ghost" type="button" :disabled="resetSaving" @click="closeResetPassword">取消</button>
          </div>
        </form>
      </div>
    </div>
  </div>
</template>
