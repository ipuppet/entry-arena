<script setup>
import { onMounted, ref } from 'vue'
import api from '../../api/client'
import { formatDateTime, statusLabel } from '../../utils/format'

const PAGE_SIZE = 10
const statusFilter = ref('pending')
const statusOptions = [
  { value: 'pending', label: '待审核' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
  { value: 'draft', label: '草稿' },
  { value: '', label: '全部' },
]

const loading = ref(true)
const items = ref([])
const pagination = ref({ page: 1, page_size: PAGE_SIZE, total: 0, pages: 0 })
const page = ref(1)

async function load() {
  loading.value = true
  try {
    const params = { page: page.value, page_size: PAGE_SIZE }
    if (statusFilter.value) params.status = statusFilter.value
    const { data } = await api.get('/admin/banks', { params })
    items.value = data.items
    pagination.value = data.pagination
  } catch {
    // toast shown by interceptor
  } finally {
    loading.value = false
  }
}

function changeFilter() {
  page.value = 1
  load()
}

function goPage(next) {
  if (next < 1 || next > pagination.value.pages || next === page.value) return
  page.value = next
  load()
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>题库审核</h1>
        <p>审核通过后公开题库对全体用户可见并可开始练习；驳回必须填写原因。</p>
      </div>
      <div class="actions">
        <select v-model="statusFilter" class="select" style="width: 140px" @change="changeFilter">
          <option v-for="opt in statusOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
        </select>
      </div>
    </div>

    <div class="card">
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="items.length === 0" class="empty">没有符合条件的题库。</div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>题库</th>
              <th>创建者</th>
              <th class="text-right">题数</th>
              <th>状态</th>
              <th>提交 / 更新时间</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="bank in items" :key="bank.uuid">
              <td>
                <strong>{{ bank.name }}</strong>
                <div v-if="bank.description" class="muted small">{{ bank.description }}</div>
              </td>
              <td>
                {{ bank.owner?.nickname }}
                <div class="muted small">{{ bank.owner?.username }} · {{ bank.owner?.branch }}</div>
              </td>
              <td class="num text-right">{{ bank.question_count }}</td>
              <td><span class="tag" :class="`tag-${bank.status}`">{{ statusLabel(bank.status) }}</span></td>
              <td class="num small muted">{{ formatDateTime(bank.updated_at) }}</td>
              <td class="text-right">
                <RouterLink
                  class="btn btn-sm"
                  :class="bank.status === 'pending' ? 'btn-primary' : ''"
                  :to="{ name: 'admin-review-detail', params: { uuid: bank.uuid } }"
                >
                  {{ bank.status === 'pending' ? '审核' : '查看' }}
                </RouterLink>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="pagination.pages > 1" class="pagination">
        <button class="btn btn-sm" type="button" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
        <span>第 {{ page }} / {{ pagination.pages }} 页，共 {{ pagination.total }} 个</span>
        <button class="btn btn-sm" type="button" :disabled="page >= pagination.pages" @click="goPage(page + 1)">
          下一页
        </button>
      </div>
    </div>
  </div>
</template>
