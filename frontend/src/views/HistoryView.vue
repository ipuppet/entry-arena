<script setup>
import { onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import api from '../api/client'
import {
  columnsText,
  formatAccuracy,
  formatDateTime,
  formatDuration,
  formatScore,
  statusLabel,
} from '../utils/format'

const PAGE_SIZE = 10
const route = useRoute()

const loading = ref(true)
const items = ref([])
const pagination = ref({ page: 1, page_size: PAGE_SIZE, total: 0, pages: 0 })
const page = ref(1)
const statusFilter = ref('')
const statusOptions = [
  { value: '', label: '全部状态' },
  { value: 'finished', label: '已完成' },
  { value: 'in_progress', label: '进行中' },
  { value: 'abandoned', label: '已放弃' },
]

const detail = ref(null)
const detailLoading = ref(false)

async function load() {
  loading.value = true
  try {
    const params = { page: page.value, page_size: PAGE_SIZE }
    if (statusFilter.value) params.status = statusFilter.value
    const { data } = await api.get('/practice/sessions', { params })
    items.value = data.items
    pagination.value = data.pagination
  } catch {
    // toast shown by interceptor
  } finally {
    loading.value = false
  }
}

function goPage(next) {
  if (next < 1 || next > pagination.value.pages || next === page.value) return
  page.value = next
  load()
}

function changeFilter() {
  page.value = 1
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

function cellClass(a, index) {
  if (!a.fields_scored?.[index]) return 'cell-empty'
  return a.fields_correct?.[index] ? 'cell-ok' : 'cell-bad'
}

function isBlankValue(value) {
  return String(value ?? '').trim() === ''
}

function fieldResultText(a, index) {
  if (!a.fields_scored?.[index]) return '未完成 · 0 分'
  const points = formatScore(a.field_points?.[index] ?? 0)
  if (a.fields_correct?.[index]) return `正确 +${points} 分`
  const reason = isBlankValue(a.input_values?.[index]) ? '留空' : '错误'
  return `${reason} -${points} 分`
}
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
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>开始时间</th>
              <th>题库</th>
              <th>状态</th>
              <th class="text-right">得分</th>
              <th class="text-right">正确率</th>
              <th class="text-right">速度(字符/分)</th>
              <th class="text-right">正确 / 计分项 / 总项数</th>
              <th class="text-right">用时</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in items" :key="s.uuid">
              <td class="num small">{{ formatDateTime(s.started_at) }}</td>
              <td>
                {{ s.bank_name }}
                <div v-if="s.columns?.length" class="muted small">列：{{ columnsText(s.columns) }}</div>
                <div v-if="s.competition" class="muted small">比赛：{{ s.competition.title }}</div>
              </td>
              <td><span class="tag" :class="`tag-${s.status}`">{{ statusLabel(s.status) }}</span></td>
              <td class="num text-right">
                {{ s.status === 'finished' ? formatScore(s.score) : '—' }}
                <div v-if="s.status === 'finished' && s.competition && !s.threshold_met" class="muted small">未达阈值</div>
              </td>
              <td class="num text-right">{{ s.status === 'finished' ? formatAccuracy(s.accuracy) : '—' }}</td>
              <td class="num text-right">{{ s.status === 'finished' ? s.speed_cpm : '—' }}</td>
              <td class="num text-right">
                {{ s.correct_count }} / {{ s.answered_count }} / {{ s.total_count }}
              </td>
              <td class="num text-right">{{ s.status === 'finished' ? formatDuration(s.duration_ms) : '—' }}</td>
              <td class="text-right">
                <RouterLink
                  v-if="s.status === 'in_progress'"
                  :to="{ name: 'practice', params: { sessionUuid: s.uuid } }"
                  class="btn btn-sm btn-primary"
                >
                  {{ s.competition ? '继续答题' : '继续练习' }}
                </RouterLink>
                <button class="btn btn-sm" type="button" style="margin-left: 6px" @click="openDetail(s.uuid)">
                  详情
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="pagination.pages > 1" class="pagination">
        <button class="btn btn-sm" type="button" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
        <span>第 {{ page }} / {{ pagination.pages }} 页，共 {{ pagination.total }} 条</span>
        <button class="btn btn-sm" type="button" :disabled="page >= pagination.pages" @click="goPage(page + 1)">
          下一页
        </button>
      </div>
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
          <div class="stat-grid">
            <div class="stat-card">
              <div class="label">得分</div>
              <div class="value">{{ formatScore(detail.score) }}</div>
            </div>
            <div class="stat-card">
              <div class="label">正确率</div>
              <div class="value">{{ formatAccuracy(detail.accuracy) }}</div>
            </div>
            <div class="stat-card">
              <div class="label">录入速度（字符/分）</div>
              <div class="value">{{ detail.speed_cpm }}</div>
            </div>
            <div class="stat-card">
              <div class="label">用时</div>
              <div class="value">{{ formatDuration(detail.duration_ms) }}</div>
            </div>
            <div class="stat-card">
              <div class="label">正确 / 错误或留空 / 未完成（项）</div>
              <div class="value">
                {{ detail.correct_count }} / {{ detail.wrong_count }} /
                {{ detail.total_count - detail.answered_count }}
              </div>
            </div>
          </div>

          <div v-if="detail.competition && !detail.threshold_met" class="form-error" style="margin-bottom: 12px">
            未达到比赛阈值，本次比赛得分记为 0 分（原始得分 {{ formatScore(detail.raw_score) }} 分）。
          </div>
          <p class="score-rule muted">
            计分规则：每个输入项独立判定，按字符难度加权：
            <strong>数字/标点 0.6 分，小写字母 0.7 分，大写字母/符号 0.9 分，汉字等其他文字 1.4 分，其余字符 0.7 分</strong>
            （空白不计分）。正确项得应得分值；错误或留空项扣相同分值（可扣成负分）；最后一个非空输入之后尚未完成的内容记 0 分（不加不扣）。
          </p>
          <div class="question-preview">
            <div class="table-wrap">
              <table class="table small-table">
                <thead>
                  <tr>
                    <th>题号</th>
                    <th v-for="col in detail.columns" :key="`ht-${col.key}`">{{ col.header }}</th>
                    <th v-for="col in detail.columns" :key="`hi-${col.key}`">输入{{ col.header }}</th>
                    <th class="text-right">用时</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="a in detail.answers" :key="a.seq">
                    <td class="num muted">{{ a.seq }}</td>
                    <td
                      v-for="(col, index) in detail.columns"
                      :key="`ht-${a.seq}-${col.key}`"
                      class="num detail-value"
                    >
                      {{ a.target_values?.[index] }}
                    </td>
                    <td
                      v-for="(col, index) in detail.columns"
                      :key="`hi-${a.seq}-${col.key}`"
                      class="num detail-value"
                      :class="cellClass(a, index)"
                    >
                      <template v-if="!a.answered && !a.fields_scored?.[index]">
                        <span class="muted">—</span>
                      </template>
                      <template v-else>
                        <span class="cell-value">
                          {{ !isBlankValue(a.input_values?.[index]) ? a.input_values[index] : '（空）' }}
                        </span>
                        <small class="cell-result">{{ fieldResultText(a, index) }}</small>
                      </template>
                    </td>
                    <td class="num text-right">{{ a.elapsed_ms != null ? formatDuration(a.elapsed_ms) : '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
:deep(.small-table td),
:deep(.small-table th) {
  white-space: normal;
  vertical-align: top;
}

.detail-value {
  max-width: 220px;
  word-break: break-word;
}

.score-rule {
  margin: 0 0 10px;
  font-size: 0.86rem;
}

.cell-value {
  display: inline-block;
}

.cell-result {
  display: block;
  margin-top: 2px;
  font-size: 0.72rem;
  color: var(--text-muted);
}

.cell-ok .cell-value,
.cell-ok .cell-result {
  color: var(--success);
}

.cell-bad .cell-value,
.cell-bad .cell-result {
  color: var(--danger);
  font-weight: 700;
}

.cell-empty .cell-result {
  color: var(--text-muted);
}
</style>
