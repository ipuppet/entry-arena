<script setup>
import { onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import api from '../api/client'
import ScoreSummary from '../components/ScoreSummary.vue'
import ScoreFormula from '../components/ScoreFormula.vue'
import PracticeSessionTable from '../components/PracticeSessionTable.vue'
import AnswerDetailTable from '../components/AnswerDetailTable.vue'
import PaginationBar from '../components/PaginationBar.vue'
import { usePagination } from '../composables/usePagination'
import { formatDateTime, statusLabel } from '../utils/format'

const route = useRoute()

const items = ref([])
const statusFilter = ref('')
const statusOptions = [
  { value: '', label: '全部状态' },
  { value: 'finished', label: '已完成' },
  { value: 'in_progress', label: '进行中' },
  { value: 'abandoned', label: '已放弃' },
]

const detail = ref(null)
const detailLoading = ref(false)

const { loading, page, pagination, load, goPage, resetPage } = usePagination(async (p) => {
  const params = { page: p, page_size: 10 }
  if (statusFilter.value) params.status = statusFilter.value
  const { data } = await api.get('/practice/sessions', { params })
  items.value = data.items
  return data.pagination
}, { fallbackOnEmptyPage: true })

function changeFilter() {
  resetPage()
  load()
}

async function openDetail(uuid) {
  detail.value = null
  detailLoading.value = true
  try {
    const { data } = await api.get(`/practice/sessions/${uuid}`)
    detail.value = data.session
  } catch {
    detail.value = null
  } finally {
    detailLoading.value = false
  }
}

function closeDetail() {
  detail.value = null
}

onMounted(async () => {
  await load()
  if (typeof route.query.open === 'string' && route.query.open) {
    openDetail(route.query.open)
  }
})

watch(
  () => route.query.open,
  (uuid) => {
    if (typeof uuid === 'string' && uuid) openDetail(uuid)
  }
)
</script>
<template>
  <div>
    <div class="page-header">
      <div>
        <h1>练习历史</h1>
        <p>这里保存每一次练习的分数、正确率、用时与逐项作答明细。</p>
      </div>
      <div class="actions">
        <select v-model="statusFilter" class="select" style="width: 140px" @change="changeFilter">
          <option v-for="opt in statusOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
        </select>
      </div>
    </div>

    <div class="card">
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="items.length === 0" class="empty">
        暂无练习记录。<RouterLink to="/">去开始一次练习 →</RouterLink>
      </div>
      <PracticeSessionTable v-else :sessions="items" @open="openDetail" />

      <PaginationBar
        :page="page"
        :pages="pagination.pages"
        :total="pagination.total"
        unit="条"
        @change="goPage"
      />
    </div>

    <div v-if="detail || detailLoading" class="modal-backdrop" @click.self="closeDetail">
      <div class="modal modal-wide">
        <div class="modal-header">
          <div>
            <h2>练习详情</h2>
            <span v-if="detail" class="muted small">
              {{ detail.bank_name }}<template v-if="detail.competition"> · 比赛：{{ detail.competition.title }}</template>
              · {{ formatDateTime(detail.started_at) }} · {{ statusLabel(detail.status) }}
            </span>
          </div>
          <button class="modal-close" type="button" aria-label="关闭" @click="closeDetail">×</button>
        </div>

        <div v-if="detailLoading" class="loading-block"><span class="spinner"></span>加载明细…</div>
        <template v-else-if="detail">
          <ScoreSummary :result="detail" include-score />
          <ScoreFormula v-if="detail.status === 'finished'" :result="detail" />

          <div class="question-preview">
            <AnswerDetailTable :columns="detail.columns" :answers="detail.answers" variant="detail" />
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
