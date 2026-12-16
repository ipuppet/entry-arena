<script setup>
import { onMounted, ref } from 'vue'
import api from '../../api/client'
import { formatDateTime } from '../../utils/format'
import PaginationBar from '../../components/PaginationBar.vue'
import { usePagination } from '../../composables/usePagination'

const logs = ref([])
const action = ref('')
const targetType = ref('')

const { loading, page, pagination, load, goPage, resetPage } = usePagination(async (p) => {
  const params = { page: p, page_size: 20 }
  if (action.value) params.action = action.value
  if (targetType.value) params.target_type = targetType.value
  const { data } = await api.get('/admin/audit-logs', { params })
  logs.value = data.items
  return data.pagination
}, { fallbackOnEmptyPage: true })

const ACTIONS = [
  { value: 'user.update', label: '修改用户角色 / 状态' },
  { value: 'user.reset_password', label: '重置用户密码' },
  { value: 'user.clear_limits', label: '清除用户限流记录' },
  { value: 'bank.review', label: '审核题库' },
  { value: 'bank.delete', label: '管理员删除他人题库' },
  { value: 'competition_set.update', label: '指定 / 取消比赛套题' },
]

function actionLabel(value) {
  return ACTIONS.find((item) => item.value === value)?.label || value
}

function applyFilter() {
  resetPage()
  load()
}

function detailText(detail) {
  if (detail === null || detail === undefined) return '—'
  try {
    return JSON.stringify(detail, null, 2)
  } catch {
    return String(detail)
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>管理日志</h1>
        <p>记录管理员对用户、题库审核和比赛套题的关键操作，按时间倒序展示。</p>
      </div>
      <div class="actions">
        <select v-model="action" class="select" style="width: 210px" @change="applyFilter">
          <option value="">全部操作</option>
          <option v-for="item in ACTIONS" :key="item.value" :value="item.value">
            {{ item.label }}
          </option>
        </select>
        <select v-model="targetType" class="select" style="width: 130px" @change="applyFilter">
          <option value="">全部对象</option>
          <option value="user">用户</option>
          <option value="bank">题库</option>
        </select>
      </div>
    </div>

    <div class="card">
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="logs.length === 0" class="empty">暂无管理日志。</div>
      <div v-else class="table-wrap">
        <table class="table small-table">
          <thead>
            <tr>
              <th>时间</th>
              <th>管理员</th>
              <th>操作</th>
              <th>对象</th>
              <th>详情</th>
              <th>IP</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="log in logs" :key="log.id">
              <td class="num muted">{{ formatDateTime(log.created_at) }}</td>
              <td>
                <template v-if="log.actor">
                  {{ log.actor.nickname }}
                  <div class="muted small">{{ log.actor.username }}</div>
                </template>
                <span v-else class="muted">已删除用户</span>
              </td>
              <td>
                <span class="tag">{{ actionLabel(log.action) }}</span>
              </td>
              <td>
                {{ log.target_type }}
                <div v-if="log.target_uuid" class="muted small mono">{{ log.target_uuid }}</div>
              </td>
              <td>
                <pre class="audit-detail">{{ detailText(log.detail) }}</pre>
              </td>
              <td class="mono small muted">{{ log.ip || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <PaginationBar
        :page="page"
        :pages="pagination.pages"
        :total="pagination.total"
        unit="条日志"
        @change="goPage"
      />
    </div>
  </div>
</template>

<style scoped>
.audit-detail {
  margin: 0;
  max-width: 380px;
  max-height: 140px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: var(--mono);
  font-size: 0.76rem;
  line-height: 1.55;
  color: var(--text-muted);
}
</style>
