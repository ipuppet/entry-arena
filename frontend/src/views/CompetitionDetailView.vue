<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api, { websocketUrl } from '../api/client'
import { notify } from '../notify'
import { useAuthStore } from '../stores/auth'
import {
  columnsLabel,
  competitionStatusLabel,
  formatAccuracy,
  formatCountdown,
  formatDateTime,
  formatDuration,
  formatFactor,
  formatScore,
  participantStatusLabel,
  errorHintLabel as formatErrorHintLabel,
  answerRevisionLabel as formatAnswerRevisionLabel,
} from '../utils/format'
import { confirmAction } from '../utils/confirm'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const comp = ref(null)
const isLoading = ref(true)
const busyAction = ref('')
const realtimeState = ref('connecting')
let socket = null
let reconnectTimer = null
let realtimeStopped = true
let reconnectAttempts = 0
let clockTimer = null
let deadlineRefreshTimer = null
const nowMs = ref(Date.now())

const uuid = computed(() => route.params.uuid)
const my = computed(() => comp.value?.my_participant || null)
const isCreator = computed(() => !!comp.value?.is_creator)
const visibilityLabel = computed(() =>
  comp.value?.visibility === 'private' ? '私有' : '公开'
)
const canDelete = computed(
  () => !!comp.value && (comp.value.is_creator || auth.isAdmin) && comp.value.status !== 'running'
)
const canEdit = computed(
  () => isCreator.value && (comp.value.status === 'draft' || comp.value.status === 'open')
)
const countdownConfigured = computed(() => Number(comp.value?.countdown_seconds || 0) > 0)
const countdownSecondsLeft = computed(() => {
  if (!comp.value || !countdownConfigured.value) return null
  if (comp.value.status === 'running' && comp.value.deadline_at) {
    return Math.max(0, Math.ceil((Date.parse(comp.value.deadline_at) - nowMs.value) / 1000))
  }
  if (comp.value.status === 'finished') return 0
  return Number(comp.value.countdown_seconds)
})
const countdownText = computed(() => {
  if (!countdownConfigured.value) return '不限时'
  const total = Number(comp.value?.countdown_seconds || 0)
  const left = countdownSecondsLeft.value
  if (comp.value?.status === 'running' && left !== null) {
    return left > 0 ? `剩余 ${formatDuration(left * 1000)}` : '倒计时结束，正在结算…'
  }
  if (comp.value?.status === 'finished') return `限时 ${formatCountdown(total)}（已结束）`
  if (comp.value?.status === 'open') return `限时 ${formatCountdown(total)}（开始后倒计时）`
  return `限时 ${formatCountdown(total)}`
})
const isCountdownUrgent = computed(
  () => comp.value?.status === 'running' && countdownSecondsLeft.value !== null && countdownSecondsLeft.value <= 30
)

function startClock() {
  if (clockTimer) window.clearInterval(clockTimer)
  nowMs.value = Date.now()
  clockTimer = window.setInterval(() => {
    nowMs.value = Date.now()
  }, 250)
}

const realtimeLabel = computed(
  () =>
    ({
      live: '实时更新已连接',
      connecting: '实时连接中…',
      reconnecting: '实时连接重连中…',
    })[realtimeState.value] || ''
)

const lifecycle = computed(() => {
  if (!comp.value) return []
  const actions = []
  if (isCreator.value) {
    if (comp.value.status === 'draft') actions.push({ type: 'publish', label: '发布比赛', cls: 'btn-primary' })
    if (comp.value.status === 'open') actions.push({ type: 'start', label: '开始比赛', cls: 'btn-primary' })
    if (comp.value.status === 'running') actions.push({ type: 'finish', label: '结束比赛', cls: 'btn-danger' })
  }
  return actions
})

const canStartSession = computed(
  () => !!comp.value && comp.value.status === 'running' && !!my.value && !my.value.session_uuid
)
const hasActiveSession = computed(
  () =>
    !!comp.value &&
    comp.value.status === 'running' &&
    !!my.value &&
    my.value.status === 'in_progress' &&
    !!my.value.session_uuid
)
const hasFinishedSession = computed(
  () => !!my.value && my.value.status === 'finished' && !!my.value.session_uuid
)
const errorHintLabel = computed(() => formatErrorHintLabel(comp.value?.show_error_hints))
const answerRevisionLabel = computed(() =>
  formatAnswerRevisionLabel(comp.value?.allow_answer_revision)
)

function canViewSession(p) {
  if (!p.session_uuid) return false
  return p.user?.uuid === auth.user?.uuid || auth.isAdmin
}

async function load(showSpinner = true) {
  if (showSpinner) isLoading.value = true
  try {
    const { data } = await api.get(`/competitions/${uuid.value}`, { silent: !showSpinner })
    comp.value = data.competition
  } catch (error) {
    // A deleted competition is no longer readable; surface the empty state.
    if (error.response?.status === 404) comp.value = null
  } finally {
    isLoading.value = false
  }
}

function stopRealtime() {
  realtimeStopped = true
  if (reconnectTimer) {
    window.clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
  if (socket) {
    const oldSocket = socket
    socket = null
    oldSocket.onopen = null
    oldSocket.onmessage = null
    oldSocket.onerror = null
    oldSocket.onclose = null
    oldSocket.close()
  }
}

function scheduleReconnect() {
  if (realtimeStopped || reconnectTimer) return
  const delay = Math.min(10000, 1000 * 2 ** Math.min(reconnectAttempts, 3))
  reconnectAttempts += 1
  realtimeState.value = 'reconnecting'
  reconnectTimer = window.setTimeout(async () => {
    reconnectTimer = null
    if (realtimeStopped) return
    // A REST re-sync catches missed changes, session expiry (the interceptor
    // redirects to login) and deletion while the socket was down.
    await load(false)
    if (realtimeStopped) return
    if (comp.value) openRealtime()
    else stopRealtime()
  }, delay)
}

function openRealtime() {
  if (realtimeStopped) return
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
    return
  }
  realtimeState.value = 'connecting'
  let ws
  try {
    ws = new WebSocket(websocketUrl(`/competitions/${uuid.value}/ws`))
  } catch {
    scheduleReconnect()
    return
  }
  socket = ws
  ws.onopen = () => {
    if (socket !== ws) return
    reconnectAttempts = 0
    realtimeState.value = 'live'
  }
  ws.onmessage = (event) => {
    if (socket !== ws) return
    let message
    try {
      message = JSON.parse(event.data)
    } catch {
      return
    }
    if (message.type === 'competition' && message.competition) {
      comp.value = message.competition
      isLoading.value = false
    } else if (message.type === 'competition_removed') {
      comp.value = null
      isLoading.value = false
      stopRealtime()
    }
  }
  ws.onclose = () => {
    if (socket !== ws) return
    socket = null
    scheduleReconnect()
  }
  ws.onerror = () => {
    // Browsers follow an error with close; reconnect is handled there.
  }
}

function startRealtime() {
  stopRealtime()
  realtimeStopped = false
  reconnectAttempts = 0
  openRealtime()
}

async function runLifecycle(action) {
  if (busyAction.value) return
  const messages = {
    publish: {
      message:
        comp.value?.visibility === 'private'
          ? '发布后私有比赛不会出现在未参加者的列表，用户（包括创建者）需凭邀请码主动加入。创建者默认不参赛。确定发布吗？'
          : '发布后公开比赛会显示在列表中，用户（包括创建者）无需邀请码即可直接加入。创建者默认不参赛。确定发布吗？',
      title: '发布比赛',
      confirmText: '发布',
      ok: '比赛已发布',
    },
    start: {
      message: '开始后参赛者即可答题，比赛设置不能再修改，也不能再加入。确定开始吗？',
      title: '开始比赛',
      confirmText: '开始比赛',
      ok: '比赛已开始',
    },
    finish: {
      message: '结束后所有尚未提交的答题将记为未完成。确定结束比赛吗？',
      title: '结束比赛',
      confirmText: '结束比赛',
      ok: '比赛已结束',
    },
  }[action]
  const confirmed = await confirmAction(messages.message, {
    title: messages.title,
    confirmText: messages.confirmText,
  })
  if (!confirmed) return
  busyAction.value = action
  try {
    const { data } = await api.post(`/competitions/${uuid.value}/${action}`)
    comp.value = data.competition
    notify(messages.ok, 'success')
  } catch {
    // toast shown by interceptor; refresh in case state changed elsewhere
    await load(false)
  } finally {
    busyAction.value = ''
  }
}

async function startSession() {
  if (busyAction.value) return
  busyAction.value = 'answer'
  try {
    const { data } = await api.post(`/competitions/${uuid.value}/sessions`)
    router.push({ name: 'practice-session', params: { sessionUuid: data.session.uuid } })
  } catch {
    await load(false)
  } finally {
    busyAction.value = ''
  }
}

async function joinByCode() {
  if (busyAction.value || !comp.value?.join_code) return
  busyAction.value = 'join'
  try {
    const { data } = await api.post('/competitions/join', { code: comp.value.join_code })
    comp.value = data.competition
    notify('已加入比赛', 'success')
  } catch {
    await load(false)
  } finally {
    busyAction.value = ''
  }
}

async function joinPublic() {
  if (busyAction.value || !comp.value) return
  busyAction.value = 'join'
  try {
    const { data } = await api.post(`/competitions/${uuid.value}/join`)
    comp.value = data.competition
    notify('已加入比赛', 'success')
  } catch {
    await load(false)
  } finally {
    busyAction.value = ''
  }
}

function continueSession() {
  if (my.value?.session_uuid) {
    router.push({ name: 'practice-session', params: { sessionUuid: my.value.session_uuid } })
  }
}

async function deleteCompetition() {
  if (busyAction.value) return
  const confirmed = await confirmAction(
    `确定删除比赛「${comp.value.title}」吗？参赛者的练习历史会保留，但排行榜将不再可见。`,
    { title: '删除比赛', confirmText: '删除', danger: true }
  )
  if (!confirmed) return
  busyAction.value = 'delete'
  try {
    await api.delete(`/competitions/${uuid.value}`)
    notify('比赛已删除', 'success')
    router.push('/competitions')
  } catch {
    // toast shown by interceptor
  } finally {
    busyAction.value = ''
  }
}

async function copyJoinCode() {
  try {
    await navigator.clipboard.writeText(comp.value.join_code)
    notify('邀请码已复制', 'success')
  } catch {
    notify('复制失败，请手动选中邀请码复制', 'info')
  }
}

async function reload() {
  stopRealtime()
  comp.value = null
  isLoading.value = true
  await load()
  if (comp.value) startRealtime()
}

onMounted(async () => {
  startClock()
  await load()
  if (comp.value) startRealtime()
})

watch(
  () => route.params.uuid,
  (next, prev) => {
    if (next && next !== prev) reload()
  }
)

watch(countdownSecondsLeft, (left) => {
  if (
    left === 0 &&
    comp.value?.status === 'running' &&
    !deadlineRefreshTimer
  ) {
    // The websocket normally delivers the finished snapshot; this REST
    // refresh is a fallback for a disconnected socket.
    deadlineRefreshTimer = window.setTimeout(async () => {
      deadlineRefreshTimer = null
      if (comp.value?.status === 'running') await load(false)
    }, 3000)
  }
})

onBeforeUnmount(() => {
  stopRealtime()
  if (clockTimer) window.clearInterval(clockTimer)
  if (deadlineRefreshTimer) window.clearTimeout(deadlineRefreshTimer)
})
</script>

<template>
  <div>
    <div v-if="isLoading && !comp" class="card loading-block"><span class="spinner"></span>加载比赛…</div>

    <div v-else-if="!comp" class="card">
      <h2>比赛不存在</h2>
      <p class="muted">该比赛可能已被删除，或你没有权限查看。</p>
      <RouterLink class="btn btn-primary" to="/competitions">返回比赛列表</RouterLink>
    </div>

    <template v-else>
      <div class="page-header">
        <div>
          <h1>{{ comp.title }}</h1>
          <p>
            <span class="tag" :class="`tag-${comp.status === 'running' ? 'running' : comp.status}`">
              {{ competitionStatusLabel(comp.status) }}
            </span>
            · <span class="tag">{{ visibilityLabel }}</span>
            · 创建者 {{ comp.creator?.nickname || '—' }}
            · 套题「{{ comp.bank_name }}」
            · <span class="live-state" :class="`live-${realtimeState}`" role="status">{{ realtimeLabel }}</span>
          </p>
        </div>
        <div class="actions">
          <RouterLink class="btn btn-ghost" to="/competitions">返回列表</RouterLink>
          <RouterLink v-if="canEdit" class="btn" :to="{ name: 'competition-edit', params: { uuid: comp.uuid } }">
            编辑比赛
          </RouterLink>
          <button
            v-for="a in lifecycle"
            :key="a.type"
            class="btn"
            :class="a.cls"
            type="button"
            :disabled="!!busyAction"
            @click="runLifecycle(a.type)"
          >
            <span v-if="busyAction === a.type" class="spinner"></span>{{ a.label }}
          </button>
          <button
            v-if="canDelete"
            class="btn btn-ghost danger-text"
            type="button"
            :disabled="!!busyAction"
            @click="deleteCompetition"
          >
            删除比赛
          </button>
        </div>
      </div>

      <div v-if="comp.description" class="card description-card">{{ comp.description }}</div>

      <div class="card status-card">
        <div class="status-main">
          <template v-if="comp.status === 'draft'">
            <strong>草稿仅创建者可见。</strong>
            <template v-if="comp.visibility === 'private'">
              发布为私有比赛后，不会显示在未参加者的列表中，需凭邀请码加入；已加入的参赛者仍能看见。
            </template>
            <template v-else>
              发布为公开比赛后会显示在比赛列表中，无需邀请码即可直接加入。
            </template>
            创建者默认不参赛，如需参赛须主动加入。
          </template>
          <template v-else-if="comp.status === 'open'">
            <strong>报名中。</strong>
            <template v-if="comp.visibility === 'private'">
              私有比赛不显示在未参加者的列表中，请把邀请码分享给参赛者；已加入的参赛者仍能在列表中看到。
            </template>
            <template v-else>
              公开比赛会显示在比赛列表中，用户可直接加入，无需邀请码。
            </template>
            创建者默认不参赛，如需参赛也须主动加入。人齐后由创建者点击「开始比赛」，开始后不能再加入或修改设置。
          </template>
          <template v-else-if="comp.status === 'running'">
            <strong>比赛进行中。</strong>
            每位参赛者只能开始一次答题；创建者结束后，尚未提交的答题将记为未完成。
            <template v-if="countdownConfigured">
              本场倒计时：<strong class="countdown-inline" :class="{ urgent: isCountdownUrgent }">{{ countdownText }}</strong>，归零时系统会自动强制提交所有进行中的答题并结束比赛。
            </template>
          </template>
          <template v-else>
            <strong>比赛已结束。</strong>
            排行榜仅统计已完成并提交的参赛者；低于阈值的成绩为 0 分。
          </template>
        </div>

        <div class="status-actions">
          <div v-if="isCreator || auth.isAdmin" class="join-code">
            <span class="muted small">
              {{ comp.visibility === 'public' ? '邀请码（可选）' : '邀请码' }}
            </span>
            <strong class="mono code-text">{{ comp.join_code }}</strong>
            <button class="btn btn-sm" type="button" @click="copyJoinCode">复制</button>
          </div>

          <template v-if="comp.status === 'open' && !my">
            <button
              v-if="comp.visibility === 'public'"
              class="btn btn-primary"
              type="button"
              :disabled="!!busyAction"
              @click="joinPublic"
            >
              <span v-if="busyAction === 'join'" class="spinner"></span>直接加入比赛
            </button>
            <button
              v-else-if="comp.join_code"
              class="btn btn-primary"
              type="button"
              :disabled="!!busyAction"
              @click="joinByCode"
            >
              <span v-if="busyAction === 'join'" class="spinner"></span>以参赛者身份加入
            </button>
            <RouterLink v-else class="btn btn-primary" :to="{ name: 'competitions' }">
              使用邀请码加入
            </RouterLink>
          </template>

          <template v-if="comp.status === 'running' && my">
            <span v-if="my.status === 'joined' || my.status === 'abandoned'" class="muted small">
              {{ my.status === 'joined' ? '已加入，等待开始' : '本次答题已放弃' }}
            </span>
          </template>

          <button
            v-if="canStartSession"
            class="btn btn-primary btn-lg"
            type="button"
            :disabled="!!busyAction"
            @click="startSession"
          >
            <span v-if="busyAction === 'answer'" class="spinner"></span>开始答题
          </button>
          <button
            v-if="hasActiveSession"
            class="btn btn-primary btn-lg"
            type="button"
            @click="continueSession"
          >
            继续答题
          </button>
          <RouterLink
            v-if="comp.status !== 'running' && hasFinishedSession"
            class="btn btn-primary btn-lg"
            :to="{ name: 'practice-session', params: { sessionUuid: my.session_uuid } }"
          >
            查看我的答题
          </RouterLink>
        </div>
      </div>

      <div class="info-grid">
        <div class="card info-card">
          <div class="info-label">公开范围</div>
          <div class="info-value small-value">{{ visibilityLabel }}</div>
          <div class="muted small">
            {{ comp.visibility === 'private' ? '不显示在未参加者的列表，需邀请码加入' : '显示在列表中，无需邀请码即可加入' }}
          </div>
        </div>
        <div class="card info-card">
          <div class="info-label">最低录入速度</div>
          <div class="info-value">{{ comp.min_speed_cpm }} <small>字符/分钟</small></div>
        </div>
        <div class="card info-card">
          <div class="info-label">最低正确率</div>
          <div class="info-value">{{ formatAccuracy(comp.min_accuracy) }}</div>
        </div>
        <div class="card info-card">
          <div class="info-label">最低完成度</div>
          <div class="info-value">{{ formatAccuracy(comp.min_completion_rate ?? 0.8) }}</div>
          <div class="muted small">已填写非空白内容的格数 ÷ 比赛总格数</div>
        </div>
        <div class="card info-card">
          <div class="info-label">倒计时</div>
          <div class="info-value small-value" :class="{ 'countdown-urgent': isCountdownUrgent }">{{ countdownText }}</div>
          <div class="muted small">
            {{ countdownConfigured ? '归零后自动强制提交并结束比赛' : '未设置时限，由创建者手动结束' }}
          </div>
        </div>
        <div class="card info-card">
          <div class="info-label">套题</div>
          <div class="info-value small-value">{{ comp.bank_name }}</div>
          <div v-if="comp.bank" class="muted small">共 {{ comp.bank.question_count }} 题</div>
        </div>
        <div class="card info-card">
          <div class="info-label">比赛使用列</div>
          <div class="info-value small-value">{{ columnsLabel(comp.columns) }}</div>
          <div class="muted small">共 {{ comp.columns?.length || 0 }} 列</div>
        </div>
        <div class="card info-card">
          <div class="info-label">错误项提示</div>
          <div class="info-value small-value">{{ errorHintLabel }}</div>
          <div class="muted small">
            {{ comp.show_error_hints == null ? '未覆盖，按个人偏好' : '创建者已设置，覆盖个人偏好' }}
          </div>
        </div>
        <div class="card info-card">
          <div class="info-label">退回修改</div>
          <div class="info-value small-value">{{ answerRevisionLabel }}</div>
          <div class="muted small">
            {{ comp.allow_answer_revision == null ? '未覆盖，按个人偏好' : '创建者已设置，覆盖个人偏好' }}
          </div>
        </div>
        <div class="card info-card">
          <div class="info-label">参赛人数</div>
          <div class="info-value">{{ comp.participant_count }}</div>
        </div>
      </div>

      <div class="threshold-note notice-warn">
        练习与比赛使用同一套净正确工作量评分：只有正确格计入难度加权工作量，错误、空白和未完成的格贡献 0；得分 = 100 × (1 − e<sup>−净加权速度 / 800</sup>)（满分 100 分）。低于最低净正确录入速度（正确输入的非空白字符/分钟）、最低正确率或最低完成度任一阈值，本次比赛最终得分记为 <strong>0 分</strong>，原始分保留供查看。完成度按已填写非空白内容的格数 ÷ 比赛总格数计算，是资格阈值，不再另乘得分。
        <RouterLink to="/scoring">计分说明 →</RouterLink>
      </div>

      <div class="card">
        <div class="card-title">
          <span>时间线</span>
        </div>
        <div class="timeline">
          <span>创建：{{ formatDateTime(comp.created_at) }}</span>
          <span>开始：{{ formatDateTime(comp.started_at) }}</span>
          <span v-if="comp.deadline_at">倒计时截止：{{ formatDateTime(comp.deadline_at) }}</span>
          <span>结束：{{ formatDateTime(comp.finished_at) }}</span>
        </div>
      </div>

      <div class="card">
        <div class="card-title">
          <span>排行榜</span>
          <span class="muted small">{{ comp.participant_count }} 名参赛者</span>
        </div>
        <div v-if="comp.leaderboard.length === 0" class="empty">还没有参赛者。</div>
        <div v-else class="table-wrap">
          <table class="table leaderboard">
            <thead>
              <tr>
                <th>排名</th>
                <th>用户</th>
                <th>状态</th>
                <th class="text-right">得分</th>
                <th class="text-right">原始分</th>
                <th class="text-right">录入速度（字符/分）</th>
                <th class="text-right">正确率</th>
                <th class="text-right">完成度</th>
                <th class="text-right">正确 / 计分项 / 总项数</th>
                <th class="text-right">用时</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(p, index) in comp.leaderboard"
                :key="p.user?.uuid || index"
                :class="{ 'row-me': p.user?.uuid === auth.user?.uuid }"
              >
                <td class="num rank-cell">{{ p.rank ?? '—' }}</td>
                <td>
                  <strong>{{ p.user?.nickname || '—' }}</strong>
                  <span v-if="p.user?.uuid === auth.user?.uuid" class="tag tag-joined me-tag">我</span>
                  <div class="muted small">{{ p.user?.username }} · {{ p.user?.branch }}</div>
                </td>
                <td>
                  <span class="tag" :class="`tag-${p.status}`">{{ participantStatusLabel(p.status) }}</span>
                </td>
                <template v-if="p.status === 'finished'">
                  <td class="num text-right score-cell">
                    {{ formatScore(p.score) }}
                    <div v-if="p.score === 0 && p.raw_score > 0" class="muted small">未达阈值</div>
                  </td>
                  <td
                    class="num text-right"
                    :title="`100 × ${formatFactor(p.speed_factor)}（速度系数）`"
                  >
                    {{ formatScore(p.raw_score) }}
                  </td>
                  <td class="num text-right">
                    {{ p.speed_cpm }}
                    <div class="muted small">
                      净加权速度 {{ formatScore(p.weighted_speed_cpm) }} · 系数 {{ formatFactor(p.speed_factor) }}
                    </div>
                  </td>
                  <td class="num text-right">
                    {{ formatAccuracy(p.accuracy) }}
                    <div class="muted small">全题正确率 {{ formatAccuracy(p.overall_accuracy ?? 0) }}</div>
                  </td>
                  <td class="num text-right">
                    <template v-if="p.completion_rate != null">
                      {{ formatAccuracy(p.completion_rate) }}
                      <div class="muted small">{{ p.completed_cells }} / {{ p.total_cells }} 格</div>
                    </template>
                    <span v-else class="muted">—</span>
                  </td>
                  <td class="num text-right">{{ p.correct_cells }} / {{ p.counted_cells }} / {{ p.total_cells }}</td>
                  <td class="num text-right">{{ formatDuration(p.duration_ms) }}</td>
                </template>
                <template v-else>
                  <td class="text-right muted">—</td>
                  <td class="text-right muted">—</td>
                  <td class="text-right muted">—</td>
                  <td class="text-right muted">—</td>
                  <td class="text-right muted">—</td>
                  <td class="text-right muted">—</td>
                  <td class="text-right muted">—</td>
                </template>
                <td class="text-right">
                  <RouterLink
                    v-if="p.status === 'finished' && canViewSession(p)"
                    class="btn btn-sm"
                    :to="{ name: 'practice-session', params: { sessionUuid: p.session_uuid } }"
                  >
                    查看答题
                  </RouterLink>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.description-card {
  white-space: pre-wrap;
  line-height: 1.7;
}

.status-card {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
}

.status-main {
  flex: 1 1 380px;
  line-height: 1.7;
  font-size: 0.92rem;
}

.status-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.join-code {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--surface-2);
  border-radius: 9px;
  padding: 6px 10px;
}

.code-text {
  font-size: 1.05rem;
  letter-spacing: 0.12em;
}

.danger-text {
  color: var(--danger);
}

.info-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 14px;
  margin-bottom: 14px;
}

.info-card {
  padding: 14px 18px;
}

.info-label {
  font-size: 0.78rem;
  color: var(--text-muted);
  margin-bottom: 4px;
}

.info-value {
  font-family: var(--mono);
  font-size: 1.4rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.info-value small {
  font-family: inherit;
  font-size: 0.72rem;
  font-weight: 400;
  color: var(--text-muted);
}

.small-value {
  font-size: 1rem;
  line-height: 1.5;
  word-break: break-word;
}

.threshold-note {
  padding: 9px 14px;
  font-size: 0.86rem;
  margin-bottom: 14px;
}

.timeline {
  display: flex;
  gap: 26px;
  flex-wrap: wrap;
  color: var(--text-muted);
  font-size: 0.88rem;
}

.leaderboard {
  font-size: 0.86rem;
}

.rank-cell {
  font-weight: 700;
  font-size: 1rem;
}

.score-cell {
  font-weight: 700;
}

.row-me {
  background: #f7f9ff;
}

.me-tag {
  margin-left: 6px;
}

.live-state {
  font-size: 0.8rem;
  color: var(--text-muted);
}

.live-live {
  color: var(--success);
}

.live-reconnecting {
  color: #b7791f;
}

.countdown-inline {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
}

.countdown-urgent,
.countdown-inline.urgent {
  color: var(--danger);
}
</style>
