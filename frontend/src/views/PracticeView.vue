<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { usePracticeStore } from '../stores/practice'
import { useAuthStore } from '../stores/auth'
import { notify } from '../notify'
import ScoreSummary from '../components/ScoreSummary.vue'
import ScoreFormula from '../components/ScoreFormula.vue'
import AnswerDetailTable from '../components/AnswerDetailTable.vue'
import { confirmAction } from '../utils/confirm'
import {
  countCharacters,
  formatAccuracy,
  formatDuration,
  formatScore,
} from '../utils/format'

const route = useRoute()
const router = useRouter()
const practice = usePracticeStore()
const auth = useAuthStore()
const { session, columns, questions, entries, result, isLoading } = storeToRefs(practice)

// Typed inputs for the current row, ordered like the session's selected columns.
const currentValues = ref([])
const activeField = ref(0)
const submitting = ref(false)
const now = ref(performance.now())
const startingAgain = ref(false)
const cancelling = ref(false)
const autoSubmitTriggered = ref(false)
const fieldEls = {}
let timerId = null
let questionStartPerfMs = performance.now()
// The partially typed next row, kept aside while an earlier row is edited.
let draftBeforeEdit = null
// Which input item was clicked when reopening an answered row.
let editStartField = 0

const elapsedMs = computed(() => {
  if (result.value) return result.value.duration_ms
  // Display-only monotonic estimate anchored to the latest server elapsed
  // value. The scored duration is issued by the server on finish.
  return practice.elapsedAt(now.value)
})

// Freeze only the local display when the last cell is committed (or an early
// finish is confirmed). The server receive clock remains authoritative; the
// frozen value is never sent as the official duration.
function stopClock() {
  if (practice.completedElapsedMs !== null || result.value) return
  if (!session.value || !practice.isTimingReady) return
  const elapsed = practice.elapsedAt(performance.now())
  practice.markCompleted(elapsed)
}

const elapsedText = computed(() => formatDuration(elapsedMs.value))

// Each participant's countdown is anchored to their own server deadline,
// which starts at their ``shown`` receipt.  The local clock only drives the
// display and the moment we ask the server to finish; the server remains
// authoritative for the actual force-submit.
const countdownRemainingMs = computed(() => {
  const comp = session.value?.competition
  if (!comp || !Number(comp.countdown_seconds) || !comp.deadline_at) return null
  const deadline = Date.parse(comp.deadline_at)
  if (!Number.isFinite(deadline)) return null
  // Re-evaluate on every 250ms tick.
  void now.value
  return Math.max(0, deadline - Date.now())
})
const hasCountdown = computed(() => countdownRemainingMs.value !== null)
const countdownText = computed(() =>
  countdownRemainingMs.value === null ? '' : formatDuration(countdownRemainingMs.value)
)
const isCountdownUrgent = computed(
  () => countdownRemainingMs.value !== null && countdownRemainingMs.value <= 30000
)

const currentQuestion = computed(
  () => questions.value.find((q) => q.seq === practice.currentSeq) || null
)

const currentChars = computed(() => {
  const targets = currentQuestion.value?.values || []
  return currentValues.value.reduce(
    (sum, value, index) =>
      sum +
      Math.min(countCharacters(value), countCharacters(targets[index] ?? '')),
    0
  )
})

const liveSpeed = computed(() => {
  if (result.value) return result.value.speed_cpm || 0
  const ms = elapsedMs.value
  if (!ms) return 0
  return Math.round(((practice.totalChars + currentChars.value) * 60000) / ms)
})

const hasCurrentInput = computed(() => currentValues.value.some((value) => value !== ''))

// A competition setting (true/false) overrides the participant's personal
// preference.  `null` or a non-competition session falls back to the user pref.
const showErrorHints = computed(() => {
  // The API resolves this for the session (competition override plus the
  // user's personal preference at attempt start), so trust it first.
  if (typeof session.value?.show_error_hints === 'boolean') {
    return session.value.show_error_hints
  }
  const override = session.value?.competition?.show_error_hints
  if (override !== null && override !== undefined) return !!override
  if (auth.user && typeof auth.user.show_error_hints === 'boolean') {
    return auth.user.show_error_hints
  }
  return true
})

// Whether a committed row may be reopened and edited.  The API resolves the
// competition override and the participant's preference into an effective
// boolean on the session; fall back to those sources for older cached data.
const allowRevision = computed(() => {
  if (typeof session.value?.allow_answer_revision === 'boolean') {
    return session.value.allow_answer_revision
  }
  const override = session.value?.competition?.allow_answer_revision
  if (override !== null && override !== undefined) return !!override
  if (auth.user && typeof auth.user.allow_answer_revision === 'boolean') {
    return auth.user.allow_answer_revision
  }
  return true
})

// Once the last cell is committed (or the user confirms ending early) the
// attempt is over: the clock stays frozen, editing is locked, and only
// submitting/retrying the frozen result remains possible.
const isCompletionLocked = computed(
  () =>
    practice.completedElapsedMs !== null ||
    (practice.currentSeq === null && practice.answeredRows > 0)
)

const isInputLocked = computed(
  () =>
    !practice.isTimingReady ||
    isCompletionLocked.value ||
    submitting.value ||
    !!result.value ||
    !!practice.syncError
)

const revisionAvailable = computed(
  () => allowRevision.value && !isInputLocked.value
)

const tableStyle = computed(() => ({
  minWidth: `${58 + columns.value.length * 2 * 190}px`,
}))

function setFieldInput(index, el) {
  fieldEls[index] = el
}

function focusField(index) {
  nextTick(() => {
    const el = fieldEls[index]
    if (el) {
      el.focus()
      const row = el.closest('tr')
      if (row && row.scrollIntoView) row.scrollIntoView({ block: 'nearest' })
    }
  })
}

function resetCurrent() {
  fillValues()
  activeField.value = 0
}

function fillValues(values = []) {
  currentValues.value = Array.from(
    { length: columns.value.length },
    (_, index) => values[index] ?? ''
  )
}

function clampField(index) {
  return Math.min(Math.max(0, index), Math.max(0, columns.value.length - 1))
}

// Keep the local draft in the store for offline recovery and checkpoint
// snapshots. Empty untouched rows are not worth confirming until the user
// types something (or is editing a saved row).
function syncDraft() {
  if (
    !session.value ||
    session.value.status !== 'in_progress' ||
    result.value ||
    practice.completedElapsedMs !== null ||
    !practice.isTimingReady
  ) {
    return
  }
  const seq = practice.currentSeq
  const hasInput = currentValues.value.some((value) => value !== '')
  if (seq === null || (!hasInput && practice.editingSeq === null)) {
    practice.setDraft(null, [])
    return
  }
  practice.setDraft(seq, [...currentValues.value], activeField.value)
}

async function loadSession(uuid) {
  autoSubmitTriggered.value = false
  draftBeforeEdit = null
  resetCurrent()
  try {
    await practice.load(uuid)
    if (practice.session && practice.session.status === 'in_progress') {
      const seq = practice.currentSeq
      const draft = practice.draft
      if (seq !== null && draft && draft.seq === seq) {
        fillValues(draft.inputValues)
        activeField.value = clampField(draft.activeField ?? 0)
      } else {
        resetCurrent()
      }
      questionStartPerfMs = performance.now()
      focusField(activeField.value)
      practice.syncNow(true)
    } else {
      resetCurrent()
    }
  } catch {
    // store.load already surfaced the error message and rethrew
  }
}

function handleFieldInput(index, event) {
  if (isInputLocked.value) return
  currentValues.value[index] = event.target.value
  syncDraft()
}

function commitCurrent() {
  const seq = practice.currentSeq
  if (seq === null) return
  const elapsed = Math.max(
    0,
    Math.round(performance.now() - questionStartPerfMs)
  )
  practice.record(seq, [...currentValues.value], elapsed)
  questionStartPerfMs = performance.now()
}

function handleEnter(index) {
  if (submitting.value || !session.value || result.value) return
  if (isInputLocked.value) return
  if (practice.currentSeq === null) return
  if (index < columns.value.length - 1) {
    activeField.value = index + 1
    focusField(activeField.value)
    return
  }
  activeField.value = 0
  const wasEditing = practice.editingSeq !== null
  commitCurrent()
  if (wasEditing) {
    // Saving an edit returns to normal answering instead of auto-finishing
    // when every row was already answered.  The currentSeq watcher restores
    // the untouched draft for the next row (when there is one).
    if (practice.currentSeq === null) {
      stopClock()
      resetCurrent()
      focusField(0)
    }
    return
  }
  if (practice.currentSeq === null) {
    stopClock()
    resetCurrent()
    syncDraft()
    completeSession()
  } else {
    resetCurrent()
    syncDraft()
    focusField(0)
  }
}

function beginEditRow(seq, fieldIndex = 0) {
  if (!revisionAvailable.value) return
  if (!(seq in practice.entries)) return
  if (practice.editingSeq === null && practice.currentSeq !== null) {
    // Switching to an earlier answered row changes currentSeq.  Remember the
    // next row's in-progress inputs so the watcher does not clear them.
    draftBeforeEdit = {
      seq: practice.currentSeq,
      values: [...currentValues.value],
      activeField: activeField.value,
    }
  }
  editStartField = fieldIndex
  practice.beginEdit(seq)
}

function cancelEditRow() {
  if (practice.editingSeq === null) return
  practice.cancelEdit()
  if (practice.currentSeq === null) {
    stopClock()
    resetCurrent()
    focusField(0)
  }
}

async function completeSession({ confirmEarly = false } = {}) {
  if (submitting.value || !session.value || result.value) return
  // Keep the current partially typed/edited row: it is part of progress.
  const pendingSeq = practice.currentSeq
  const pendingRow =
    pendingSeq !== null && (hasCurrentInput.value || practice.editingSeq !== null)
  const pendingNewRow = pendingRow && !(pendingSeq in practice.entries)
  const left = practice.totalRows - practice.answeredRows - (pendingNewRow ? 1 : 0)
  const alreadyEnded = practice.completedElapsedMs !== null
  if (confirmEarly && !alreadyEnded && left > 0) {
    const confirmed = await confirmAction(
      `还有 ${left} 题未作答。计分项到最后一个非空输入所在的输入项为止，其后的未完成项不计入正确率；最后一个未输完但正确的输入项不计分，已输错或此前留空/填错的项会记为错误项。确定结束并提交吗？`,
      { title: '结束并提交', confirmText: '结束并提交' }
    )
    if (!confirmed) return
  }
  if (pendingRow) {
    // Ending early: keep the partially typed row as an answered row. The
    // server ignores a trailing correct-but-unfinished prefix.
    commitCurrent()
  }
  stopClock()
  submitting.value = true
  try {
    // The server confirms the terminal checkpoint and issues the official
    // duration. If the network is unavailable this remains pending locally
    // and the sync loop retries automatically.
    await practice.requestFinish()
    resetCurrent()
  } finally {
    submitting.value = false
  }
}

function maybeAutoSubmit() {
  if (autoSubmitTriggered.value || !session.value || result.value) return
  if (session.value.status !== 'in_progress') return
  if (countdownRemainingMs.value !== 0) return
  autoSubmitTriggered.value = true
  notify('比赛倒计时结束，正在自动提交当前进度…', 'info')
  // Do not wait for a confirmation dialog or the next user action; a late
  // network is retried by the store, and the server force-submits at deadline.
  completeSession()
}

function leavePractice() {
  if (submitting.value || cancelling.value) return
  // Leaving keeps the in-progress session and locally cached completed rows;
  // it can be reopened from the home page's recent list.
  practice.persist()
  if (session.value?.competition) {
    router.push({ name: 'competition-detail', params: { uuid: session.value.competition.uuid } })
  } else {
    router.push({ name: 'home' })
  }
}

async function cancelPractice() {
  if (cancelling.value || submitting.value) return
  const confirmed = await confirmAction(
    '取消本次练习后不会保存任何记录，已输入内容也会丢弃。确定取消练习吗？',
    { title: '确认取消练习', confirmText: '取消练习', danger: true }
  )
  if (!confirmed) return
  cancelling.value = true
  try {
    await practice.cancel()
    resetCurrent()
    notify('练习已取消，未保存记录', 'info')
    router.replace({ name: 'home' })
  } catch {
    // toast shown by interceptor; keep the session open
  } finally {
    cancelling.value = false
  }
}

async function practiceAgain() {
  const bankUuid = result.value?.bank_uuid
  if (!bankUuid) {
    notify('该题库已被删除，无法再练一次', 'info')
    return
  }
  if (startingAgain.value) return
  startingAgain.value = true
  try {
    const keys = (result.value.columns || []).map((c) => c.key)
    const newUuid = await practice.start(bankUuid, keys.length ? keys : undefined)
    await router.replace({ name: 'practice-session', params: { sessionUuid: newUuid } })
  } catch {
    // toast shown by interceptor
  } finally {
    startingAgain.value = false
  }
}

let stopRouteWatch = null
onMounted(async () => {
  timerId = window.setInterval(() => {
    now.value = performance.now()
    maybeAutoSubmit()
    practice.syncNow()
  }, 250)
  window.addEventListener('online', handleOnline)
  await loadSession(route.params.sessionUuid)
  if (result.value) {
    await nextTick()
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }
  stopRouteWatch = watch(
    () => route.params.sessionUuid,
    (uuid) => {
      if (uuid) loadSession(uuid)
    }
  )
})

onBeforeUnmount(() => {
  if (timerId) window.clearInterval(timerId)
  if (stopRouteWatch) stopRouteWatch()
  window.removeEventListener('online', handleOnline)
  practice.persist()
})

function handleOnline() {
  practice.syncNow(true)
}

watch(
  () => result.value?.uuid,
  async (uuid) => {
    if (!uuid) return
    await nextTick()
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }
)

watch(
  () => practice.currentSeq,
  (seq) => {
    if (
      seq !== null &&
      session.value &&
      session.value.status === 'in_progress' &&
      session.value.uuid === route.params.sessionUuid
    ) {
      if (practice.editingSeq === seq && seq in practice.entries) {
        fillValues(practice.entries[seq].inputValues || [])
        activeField.value = clampField(editStartField)
        editStartField = 0
      } else if (draftBeforeEdit && draftBeforeEdit.seq === seq) {
        const draft = draftBeforeEdit
        draftBeforeEdit = null
        fillValues(draft.values)
        activeField.value = clampField(draft.activeField ?? 0)
      } else {
        resetCurrent()
      }
      syncDraft()
      questionStartPerfMs = performance.now()
      focusField(activeField.value)
    }
  }
)

watch(
  () => practice.isTimingReady,
  (ready) => {
    if (
      ready &&
      session.value &&
      session.value.status === 'in_progress' &&
      !result.value &&
      !isInputLocked.value
    ) {
      focusField(activeField.value)
    }
  }
)
</script>

<template>
  <div class="practice-page">
    <div v-if="isLoading && !session" class="loading-block"><span class="spinner"></span>加载练习…</div>

    <template v-else-if="session && result">
      <div class="result-card card">
        <div class="result-head">
          <div>
            <h1>{{ result.competition ? '比赛答题完成 🎉' : '练习完成 🎉' }}</h1>
            <p class="muted">
              {{ result.bank_name }}
              <template v-if="result.competition"> · {{ result.competition.title }}</template>
            </p>
          </div>
          <div class="result-score">
            <span class="score-num">{{ formatScore(result.score) }}</span>
            <span class="score-label">/ 100 分</span>
          </div>
        </div>

        <div v-if="result.auto_submitted" class="threshold-banner notice-warn auto-submit-banner">
          <strong>倒计时结束，本次答题已由系统自动强制提交。</strong>
          成绩按服务器保存的最新进度计分；未提交的输入项按空白处理。
        </div>
        <div v-if="result.competition && !result.thresholds_met" class="threshold-banner threshold-fail">
          <strong>未达到比赛阈值，本次得分记为 0 分。</strong>
          最低净正确录入速度 {{ result.min_speed_cpm }} 字符/分钟（本次 {{ result.speed_cpm }}），
          最低正确率 {{ formatAccuracy(result.min_accuracy) }}（本次 {{ formatAccuracy(result.accuracy) }}），
          最低完成度 {{ formatAccuracy(result.min_completion_rate) }}（本次 {{ formatAccuracy(result.completion_rate) }}）；
          原始得分 {{ formatScore(result.raw_score) }} 分。
        </div>
        <div v-else-if="result.competition" class="threshold-banner threshold-pass">
          <strong>已达到比赛阈值。</strong>
          最低净正确录入速度 {{ result.min_speed_cpm }} 字符/分钟，最低正确率 {{ formatAccuracy(result.min_accuracy) }}，
          最低完成度 {{ formatAccuracy(result.min_completion_rate) }}。
        </div>

        <ScoreSummary :result="result" />

        <ScoreFormula :result="result" />

        <div class="answer-section">
          <h2>作答明细（按输入项判定）</h2>
          <div v-if="!result.answers?.length" class="empty">本次没有作答项。</div>
          <AnswerDetailTable v-else :columns="columns" :answers="result.answers" />
        </div>

        <div class="result-actions">
          <RouterLink
            v-if="result.competition"
            class="btn btn-primary btn-lg"
            :to="`/competitions/${result.competition.uuid}`"
          >
            返回比赛
          </RouterLink>
          <button
            v-else
            class="btn btn-primary btn-lg"
            type="button"
            :disabled="startingAgain"
            @click="practiceAgain"
          >
            <span v-if="startingAgain" class="spinner"></span>再练一次
          </button>
          <RouterLink v-if="!result.competition" class="btn btn-ghost btn-lg" to="/">返回题库</RouterLink>
          <RouterLink class="btn btn-ghost btn-lg" to="/history">查看历史</RouterLink>
        </div>
      </div>
    </template>

    <template v-else-if="session">
      <div class="practice-header card">
        <div class="ph-bank">
          <span class="muted small">{{ session.competition ? '比赛' : '当前题库' }}</span>
          <strong>{{ session.competition ? session.competition.title : session.bank_name }}</strong>
          <small v-if="session.competition" class="muted">{{ session.bank_name }}</small>
        </div>
        <div class="ph-stat">
          <span class="muted small">进度（题）</span>
          <strong class="mono">{{ practice.answeredRows }} / {{ practice.totalRows }}</strong>
        </div>
        <div class="ph-stat">
          <span class="muted small">正确项</span>
          <strong class="mono ok">{{ practice.correctCount }}</strong>
        </div>
        <div class="ph-stat">
          <span class="muted small">速度（字符/分）</span>
          <strong class="mono">{{ liveSpeed }}</strong>
        </div>
        <div class="ph-stat">
          <span class="muted small">用时</span>
          <strong class="mono">{{ elapsedText }}</strong>
        </div>
        <div v-if="hasCountdown" class="ph-stat">
          <span class="muted small">剩余时间</span>
          <strong class="mono" :class="{ 'countdown-urgent': isCountdownUrgent }">{{ countdownText }}</strong>
        </div>
        <div class="ph-stat">
          <span class="muted small">已确认分段</span>
          <strong class="mono">{{ practice.checkpoint.seq }}</strong>
        </div>
        <button
          class="btn"
          type="button"
          :disabled="submitting || cancelling"
          title="退出但保留本次练习，可在首页最近练习中继续"
          @click="leavePractice"
        >
          退出
        </button>
        <button
          v-if="!session.competition"
          class="btn btn-ghost"
          type="button"
          :disabled="submitting || cancelling"
          @click="cancelPractice"
        >
          <span v-if="cancelling" class="spinner"></span>取消练习
        </button>
        <button
          class="btn btn-danger"
          type="button"
          :disabled="submitting || cancelling || !practice.isTimingReady || !!practice.syncError"
          @click="completeSession({ confirmEarly: true })"
        >
          <template v-if="practice.completedElapsedMs !== null">
            {{ session.competition ? '重试提交答题' : '重试提交练习' }}
          </template>
          <template v-else>结束{{ session.competition ? '答题' : '练习' }}</template>
        </button>
      </div>

      <div
        v-if="!practice.isTimingReady && !practice.syncError"
        class="card notice-warn sync-banner"
      >
        <span v-if="practice.isSyncOffline">
          网络已断开，正在等待与服务器确认题目已显示；确认后开始计时并允许输入。
        </span>
        <span v-else>正在与服务器确认题目已显示，确认后开始计时并允许输入…</span>
      </div>
      <div v-if="practice.syncError" class="card notice-warn sync-banner sync-error">
        {{ practice.syncError }}
      </div>
      <div
        v-else-if="practice.completedElapsedMs !== null && practice.isFinishPending"
        class="card notice-warn sync-banner"
      >
        <span>
          本机已停止显示计时，正在等待服务器确认提交；网络恢复后会自动重试，最终用时以服务器收包为准。
        </span>
      </div>
      <div
        v-else-if="practice.isSyncOffline && practice.isTimingReady && !practice.isFinishPending"
        class="card notice-warn sync-banner"
      >
        <span>
          网络异常，计时不会暂停；输入已保存在本地，恢复网络后会自动同步并分段确认。
        </span>
      </div>

      <div v-if="session.competition" class="threshold-bar card notice-warn">
        <span>最低净正确录入速度 <strong>{{ session.min_speed_cpm }}</strong> 字符/分钟</span>
        <span>最低正确率 <strong>{{ formatAccuracy(session.min_accuracy) }}</strong></span>
        <span>最低完成度 <strong>{{ formatAccuracy(session.min_completion_rate) }}</strong></span>
        <span class="muted small">得分按正确格的难度加权净工作量计算，错误、空白与未完成不计分；完成度按已填写非空白内容的格数 ÷ 比赛总格数计算，低于任一阈值本次比赛得分记为 0 分</span>
      </div>

      <div class="card practice-table-card">
        <div class="table-wrap">
          <table class="practice-table" :style="tableStyle">
            <colgroup>
              <col class="col-seq-col" />
              <col v-for="col in columns" :key="`ct-${col.key}`" />
              <col v-for="col in columns" :key="`ci-${col.key}`" />
            </colgroup>
            <thead>
              <tr>
                <th class="col-seq" rowspan="2">#</th>
                <th class="col-group" :colspan="columns.length">目标</th>
                <th class="col-group" :colspan="columns.length">录入</th>
              </tr>
              <tr>
                <template v-for="col in columns" :key="`target-${col.key}`">
                  <th class="col-field">{{ col.header }}</th>
                </template>
                <template v-for="col in columns" :key="`input-${col.key}`">
                  <th class="col-field">输入{{ col.header }}</th>
                </template>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="q in questions"
                :key="q.seq"
                :class="{ 'row-current': practice.currentSeq === q.seq }"
                :data-seq="q.seq"
              >
                <td class="col-seq seq-no">
                  <button
                    v-if="practice.editingSeq === q.seq"
                    class="seq-action seq-cancel"
                    type="button"
                    title="取消修改，保留原来的答案"
                    :aria-label="`取消修改第 ${q.seq} 题`"
                    @click="cancelEditRow"
                  >
                    取消
                  </button>
                  <span v-else>{{ q.seq }}</span>
                </td>
                <td
                  v-for="(col, index) in columns"
                  :key="`t-${q.seq}-${col.key}`"
                  class="target-cell"
                >
                  <span class="target-num">{{ q.values[index] }}</span>
                </td>
                <td
                  v-for="(col, index) in columns"
                  :key="`i-${q.seq}-${col.key}`"
                  class="input-cell"
                  :class="{
                    'field-ok':
                      showErrorHints &&
                      practice.currentSeq !== q.seq &&
                      q.seq in entries &&
                      entries[q.seq].inputValues[index] === q.values[index],
                    'field-bad':
                      showErrorHints &&
                      practice.currentSeq !== q.seq &&
                      q.seq in entries &&
                      entries[q.seq].inputValues[index] !== q.values[index],
                  }"
                >
                  <template v-if="q.seq in entries && practice.currentSeq !== q.seq">
                    <button
                      v-if="revisionAvailable"
                      class="input-edit-trigger"
                      type="button"
                      :title="`点击修改第 ${q.seq} 题`"
                      :aria-label="`修改第 ${q.seq} 题${col.header}输入`"
                      @click="beginEditRow(q.seq, index)"
                    >
                      <span class="done-input">{{ entries[q.seq].inputValues[index] || '（空）' }}</span>
                    </button>
                    <span v-else class="done-input">{{ entries[q.seq].inputValues[index] || '（空）' }}</span>
                  </template>
                  <input
                    v-else-if="practice.currentSeq === q.seq"
                    :ref="(el) => setFieldInput(index, el)"
                    :value="currentValues[index]"
                    class="practice-input"
                    :class="{ 'is-active': activeField === index }"
                    type="text"
                    autocomplete="off"
                    autocapitalize="off"
                    spellcheck="false"
                    :aria-label="`输入${col.header}`"
                    :placeholder="col.header"
                    :disabled="isInputLocked"
                    @input="handleFieldInput(index, $event)"
                    @keydown.enter.prevent="handleEnter(index)"
                  />
                  <span v-else class="todo-input">—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <p class="practice-tip muted">
        每行依次录入
        <template v-for="(col, index) in columns" :key="`tip-${col.key}`">
          <kbd>{{ col.header }}</kbd><template v-if="index < columns.length - 1"> → </template>
        </template>
         ：按 <kbd>Enter</kbd> 依次跳到下一列，在最后一列按 <kbd>Enter</kbd> 提交本行并进入下一行。
        练习与比赛均按正确格的难度加权净工作量评分（满分 100 分），详见 <RouterLink to="/scoring">计分说明</RouterLink>。错误、空白和未完成的格不计入净工作量；每个输入项只判定对错，开启错误提示时错误项标红并保留输入值。中途刷新或退出后可从首页继续，已完成的题目会自动恢复。
        <template v-if="revisionAvailable">
          当前允许退回修改：点击已完成题目的任一输入项即可重新编辑该行并定位到该项，编辑中点击题号可取消；按 <kbd>Enter</kbd> 保存后按新输入重新计分。
        </template>
        <template v-else-if="isCompletionLocked">
          答题已结束，不能再修改答案；如提交失败，可点击“结束{{ session.competition ? '答题' : '练习' }}”重试提交。
        </template>
        <template v-else>
          当前不允许退回修改：每行提交后不能再编辑。
        </template>
        <template v-if="!showErrorHints">
          当前已关闭错误项提示：完成的行不显示对错颜色，提交后仍会正常判定对错并可在结果页查看明细。
        </template>
        输入超过目标长度也可以提交，但该项按错误处理，超出目标长度的部分不计入速度。
      </p>
    </template>

    <div v-else class="card empty">
      练习不存在或你没有权限访问。<RouterLink to="/">返回首页</RouterLink>
    </div>
  </div>
</template>

<style scoped>
.practice-header {
  display: flex;
  align-items: center;
  gap: 20px;
  flex-wrap: wrap;
  padding: 14px 18px;
  position: sticky;
  top: 64px;
  z-index: 10;
}

.ph-bank {
  display: flex;
  flex-direction: column;
  margin-right: auto;
  min-width: 120px;
}

.ph-stat {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  min-width: 68px;
}

.ph-stat strong {
  font-family: var(--numeric);
  font-size: 1.15rem;
  font-variant-numeric: tabular-nums;
}

.threshold-bar {
  display: flex;
  align-items: center;
  gap: 22px;
  flex-wrap: wrap;
  margin-bottom: 14px;
  padding: 10px 18px;
  font-size: 0.92rem;
}

.threshold-banner {
  padding: 12px 16px;
  border-radius: 10px;
  margin-bottom: 16px;
  line-height: 1.6;
}

.threshold-fail {
  background: var(--danger-soft);
  color: #8a1c1c;
  border: 1px solid #f3b8b8;
}

.threshold-pass {
  background: #eefaf2;
  color: #14653d;
  border: 1px solid #b9e4cb;
}

.ok {
  color: var(--success);
}

.practice-table-card {
  padding: 0;
  overflow: hidden;
}

.practice-table {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}

.practice-table th {
  text-align: left;
  font-size: 0.8rem;
  color: var(--text-muted);
  font-weight: 600;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-2);
  white-space: nowrap;
}

.practice-table thead tr:first-child th.col-group {
  border-bottom: none;
  padding-bottom: 2px;
}

.practice-table td {
  padding: 9px 10px;
  border-bottom: 1px solid #eef1f6;
  vertical-align: middle;
}

.practice-table tr:last-child td {
  border-bottom: none;
}

.col-seq-col {
  width: 58px;
}

.practice-table th.col-seq {
  text-align: center;
}

.seq-no {
  color: var(--text-muted);
  font-family: var(--mono);
  font-size: 0.8rem;
  text-align: center;
}

.seq-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  height: 24px;
  padding: 0 6px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--primary-dark, var(--primary));
  font: inherit;
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
}

.seq-action:hover {
  background: var(--primary-soft);
  border-color: var(--primary-soft);
}

.seq-action:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 2px;
}

.seq-cancel {
  color: var(--text-muted);
  background: var(--surface-2);
}

.seq-cancel:hover {
  color: var(--text);
  background: var(--surface-2);
  border-color: var(--border);
}

.target-num {
  font-family: var(--numeric);
  font-size: 0.88rem;
  font-weight: 600;
  letter-spacing: 0.01em;
  font-variant-numeric: tabular-nums;
  user-select: all;
  word-break: break-all;
}

.practice-input {
  width: 100%;
  font-family: var(--mono);
  font-size: 0.88rem;
  font-weight: 600;
  letter-spacing: 0.01em;
  padding: 5px 5px;
  border: 2px solid #cbd5e6;
  border-radius: 8px;
  outline: none;
  background: #fff;
  color: var(--text);
}

.practice-input.is-active {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(53, 89, 224, 0.14);
}

.practice-input::placeholder {
  color: #b6bfce;
  font-weight: 400;
}

.done-input {
  font-family: var(--mono);
  font-size: 0.86rem;
  letter-spacing: 0.01em;
  word-break: break-all;
}

.input-edit-trigger {
  display: block;
  width: calc(100% + 8px);
  margin: -2px -4px;
  padding: 2px 4px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.input-edit-trigger:hover {
  background: var(--primary-soft);
  border-color: #cbd7ff;
}

.input-edit-trigger:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 2px;
}

.todo-input {
  color: #c3cad6;
}

.row-current {
  background: #f7f9ff;
}

.field-ok .done-input {
  color: var(--success);
}

.field-bad .done-input {
  color: var(--danger);
  font-weight: 700;
}

.field-ok {
  box-shadow: inset 3px 0 0 #69c493;
}

.field-bad {
  box-shadow: inset 3px 0 0 #e26868;
  background: rgba(255, 255, 255, 0.45);
}

.practice-tip {
  font-size: 0.84rem;
  margin-top: -4px;
  line-height: 1.7;
}

kbd {
  font-family: var(--mono);
  background: #fff;
  border: 1px solid var(--border);
  border-bottom-width: 2px;
  border-radius: 4px;
  padding: 0 5px;
  font-size: 0.8rem;
}

.result-card {
  padding: 26px;
}

.result-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 18px;
  flex-wrap: wrap;
}

.result-head h1 {
  margin-bottom: 2px;
}

.result-score {
  display: flex;
  align-items: baseline;
  gap: 4px;
  color: var(--primary-dark);
}

.score-num {
  font-family: var(--numeric);
  font-size: 3rem;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  line-height: 1;
}

.score-label {
  font-size: 1rem;
}

.answer-section {
  margin-top: 18px;
}

.result-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 22px;
}

.countdown-urgent {
  color: var(--danger);
}

.auto-submit-banner {
  margin-top: 14px;
}
</style>
