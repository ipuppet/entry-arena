<script setup>
import { onMounted, ref } from 'vue'
import api from '../api/client'
import { useAuthStore } from '../stores/auth'
import { columnsLabel, formatAccuracy, formatDateTime, formatScore } from '../utils/format'
import PracticeSessionTable from '../components/PracticeSessionTable.vue'
import PracticeStartDialog from '../components/PracticeStartDialog.vue'

const auth = useAuthStore()

const isLoading = ref(true)
const banks = ref([])
const stats = ref(null)
const pickerBank = ref(null)

async function load() {
  isLoading.value = true
  try {
    const [banksRes, statsRes] = await Promise.all([
      api.get('/banks', { params: { scope: 'available', page_size: 100 } }),
      api.get('/practice/stats/me', { params: { recent: 5 } }),
    ])
    banks.value = banksRes.data.items
    stats.value = statsRes.data
  } catch {
    // toast shown by interceptor
  } finally {
    isLoading.value = false
  }
}

function openPicker(bank) {
  pickerBank.value = bank
}

function closePicker() {
  pickerBank.value = null
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>开始练习</h1>
        <p>{{ auth.user?.nickname }}，选择一个题库并勾选要练习的列，开始今天的录入训练；也可以参加一场比赛检验速度、正确率与完成度。</p>
      </div>
      <div class="actions">
        <RouterLink class="btn" to="/competitions">进入比赛</RouterLink>
        <RouterLink class="btn" to="/banks">我的题库</RouterLink>
        <RouterLink class="btn btn-primary" to="/banks/new">新建题库</RouterLink>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card">
        <div class="label">练习次数</div>
        <div class="value">{{ stats?.session_count ?? '—' }}</div>
      </div>
      <div class="stat-card">
        <div class="label">平均分</div>
        <div class="value">{{ stats && stats.session_count ? Number(stats.avg_score).toFixed(1) : '—' }}</div>
      </div>
      <div class="stat-card">
        <div class="label">平均正确率</div>
        <div class="value">{{ stats && stats.session_count ? formatAccuracy(stats.avg_accuracy) : '—' }}</div>
      </div>
      <div class="stat-card">
        <div class="label">最高分</div>
        <div class="value">{{ stats && stats.session_count ? formatScore(stats.best_score) : '—' }}</div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>可用题库</span>
        <span v-if="!isLoading" class="muted small">共 {{ banks.length }} 个</span>
      </div>
      <div v-if="isLoading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="banks.length === 0" class="empty">
        暂无可用的公开题库。<br />
        你可以在「我的题库」中创建并练习自己的题库；设为公开并提交审核通过后，全体用户可用。
      </div>
      <div v-else class="bank-grid">
        <div v-for="bank in banks" :key="bank.uuid" class="bank-card">
          <h3>{{ bank.name }}</h3>
          <div class="desc">{{ bank.description || '暂无描述' }}</div>
          <div class="bank-columns">
            <span class="muted small">列：{{ columnsLabel(bank.columns) }}</span>
          </div>
          <div class="meta">
            <span class="tag tag-approved">{{ bank.question_count }} 题</span>
            <span v-if="bank.owner">{{ bank.owner.nickname }} · {{ bank.owner.branch }}</span>
            <span v-if="bank.visibility === 'private'" class="tag tag-private">私有</span>
          </div>
          <div class="footer">
            <button class="btn btn-primary" type="button" @click="openPicker(bank)">
              开始练习
            </button>
            <span class="muted small">更新于 {{ formatDateTime(bank.updated_at) }}</span>
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>最近练习</span>
        <RouterLink to="/history" class="small">查看全部历史 →</RouterLink>
      </div>
      <div v-if="isLoading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="!stats || stats.recent.length === 0" class="empty">还没有练习记录，选择一个题库开始吧。</div>
      <PracticeSessionTable v-else :sessions="stats.recent" compact />
    </div>

    <PracticeStartDialog v-if="pickerBank" :bank="pickerBank" @close="closePicker" />
  </div>
</template>

<style scoped>
.bank-columns {
  margin-top: -2px;
  margin-bottom: 8px;
  line-height: 1.5;
  word-break: break-word;
}
</style>
