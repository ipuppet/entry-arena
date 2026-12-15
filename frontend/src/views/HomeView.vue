<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import api from '../api/client'
import { useAuthStore } from '../stores/auth'
import { usePracticeStore } from '../stores/practice'
import {
  columnsText,
  formatAccuracy,
  formatDateTime,
  formatDuration,
  formatScore,
  statusLabel,
} from '../utils/format'
import ColumnPicker from '../components/ColumnPicker.vue'

const router = useRouter()
const auth = useAuthStore()
const practice = usePracticeStore()

const loading = ref(true)
const banks = ref([])
const stats = ref(null)
const startingUuid = ref('')
const pickerBank = ref(null)
const selectedKeys = ref([])

async function load() {
  loading.value = true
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
    loading.value = false
  }
}

function openPicker(bank) {
  if (startingUuid.value) return
  pickerBank.value = bank
  selectedKeys.value = (bank.columns || []).map((col) => col.key)
}

function closePicker() {
  if (startingUuid.value) return
  pickerBank.value = null
  selectedKeys.value = []
}

async function confirmPractice() {
  const bank = pickerBank.value
  if (!bank || selectedKeys.value.length === 0 || startingUuid.value) return
  startingUuid.value = bank.uuid
  try {
    const sessionUuid = await practice.start(bank.uuid, selectedKeys.value)
    pickerBank.value = null
    router.push({ name: 'practice', params: { sessionUuid } })
  } catch {
    // toast shown by interceptor
  } finally {
    startingUuid.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>开始练习</h1>
        <p>{{ auth.user?.nickname }}，选择一个题库并勾选要练习的列，开始今天的录入训练；也可以参加一场比赛检验速度与正确率。</p>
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
        <span v-if="!loading" class="muted small">共 {{ banks.length }} 个</span>
      </div>
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="banks.length === 0" class="empty">
        暂无可用的公开题库。<br />
        你可以在「我的题库」中创建并练习自己的题库；设为公开并提交审核通过后，全体用户可用。
      </div>
      <div v-else class="bank-grid">
        <div v-for="bank in banks" :key="bank.uuid" class="bank-card">
          <h3>{{ bank.name }}</h3>
          <div class="desc">{{ bank.description || '暂无描述' }}</div>
          <div class="bank-columns">
            <span class="muted small">列：{{ columnsText(bank.columns) }}</span>
          </div>
          <div class="meta">
            <span class="tag tag-approved">{{ bank.question_count }} 题</span>
            <span v-if="bank.owner">{{ bank.owner.nickname }} · {{ bank.owner.branch }}</span>
            <span v-if="bank.visibility === 'private'" class="tag tag-private">私有</span>
          </div>
          <div class="footer">
            <button
              class="btn btn-primary"
              type="button"
              :disabled="!!startingUuid"
              @click="openPicker(bank)"
            >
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
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="!stats || stats.recent.length === 0" class="empty">还没有练习记录，选择一个题库开始吧。</div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>开始时间</th>
              <th>题库</th>
              <th>状态</th>
              <th class="text-right">得分</th>
              <th class="text-right">正确率</th>
              <th class="text-right">用时</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in stats.recent" :key="s.uuid">
              <td class="num small">{{ formatDateTime(s.started_at) }}</td>
              <td>
                {{ s.bank_name }}
                <div v-if="s.competition" class="muted small">比赛：{{ s.competition.title }}</div>
              </td>
              <td>
                <span class="tag" :class="`tag-${s.status}`">{{ statusLabel(s.status) }}</span>
              </td>
              <td class="num text-right">{{ s.status === 'finished' ? formatScore(s.score) : '—' }}</td>
              <td class="num text-right">
                {{ s.status === 'finished' ? formatAccuracy(s.accuracy) : '—' }}
              </td>
              <td class="num text-right">
                {{ s.status === 'finished' ? formatDuration(s.duration_ms) : '—' }}
              </td>
              <td class="text-right">
                <RouterLink
                  v-if="s.status === 'in_progress'"
                  :to="{ name: 'practice', params: { sessionUuid: s.uuid } }"
                  class="btn btn-sm btn-primary"
                >
                  {{ s.competition ? '继续答题' : '继续练习' }}
                </RouterLink>
                <RouterLink
                  v-else
                  :to="{ name: 'history', query: { open: s.uuid } }"
                  class="small"
                >
                  详情
                </RouterLink>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="pickerBank" class="modal-backdrop" @click.self="closePicker">
      <div class="modal" style="max-width: 620px" role="dialog" aria-modal="true" aria-labelledby="practice-column-title">
        <div class="modal-header">
          <div>
            <h2 id="practice-column-title">选择练习列</h2>
            <p class="muted small">{{ pickerBank.name }} · 默认全选，可取消不需要的列</p>
          </div>
          <button class="modal-close" type="button" aria-label="关闭" :disabled="!!startingUuid" @click="closePicker">×</button>
        </div>
        <ColumnPicker :columns="pickerBank.columns" v-model="selectedKeys" />
        <p class="muted small">本次练习只显示并判定勾选的列；完成后的记录会保留本次使用的列快照。</p>
        <div class="row-actions" style="margin-top: 14px">
          <button
            class="btn btn-primary"
            type="button"
            :disabled="!selectedKeys.length || !!startingUuid"
            @click="confirmPractice"
          >
            <span v-if="startingUuid === pickerBank.uuid" class="spinner"></span>开始练习
          </button>
          <button class="btn btn-ghost" type="button" :disabled="!!startingUuid" @click="closePicker">取消</button>
        </div>
      </div>
    </div>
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
