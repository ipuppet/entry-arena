<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import api from '../api/client'
import { notify } from '../notify'
import PaginationBar from '../components/PaginationBar.vue'
import { usePagination } from '../composables/usePagination'
import {
  columnsLabel,
  competitionStatusLabel,
  formatAccuracy,
  formatCountdown,
  formatDateTime,
  formatScore,
  participantStatusLabel,
} from '../utils/format'

const router = useRouter()

function countdownLabel(seconds) {
  const value = Number(seconds || 0)
  if (!value) return '不限时'
  return `每人限时 ${formatCountdown(value)}`
}

const items = ref([])
const scope = ref('all')
const scopes = [
  { value: 'all', label: '全部比赛' },
  { value: 'mine', label: '我创建的' },
  { value: 'joined', label: '我参加的' },
]

const { isLoading, page, pagination, load, goPage, setFirstPage } = usePagination(async (p) => {
  const { data } = await api.get('/competitions', {
    params: { scope: scope.value, page: p, page_size: 10 },
  })
  items.value = data.items
  return data.pagination
})

const joinCode = ref('')
const joining = ref(false)
const joiningUuid = ref('')

function applyFilter() {
  setFirstPage()
  load()
}

async function joinByCode() {
  const value = joinCode.value.trim().toUpperCase()
  if (!value) {
    notify('请输入邀请码', 'error')
    return
  }
  if (joining.value) return
  joining.value = true
  try {
    const { data } = await api.post('/competitions/join', { code: value })
    notify('已加入比赛', 'success')
    joinCode.value = ''
    router.push({ name: 'competition-detail', params: { uuid: data.competition.uuid } })
  } catch {
    // toast shown by interceptor
  } finally {
    joining.value = false
  }
}

async function joinPublic(c) {
  if (joiningUuid.value || !c || c.visibility !== 'public') return
  joiningUuid.value = c.uuid
  try {
    await api.post(`/competitions/${c.uuid}/join`)
    notify('已加入比赛', 'success')
    router.push({ name: 'competition-detail', params: { uuid: c.uuid } })
  } catch {
    // toast shown by interceptor; refresh list in case status changed
    load()
  } finally {
    joiningUuid.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>比赛模式</h1>
        <p>
          每次比赛可选择管理员指定的套题或自己创建的题库（含私有题库），创建者勾选使用的列（默认全选）、设置公开或私有以及最低净正确录入速度（字符/分钟）、最低正确率与最低完成度（默认 80%）；公开比赛可直接加入，私有比赛需邀请码且不会显示在未参加者的列表中。比赛得分满分 100 分，按正确格的难度加权净工作量计算，错误、空白和未完成不计分；低于任一阈值本次得分记为 0 分。
        </p>
      </div>
      <div class="actions">
        <RouterLink class="btn btn-primary" :to="{ name: 'competition-new' }">＋ 新建比赛</RouterLink>
      </div>
    </div>

    <div class="card join-card">
      <div class="join-row">
        <div>
          <strong>通过邀请码加入</strong>
          <div class="muted small">
            这里仅用于加入私有比赛；公开比赛请在列表中直接加入。只有「报名中」的比赛可以加入；创建者默认不参赛，如需参赛也须主动加入。
          </div>
        </div>
        <form class="join-form" @submit.prevent="joinByCode">
          <input
            v-model="joinCode"
            class="input mono-input"
            maxlength="12"
            placeholder="输入 8 位邀请码"
            aria-label="比赛邀请码"
          />
          <button class="btn btn-primary" type="submit" :disabled="joining">
            <span v-if="joining" class="spinner"></span>加入
          </button>
        </form>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <div class="scope-tabs">
          <button
            v-for="s in scopes"
            :key="s.value"
            class="scope-tab"
            :class="{ active: scope === s.value }"
            type="button"
            @click="scope = s.value; applyFilter()"
          >
            {{ s.label }}
          </button>
        </div>
        <span v-if="!isLoading" class="muted small">共 {{ pagination.total }} 场</span>
      </div>

      <div v-if="isLoading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="items.length === 0" class="empty">
        暂无可见比赛。你可以新建一场比赛，或使用私有比赛的邀请码加入。
      </div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>比赛</th>
              <th>状态</th>
              <th>套题</th>
              <th>最低速度（字符/分） / 正确率</th>
              <th class="text-right">参赛人数</th>
              <th>我的状态</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in items" :key="c.uuid">
              <td>
                <strong>{{ c.title }}</strong>
                <span class="tag" style="margin-left: 6px">
                  {{ c.visibility === 'private' ? '私有' : '公开' }}
                </span>
                <div class="muted small">
                  创建者：{{ c.creator?.nickname || '—' }}
                  <template v-if="c.is_creator">（我）</template>
                  · {{ formatDateTime(c.created_at) }} · {{ countdownLabel(c.countdown_seconds) }}
                </div>
              </td>
              <td>
                <span class="tag" :class="`tag-${c.status === 'running' ? 'running' : c.status}`">
                  {{ competitionStatusLabel(c.status) }}
                </span>
              </td>
              <td>
                {{ c.bank_name }}
                <div v-if="c.columns?.length" class="muted small">列：{{ columnsLabel(c.columns) }}</div>
              </td>
              <td class="num small">
                {{ c.min_speed_cpm }} 字符/分 · {{ formatAccuracy(c.min_accuracy) }}
                · 完成度 {{ formatAccuracy(c.min_completion_rate ?? 0.8) }}
              </td>
              <td class="num text-right">{{ c.participant_count }}</td>
              <td>
                <template v-if="c.my_participant">
                  <span class="tag" :class="`tag-${c.my_participant.status}`">
                    {{ participantStatusLabel(c.my_participant.status) }}
                  </span>
                  <div v-if="c.my_participant.status === 'finished'" class="small muted">
                    {{ formatScore(c.my_participant.score) }} 分
                  </div>
                </template>
                <span v-else class="muted small">未加入</span>
              </td>
              <td class="text-right">
                <button
                  v-if="c.visibility === 'public' && c.status === 'open' && !c.my_participant"
                  class="btn btn-sm btn-primary"
                  type="button"
                  :disabled="joiningUuid === c.uuid"
                  @click="joinPublic(c)"
                >
                  <span v-if="joiningUuid === c.uuid" class="spinner"></span>直接加入
                </button>
                <RouterLink
                  class="btn btn-sm"
                  :class="{ 'btn-primary': !(c.visibility === 'public' && c.status === 'open' && !c.my_participant) }"
                  :to="{ name: 'competition-detail', params: { uuid: c.uuid } }"
                >
                  进入
                </RouterLink>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <PaginationBar
        :page="page"
        :pages="pagination.pages"
        :total="pagination.total"
        unit="场"
        @change="goPage"
      />
    </div>
  </div>
</template>

<style scoped>
.join-card {
  padding: 16px 20px;
}

.join-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

.join-form {
  display: flex;
  gap: 8px;
}

.join-form .input {
  width: 200px;
}

.mono-input {
  font-family: var(--mono);
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

.scope-tabs {
  display: flex;
  gap: 4px;
}

.scope-tab {
  border: none;
  background: transparent;
  padding: 5px 12px;
  border-radius: 8px;
  cursor: pointer;
  color: var(--text-muted);
  font-size: 0.9rem;
  font-weight: 500;
}

.scope-tab:hover {
  background: var(--surface-2);
  color: var(--text);
}

.scope-tab.active {
  background: var(--primary-soft);
  color: var(--primary-dark);
  font-weight: 600;
}
</style>
