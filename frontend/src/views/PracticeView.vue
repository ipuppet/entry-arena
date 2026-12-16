<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { usePracticeStore } from '../stores/practice'
import { useAuthStore } from '../stores/auth'
import { notify } from '../notify'
import {
  countCharacters,
  formatAccuracy,
  formatDuration,
  formatFactor,
  formatScore,
} from '../utils/format'

const route = useRoute()
const router = useRouter()
const practice = usePracticeStore()
const auth = useAuthStore()
const { session, columns, questions, entries, result, loading } = storeToRefs(practice)

// Typed inputs for the current row, ordered like the session's selected columns.
const currentValues = ref([])
const activeField = ref(0)
const submitting = ref(false)
const now = ref(Date.now())
const startingAgain = ref(false)
const cancelling = ref(false)
const fieldEls = {}
let timerId = null
let questionStart = Date.now()
// The partially typed next row, kept aside while an earlier row is edited.
let draftBeforeEdit = null

const elapsedMs = computed(() => {
  if (result.value) return result.value.duration_ms
  if (!session.value?.started_at) return 0
  return Math.max(0, now.value - new Date(session.value.started_at).getTime())
})

const elapsedText = computed(() => formatDuration(elapsedMs.value))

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
  currentValues.value = Array.from({ length: columns.value.length }, () => '')
  activeField.value = 0
}

async function loadSession(uuid) {
  draftBeforeEdit = null
  resetCurrent()
  questionStart = Date.now()
  try {
    await practice.load(uuid)
    if (practice.session && practice.session.status === 'in_progress') {
      resetCurrent()
      questionStart = Date.now()
      focusField(activeField.value)
    } else {
      resetCurrent()
    }
  } catch {
    // 404 / network error already toasted by the interceptor
  }
}

function onFieldInput(index, event) {
  currentValues.value[index] = event.target.value
}

function commitCurrent() {
  const seq = practice.currentSeq
  if (seq === null) return
  const elapsed = Math.max(0, Date.now() - questionStart)
  practice.record(seq, [...currentValues.value], elapsed)
  questionStart = Date.now()
}

function onEnter(index) {
  if (submitting.value || !session.value || result.value) return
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
      resetCurrent()
      focusField(0)
    }
    return
  }
  if (practice.currentSeq === null) {
    resetCurrent()
    finish(false)
  } else {
    resetCurrent()
    focusField(0)
  }
}

function beginEditRow(seq) {
  if (!allowRevision.value || submitting.value || result.value) return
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
  practice.beginEdit(seq)
}

function cancelEditRow() {
  if (practice.editingSeq === null) return
  practice.cancelEdit()
  if (practice.currentSeq === null) {
    resetCurrent()
    focusField(0)
  }
}

async function finish(manual = true) {
  if (submitting.value || !session.value || result.value) return
  if (
    manual &&
    practice.currentSeq !== null &&
    (hasCurrentInput.value || practice.editingSeq !== null)
  ) {
    // Ending early: keep the partially typed row as an answered (likely wrong) row.
    commitCurrent()
  }
  if (manual && practice.answeredCount < practice.total) {
    const left = practice.total - practice.answeredCount
    if (
      !window.confirm(
        `还有 ${left} 题未作答。计分项到最后一个非空输入所在的输入项为止，其后的未完成项不计入正确率；此前已填错的项和留空项会记为错误项。确定结束并提交吗？`
      )
    )
      return
  }
  submitting.value = true
  try {
    // 用时由服务端按 started_at 计算，前端仅提交逐题输入。
    await practice.finish()
    resetCurrent()
  } catch {
    // toast shown by interceptor; session stays in progress locally
  } finally {
    submitting.value = false
  }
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
  if (
    !window.confirm(
      '取消本次练习后不会保存任何记录，已输入内容也会丢弃。确定取消练习吗？'
    )
  )
    return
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
    await router.replace({ name: 'practice', params: { sessionUuid: newUuid } })
  } catch {
    // toast shown by interceptor
  } finally {
    startingAgain.value = false
  }
}

function fieldScored(a, index) {
  return !!a.fields_scored?.[index]
}

function isBlankValue(value) {
  return String(value ?? '').trim() === ''
}

function cellResultClass(a, index) {
  if (!fieldScored(a, index)) return ''
  return a.fields_correct?.[index] ? 'cell-ok' : 'cell-bad'
}

function cellResultText(a, index) {
  if (!fieldScored(a, index)) return '未完成'
  if (a.fields_correct?.[index]) return '正确'
  const reason = isBlankValue(a.input_values?.[index]) ? '留空' : '错误'
  return reason
}

let stopRouteWatch = null
onMounted(async () => {
  timerId = window.setInterval(() => {
    now.value = Date.now()
  }, 250)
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
})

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
        const saved = practice.entries[seq].input_values || []
        currentValues.value = Array.from(
          { length: columns.value.length },
          (_, index) => saved[index] ?? ''
        )
        activeField.value = 0
      } else if (draftBeforeEdit && draftBeforeEdit.seq === seq) {
        const draft = draftBeforeEdit
        draftBeforeEdit = null
        currentValues.value = Array.from(
          { length: columns.value.length },
          (_, index) => draft.values[index] ?? ''
        )
        activeField.value = Math.min(
          Math.max(0, draft.activeField ?? 0),
          Math.max(0, columns.value.length - 1)
        )
      } else {
        resetCurrent()
      }
      questionStart = Date.now()
      focusField(practice.editingSeq === seq ? 0 : activeField.value)
    }
  }
)
</script>

<template>
  <div class="practice-page">
    <div v-if="loading && !session" class="loading-block"><span class="spinner"></span>加载练习…</div>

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

        <div v-if="result.competition && !result.threshold_met" class="threshold-banner threshold-fail">
          <strong>未达到比赛阈值，本次得分记为 0 分。</strong>
          最低录入速度 {{ result.min_speed_cpm }} 字符/分钟（本次 {{ result.speed_cpm }}），
          最低正确率 {{ formatAccuracy(result.min_accuracy) }}（本次 {{ formatAccuracy(result.accuracy) }}）；
          原始得分 {{ formatScore(result.raw_score) }} 分。
        </div>
        <div v-else-if="result.competition" class="threshold-banner threshold-pass">
          <strong>已达到比赛阈值。</strong>
          最低录入速度 {{ result.min_speed_cpm }} 字符/分钟，最低正确率 {{ formatAccuracy(result.min_accuracy) }}。
        </div>

        <div class="stat-grid">
          <div class="stat-card">
            <div class="label">正确率</div>
            <div class="value">
              {{ formatAccuracy(result.accuracy) }}
              <small>准确系数 {{ formatFactor(result.accuracy_factor) }}</small>
            </div>
          </div>
          <div class="stat-card">
            <div class="label">速度系数</div>
            <div class="value">{{ formatFactor(result.speed_factor) }}</div>
          </div>
          <div class="stat-card">
            <div class="label">加权录入速度</div>
            <div class="value">{{ formatScore(result.weighted_speed_cpm) }} <small>加权单位/分</small></div>
          </div>
          <div class="stat-card">
            <div class="label">录入速度</div>
            <div class="value">{{ result.speed_cpm }} <small>字符/分</small></div>
          </div>
          <div class="stat-card">
            <div class="label">用时</div>
            <div class="value">{{ formatDuration(result.duration_ms) }}</div>
          </div>
          <div class="stat-card">
            <div class="label">计分项 / 总项数</div>
            <div class="value">{{ result.answered_count }} / {{ result.total_count }}</div>
          </div>
          <div class="stat-card">
            <div class="label">正确 / 错误或留空（项）</div>
            <div class="value">{{ result.correct_count }} / {{ result.wrong_count }}</div>
          </div>
        </div>

        <div class="score-formula">
          <span class="muted">综合得分 = 100 × 速度系数 × 准确系数</span>
          <strong>
            100 × {{ formatFactor(result.speed_factor) }} × {{ formatFactor(result.accuracy_factor) }}
            ≈ {{ formatScore(result.raw_score) }}
          </strong>
          <span v-if="result.competition && !result.threshold_met" class="muted">
            （未达比赛阈值，最终得分记为 0）
          </span>
        </div>

        <div class="answer-section">
          <h2>作答明细（按输入项判定）</h2>
          <div v-if="!result.answers?.length" class="empty">本次没有作答项。</div>
          <div v-else class="table-wrap">
            <table class="table answer-table">
              <thead>
                <tr>
                  <th>题号</th>
                  <th v-for="col in columns" :key="`wt-${col.key}`">目标{{ col.header }}</th>
                  <th v-for="col in columns" :key="`wi-${col.key}`">输入{{ col.header }}</th>
                  <th class="text-right">用时</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="a in result.answers" :key="a.seq">
                  <td class="num">{{ a.seq }}</td>
                  <td
                    v-for="(col, index) in columns"
                    :key="`wt-${a.seq}-${col.key}`"
                    class="num"
                  >
                    {{ a.target_values?.[index] }}
                  </td>
                  <td
                    v-for="(col, index) in columns"
                    :key="`wi-${a.seq}-${col.key}`"
                    class="num result-input"
                    :class="cellResultClass(a, index)"
                  >
                    <template v-if="!a.answered && !fieldScored(a, index)">
                      <span class="muted">—</span>
                    </template>
                    <template v-else>
                      <span class="done-input">
                        {{ !isBlankValue(a.input_values?.[index]) ? a.input_values[index] : '（空）' }}
                      </span>
                      <small class="cell-points">{{ cellResultText(a, index) }}</small>
                    </template>
                  </td>
                  <td class="num text-right">
                    {{ a.elapsed_ms != null ? formatDuration(a.elapsed_ms) : '—' }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="answer-rule muted">
            综合评分（满分 100 分）：<strong>得分 = 100 × 速度系数 × 准确系数</strong>。
            速度系数由加权录入速度决定：数字/标点 6、小写字母 7、大写字母/符号 9、汉字等其他文字 14、其余字符 7，空白不计；
            加权录入速度 = 加权单位数 ÷ 用时（分钟），速度系数 = 1 − e<sup>−加权速度/800</sup>，超出目标字符数的部分不计入。
            准确系数由正确率分档折算：正确率 ≤50% 为 0，60% → 0.06，70% → 0.22，80% → 0.45，90% → 0.70，95% → 0.85，98% → 0.95，100% → 1.00，中间线性插值。
            每个输入项独立判定对错，不再逐项加减分；计分项算到最后一个非空输入所在的输入项，其后的未完成项不计入正确率。
          </p>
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
          <strong class="mono">{{ practice.answeredCount }} / {{ practice.total }}</strong>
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
        <button class="btn btn-danger" type="button" :disabled="submitting || cancelling" @click="finish(true)">
          结束{{ session.competition ? '答题' : '练习' }}
        </button>
      </div>

      <div v-if="session.competition" class="threshold-bar card">
        <span>最低录入速度 <strong>{{ session.min_speed_cpm }}</strong> 字符/分钟</span>
        <span>最低正确率 <strong>{{ formatAccuracy(session.min_accuracy) }}</strong></span>
        <span class="muted small">得分按速度与正确率综合评定（满分 100 分）；低于任一阈值，本次比赛得分记为 0 分</span>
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
                    v-if="allowRevision && q.seq in entries && practice.currentSeq !== q.seq"
                    class="seq-action"
                    type="button"
                    :title="`点击修改第 ${q.seq} 题`"
                    :aria-label="`修改第 ${q.seq} 题`"
                    @click="beginEditRow(q.seq)"
                  >
                    {{ q.seq }}
                  </button>
                  <button
                    v-else-if="practice.editingSeq === q.seq"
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
                      entries[q.seq].input_values[index] === q.values[index],
                    'field-bad':
                      showErrorHints &&
                      practice.currentSeq !== q.seq &&
                      q.seq in entries &&
                      entries[q.seq].input_values[index] !== q.values[index],
                  }"
                >
                  <template v-if="q.seq in entries && practice.currentSeq !== q.seq">
                    <span class="done-input">{{ entries[q.seq].input_values[index] || '（空）' }}</span>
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
                    @input="onFieldInput(index, $event)"
                    @keydown.enter.prevent="onEnter(index)"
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
        得分由速度与正确率综合评定（满分 100 分）：得分 = 100 × 速度系数 × 准确系数。加权录入速度按字符难度统计（数字/标点 6、小写字母 7、大写字母/符号 9、汉字等其他文字 14、其余字符 7，空白不计），速度系数 = 1 − e<sup>−加权速度/800</sup>；准确系数按正确率分档折算，正确率 50% 及以下不得分。每个输入项只判定对错，不再逐项加减分；计分项到最后一个非空输入所在的输入项为止，其后的未完成项不计入正确率。开启错误提示时错误项标红并保留输入值。中途刷新或退出后可从首页继续，已完成的题目会自动恢复。
        <template v-if="allowRevision">
          当前允许退回修改：点击已完成题目的题号即可重新编辑该行，编辑中点击题号可取消；按 <kbd>Enter</kbd> 保存后按新输入重新计分。
        </template>
        <template v-else>
          当前不允许退回修改：每行提交后不能再编辑。
        </template>
        <template v-if="!showErrorHints">
          当前已关闭错误项提示：完成的行不显示对错颜色，提交后仍会正常判定对错并可在结果页查看明细。
        </template>
        输入超过目标长度也可以提交，但该项按错误处理，超出目标字符数的部分不计入速度。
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
  background: #fff8ec;
  border-color: #f3d7a8;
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

.bad {
  color: var(--danger);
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
  font-family: var(--mono);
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
  font-family: var(--mono);
  font-size: 3rem;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  line-height: 1;
}

.score-label {
  font-size: 1rem;
}

.stat-card .value small {
  font-size: 0.72rem;
  font-weight: 400;
  color: var(--text-muted);
}

.answer-section {
  margin-top: 18px;
}

.answer-table {
  min-width: 1040px;
  font-size: 0.86rem;
}

.answer-table td {
  vertical-align: top;
}

.cell-points {
  display: block;
  margin-top: 2px;
  font-size: 0.72rem;
  font-weight: 500;
  color: var(--text-muted);
}

.result-input.cell-ok {
  background: #f4fbf7;
}

.result-input.cell-bad {
  background: #ffe4e4;
}

.result-input.cell-ok .done-input,
.result-input.cell-ok .cell-points {
  color: var(--success);
}

.result-input.cell-bad .done-input,
.result-input.cell-bad .cell-points {
  color: var(--danger);
}

.result-input.cell-bad .done-input {
  font-weight: 700;
}

.result-input.cell-ok .cell-points {
  font-weight: 700;
}

.answer-rule {
  margin: 10px 0 0;
  font-size: 0.84rem;
}

.score-formula {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  margin-top: 14px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: #f7f9fc;
  font-size: 0.9rem;
}

.score-formula strong {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
}

.result-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 22px;
}
</style>
