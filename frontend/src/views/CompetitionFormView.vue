<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api from '../api/client'
import { notify } from '../notify'
import {
  ANSWER_REVISION_OPTIONS,
  ERROR_HINT_OPTIONS,
  columnsLabel,
  competitionStatusLabel,
  formatAccuracy,
} from '../utils/format'
import ColumnPicker from '../components/ColumnPicker.vue'

const route = useRoute()
const router = useRouter()

const uuid = computed(() => route.params.uuid || '')
const isEdit = computed(() => !!uuid.value)

const isLoading = ref(true)
const submitting = ref(false)
const lockedMessage = ref('')
const competitionSets = ref([])

const title = ref('')
const description = ref('')
const bankUuid = ref('')
const minSpeedCpm = ref(0)
const minAccuracyPercent = ref(0)
const minCompletionPercent = ref(80)
const selectedColumnKeys = ref([])
const hintMode = ref('inherit')
const revisionMode = ref('inherit')
const visibility = ref('public')
const countdownMinutes = ref(0)

const selectedSetBank = computed(() => competitionSets.value.find((s) => s.uuid === bankUuid.value) || null)

function accuracyPercentToRatio() {
  const pct = Number(minAccuracyPercent.value)
  if (!Number.isFinite(pct)) return 0
  return Math.round(pct * 100) / 10000
}

function completionPercentToRatio() {
  const pct = Number(minCompletionPercent.value)
  if (!Number.isFinite(pct)) return 0.8
  return Math.round(pct * 100) / 10000
}

const validationMessage = computed(() => {
  if (!title.value.trim()) return '请填写比赛标题'
  if (title.value.trim().length > 80) return '比赛标题不能超过 80 个字符'
  if (description.value.length > 500) return '比赛说明不能超过 500 个字符'
  if (!bankUuid.value) return '请选择一个比赛套题'
  const speed = Number(minSpeedCpm.value)
  if (!Number.isInteger(speed) || speed < 0 || speed > 30000)
    return '最低录入速度必须是 0–30000 之间的整数（字符/分钟）'
  const pct = Number(minAccuracyPercent.value)
  if (!Number.isFinite(pct) || pct < 0 || pct > 100) return '最低正确率必须在 0–100 之间'
  if (accuracyPercentToRatio() > 1) return '最低正确率不能超过 100%'
  const completion = Number(minCompletionPercent.value)
  if (!Number.isFinite(completion) || completion < 0 || completion > 100)
    return '最低完成度必须在 0–100 之间'
  const minutes = Number(countdownMinutes.value)
  if (!Number.isFinite(minutes) || minutes < 0 || minutes > 1440)
    return '倒计时必须在 0–1440 分钟之间（0 表示不限时）'
  const availableKeys = new Set((selectedSetBank.value?.columns || []).map((col) => col.key))
  if (selectedColumnKeys.value.length === 0) return '请至少选择 1 个比赛使用列'
  if (selectedColumnKeys.value.some((key) => !availableKeys.has(key))) {
    return '所选的比赛列已不在当前套题中，请重新勾选'
  }
  return ''
})

const canSave = computed(() => !validationMessage.value && !submitting.value && !lockedMessage.value)

async function load() {
  isLoading.value = true
  try {
    const { data: setsData } = await api.get('/competitions/sets')
    competitionSets.value = setsData.items
    if (isEdit.value) {
      const { data } = await api.get(`/competitions/${uuid.value}`)
      const c = data.competition
      if (!c.is_creator) {
        lockedMessage.value = '只有比赛创建者可以编辑该比赛。'
      } else if (c.status !== 'draft' && c.status !== 'open') {
        lockedMessage.value = `比赛当前状态为「${competitionStatusLabel(c.status)}」，不能再修改设置。`
      }
      title.value = c.title
      description.value = c.description || ''
      bankUuid.value = c.bank_uuid || ''
      minSpeedCpm.value = c.min_speed_cpm
      minAccuracyPercent.value = Math.round(Number(c.min_accuracy || 0) * 10000) / 100
      minCompletionPercent.value =
        Math.round(Number(c.min_completion_rate ?? 0.8) * 10000) / 100
      hintMode.value =
        c.show_error_hints === null || c.show_error_hints === undefined
          ? 'inherit'
          : c.show_error_hints
            ? 'true'
            : 'false'
      revisionMode.value =
        c.allow_answer_revision === null || c.allow_answer_revision === undefined
          ? 'inherit'
          : c.allow_answer_revision
            ? 'true'
            : 'false'
      visibility.value = c.visibility === 'private' ? 'private' : 'public'
      countdownMinutes.value = Math.round(Number(c.countdown_seconds || 0) / 60 * 100) / 100
      const available = (competitionSets.value.find((s) => s.uuid === bankUuid.value)?.columns || []).map(
        (col) => col.key
      )
      const wanted = new Set((c.columns || []).map((col) => col.key))
      const kept = available.filter((key) => wanted.has(key))
      selectedColumnKeys.value = kept.length ? kept : available
    }
  } catch {
    // toast shown by interceptor
  } finally {
    isLoading.value = false
  }
}

function payload() {
  return {
    title: title.value.trim(),
    description: description.value.trim(),
    bank_uuid: bankUuid.value,
    min_speed_cpm: Number(minSpeedCpm.value),
    min_accuracy: accuracyPercentToRatio(),
    min_completion_rate: completionPercentToRatio(),
    column_keys: selectedColumnKeys.value,
    show_error_hints: hintMode.value === 'inherit' ? null : hintMode.value === 'true',
    allow_answer_revision:
      revisionMode.value === 'inherit' ? null : revisionMode.value === 'true',
    visibility: visibility.value,
    countdown_seconds: Math.round(Number(countdownMinutes.value || 0) * 60),
  }
}

function handleBankChange(event) {
  const nextUuid = event?.target?.value ?? bankUuid.value
  const nextSet = competitionSets.value.find((s) => s.uuid === nextUuid)
  selectedColumnKeys.value = (nextSet?.columns || []).map((col) => col.key)
}

async function submitCompetition({ publish }) {
  if (!canSave.value) {
    if (validationMessage.value) notify(validationMessage.value, 'error')
    return
  }
  submitting.value = true
  try {
    let data
    if (isEdit.value) {
      ;({ data } = await api.put(`/competitions/${uuid.value}`, payload()))
    } else {
      ;({ data } = await api.post('/competitions', payload()))
    }
    const comp = data.competition
    if (publish && comp.status === 'draft') {
      await api.post(`/competitions/${comp.uuid}/publish`)
      notify('比赛已发布，可以邀请其他用户加入了', 'success')
    } else {
      notify(isEdit.value ? '比赛设置已保存' : '比赛已创建为草稿', 'success')
    }
    router.push({ name: 'competition-detail', params: { uuid: comp.uuid } })
  } catch {
    // toast shown by interceptor; stay on page to keep input
  } finally {
    submitting.value = false
  }
}

async function saveDraft() {
  await submitCompetition({ publish: false })
}

async function saveAndPublish() {
  await submitCompetition({ publish: true })
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>{{ isEdit ? '编辑比赛' : '新建比赛' }}</h1>
        <p>可选择管理员指定的套题，或自己创建的题库（含私有题库）；创建者选择比赛使用的列（默认全选），设置公开或私有、是否提示错误项以及是否允许退回修改已提交的题目（设置后覆盖参赛者个人偏好）。比赛得分满分 100 分，按正确格的难度加权净工作量计算：错误、空白与未完成均不计分；低于最低净正确录入速度、最低正确率或最低完成度时，本次比赛得分记为 0 分。</p>
      </div>
    </div>

    <div v-if="isLoading" class="card loading-block"><span class="spinner"></span>加载中…</div>

    <div v-else-if="lockedMessage" class="card">
      <h2>无法编辑</h2>
      <p>{{ lockedMessage }}</p>
      <RouterLink class="btn btn-primary" :to="{ name: 'competition-detail', params: { uuid } }">返回比赛详情</RouterLink>
    </div>

    <div v-else class="card">
      <div class="form-row">
        <label class="form-label" for="comp-title">比赛标题 *</label>
        <input id="comp-title" v-model="title" class="input" maxlength="80" placeholder="例如：周三柜面录入擂台赛" />
      </div>

      <div class="form-row">
        <label class="form-label" for="comp-desc">比赛说明</label>
        <textarea
          id="comp-desc"
          v-model="description"
          class="textarea"
          style="min-height: 72px; font-family: inherit; font-size: 0.95rem"
          maxlength="500"
          placeholder="可选，最多 500 字"
        ></textarea>
        <div class="form-hint">{{ description.length }} / 500</div>
      </div>

      <div class="form-row">
        <label class="form-label" for="comp-countdown">每人限时（分钟）</label>
        <input
          id="comp-countdown"
          v-model.number="countdownMinutes"
          class="input"
          type="number"
          min="0"
          max="1440"
          step="0.5"
          style="max-width: 240px"
        />
        <div class="form-hint">
          0 表示不限时。每位参赛者从本人看到题目时开始计时，并拥有完整的限时时长；到点后只自动强制提交该参赛者的答题。未提交的答题按服务器已确认的最新进度计分。比赛开始后限时锁定。
        </div>
      </div>

      <div class="form-row">
        <label class="form-label" for="comp-set">比赛套题 *</label>
        <select
          v-if="competitionSets.length"
          id="comp-set"
          v-model="bankUuid"
          class="select"
          style="max-width: 520px"
          @change="handleBankChange"
        >
          <option value="" disabled>请选择套题</option>
          <option v-for="s in competitionSets" :key="s.uuid" :value="s.uuid">
            {{ s.name }}（{{ s.question_count }} 题 · {{ s.visibility === 'private' ? '我的私有题库' : (s.owner?.nickname || '—') }}）
          </option>
        </select>
        <div v-else class="empty small">
          暂无可用套题。请先创建带题目的私有题库，或等待管理员在「审核 → 套题管理」中指定公开套题。
        </div>
        <div v-if="selectedSetBank" class="form-hint">
          {{ selectedSetBank.description || '暂无描述' }} · 共 {{ selectedSetBank.question_count }} 题 · 列：{{ columnsLabel(selectedSetBank.columns) }}
        </div>
      </div>

      <div v-if="selectedSetBank" class="form-row">
        <span class="form-label">比赛使用列 *</span>
        <ColumnPicker :columns="selectedSetBank.columns" v-model="selectedColumnKeys" />
        <div class="form-hint">
          默认全选；创建者统一设置比赛使用的列，所有参赛者使用同一套列。未勾选的列不显示、不判定，也不计入速度。
        </div>
      </div>

      <div class="form-row">
        <label class="form-label" for="comp-visibility">公开范围</label>
        <select id="comp-visibility" v-model="visibility" class="select" style="max-width: 520px">
          <option value="public">公开（显示在比赛列表，可直接加入，无需邀请码）</option>
          <option value="private">私有（仅创建者、管理员和已加入者在列表可见，需邀请码加入）</option>
        </select>
        <div class="form-hint">
          私有比赛不会出现在未参加者的比赛列表中，但已加入的参赛者仍能在「全部比赛」和「我参加的」中看到；创建者始终能在「我创建的」中管理。公开比赛仍可使用邀请码加入。比赛开始后该设置锁定。
        </div>
      </div>

      <div class="form-row">
        <label class="form-label" for="comp-hints">错误项提示</label>
        <select id="comp-hints" v-model="hintMode" class="select" style="max-width: 520px">
          <option v-for="opt in ERROR_HINT_OPTIONS" :key="opt.value" :value="opt.value">
            {{ opt.label }}
          </option>
        </select>
        <div class="form-hint">
          选择提示时，参赛者提交每行后会立即看到错误项标红；选择不提示时，答题过程中不显示逐项对错颜色，结束后仍可查看完整结果。
        </div>
      </div>

      <div class="form-row">
        <label class="form-label" for="comp-revision">退回修改</label>
        <select id="comp-revision" v-model="revisionMode" class="select" style="max-width: 520px">
          <option v-for="opt in ANSWER_REVISION_OPTIONS" :key="opt.value" :value="opt.value">
            {{ opt.label }}
          </option>
        </select>
        <div class="form-hint">
          允许时，参赛者可点击已完成题目的任一输入项返回并重新编辑该行，再提交保存；不允许时每行提交后不能再改。比赛开始后该设置锁定。
        </div>
      </div>

      <div class="threshold-grid">
        <div class="form-row">
          <label class="form-label" for="comp-speed">最低录入速度（字符/分钟）</label>
          <input
            id="comp-speed"
            v-model.number="minSpeedCpm"
            class="input"
            type="number"
            min="0"
            max="30000"
            step="1"
            style="max-width: 240px"
          />
          <div class="form-hint">0 表示不限制速度；阈值按正确输入的非空白字符/分钟统计，不计错误、空白与未完成内容。得分则按正确输入字符的难度加权净工作量计算。</div>
        </div>
        <div class="form-row">
          <label class="form-label" for="comp-accuracy">最低正确率（%）</label>
          <div class="accuracy-input">
            <input
              id="comp-accuracy"
              v-model.number="minAccuracyPercent"
              class="input"
              type="number"
              min="0"
              max="100"
              step="0.1"
              style="max-width: 160px"
            />
            <span>%</span>
          </div>
          <div class="form-hint">0 表示不限制正确率；例如填 90 代表 90%。</div>
        </div>
        <div class="form-row">
          <label class="form-label" for="comp-completion">最低完成度（%）</label>
          <div class="accuracy-input">
            <input
              id="comp-completion"
              v-model.number="minCompletionPercent"
              class="input"
              type="number"
              min="0"
              max="100"
              step="0.1"
              style="max-width: 160px"
            />
            <span>%</span>
          </div>
          <div class="form-hint">
            默认 80%；完成度 = 已填写非空白内容的格数 ÷ 比赛总格数（题目行数 × 所选列数）。它是资格阈值；0 表示不限制完成度。
          </div>
        </div>
      </div>

      <div class="threshold-preview notice-warn">
        <strong>每人限时：</strong>
        {{ Number(countdownMinutes) > 0 ? `${Number(countdownMinutes)} 分钟，从本人开始答题时计，到点仅强制提交本人答题` : '不限时' }}；
        <strong>当前阈值：</strong>
        速度 ≥ {{ Number(minSpeedCpm) || 0 }} 字符/分钟，正确率 ≥
        {{ formatAccuracy(accuracyPercentToRatio()) }}，完成度 ≥
        {{ formatAccuracy(completionPercentToRatio()) }}；达到阈值后按原始得分计分，低于任一阈值得分记为 0 分。
        <RouterLink to="/scoring">计分说明</RouterLink>
      </div>

      <p v-if="validationMessage && (title || bankUuid)" class="form-error">{{ validationMessage }}</p>

      <div class="row-actions" style="margin-top: 16px">
        <button class="btn btn-primary" type="button" :disabled="!canSave" @click="saveDraft">
          <span v-if="submitting" class="spinner"></span>{{ isEdit ? '保存修改' : '保存为草稿' }}
        </button>
        <button v-if="!isEdit" class="btn" type="button" :disabled="!canSave" @click="saveAndPublish">
          <span v-if="submitting" class="spinner"></span>保存并发布
        </button>
        <RouterLink class="btn btn-ghost" :to="isEdit ? `/competitions/${uuid}` : '/competitions'">取消</RouterLink>
      </div>
    </div>
  </div>
</template>

<style scoped>
.threshold-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 0 24px;
}

.accuracy-input {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  color: var(--text-muted);
}

.threshold-preview {
  padding: 10px 14px;
  font-size: 0.9rem;
  margin-top: 4px;
}
</style>
