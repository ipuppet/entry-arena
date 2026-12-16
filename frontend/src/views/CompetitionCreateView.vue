<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api from '../api/client'
import { notify } from '../notify'
import { columnsText, competitionStatusLabel, formatAccuracy } from '../utils/format'
import ColumnPicker from '../components/ColumnPicker.vue'

const route = useRoute()
const router = useRouter()

const uuid = computed(() => route.params.uuid || '')
const isEdit = computed(() => !!uuid.value)

const loading = ref(true)
const saving = ref(false)
const locked = ref('')
const sets = ref([])

const title = ref('')
const description = ref('')
const bankUuid = ref('')
const minSpeed = ref(0)
const minAccuracyPercent = ref(0)
const selectedColumnKeys = ref([])
const hintMode = ref('inherit')
const revisionMode = ref('inherit')
const visibility = ref('public')

const selectedSet = computed(() => sets.value.find((s) => s.uuid === bankUuid.value) || null)

function cleanAccuracy() {
  const pct = Number(minAccuracyPercent.value)
  if (!Number.isFinite(pct)) return 0
  return Math.round(pct * 100) / 10000
}

const validation = computed(() => {
  if (!title.value.trim()) return '请填写比赛标题'
  if (title.value.trim().length > 80) return '比赛标题不能超过 80 个字符'
  if (description.value.length > 500) return '比赛说明不能超过 500 个字符'
  if (!bankUuid.value) return '请选择一个比赛套题'
  const speed = Number(minSpeed.value)
  if (!Number.isInteger(speed) || speed < 0 || speed > 30000)
    return '最低录入速度必须是 0–30000 之间的整数（字符/分钟）'
  const pct = Number(minAccuracyPercent.value)
  if (!Number.isFinite(pct) || pct < 0 || pct > 100) return '最低正确率必须在 0–100 之间'
  if (cleanAccuracy() > 1) return '最低正确率不能超过 100%'
  const availableKeys = new Set((selectedSet.value?.columns || []).map((col) => col.key))
  if (selectedColumnKeys.value.length === 0) return '请至少选择 1 个比赛使用列'
  if (selectedColumnKeys.value.some((key) => !availableKeys.has(key))) {
    return '所选的比赛列已不在当前套题中，请重新勾选'
  }
  return ''
})

const canSave = computed(() => !validation.value && !saving.value && !locked.value)

async function load() {
  loading.value = true
  try {
    const { data: setsData } = await api.get('/competitions/sets')
    sets.value = setsData.items
    if (isEdit.value) {
      const { data } = await api.get(`/competitions/${uuid.value}`)
      const c = data.competition
      if (!c.is_creator) {
        locked.value = '只有比赛创建者可以编辑该比赛。'
      } else if (c.status !== 'draft' && c.status !== 'open') {
        locked.value = `比赛当前状态为「${competitionStatusLabel(c.status)}」，不能再修改设置。`
      }
      title.value = c.title
      description.value = c.description || ''
      bankUuid.value = c.bank_uuid || ''
      minSpeed.value = c.min_speed_cpm
      minAccuracyPercent.value = Math.round(Number(c.min_accuracy || 0) * 10000) / 100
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
      const available = (sets.value.find((s) => s.uuid === bankUuid.value)?.columns || []).map(
        (col) => col.key
      )
      const wanted = new Set((c.columns || []).map((col) => col.key))
      const kept = available.filter((key) => wanted.has(key))
      selectedColumnKeys.value = kept.length ? kept : available
    }
  } catch {
    // toast shown by interceptor
  } finally {
    loading.value = false
  }
}

function payload() {
  return {
    title: title.value.trim(),
    description: description.value.trim(),
    bank_uuid: bankUuid.value,
    min_speed_cpm: Number(minSpeed.value),
    min_accuracy: cleanAccuracy(),
    column_keys: selectedColumnKeys.value,
    show_error_hints: hintMode.value === 'inherit' ? null : hintMode.value === 'true',
    allow_answer_revision:
      revisionMode.value === 'inherit' ? null : revisionMode.value === 'true',
    visibility: visibility.value,
  }
}

function onBankChange(event) {
  const nextUuid = event?.target?.value ?? bankUuid.value
  const nextSet = sets.value.find((s) => s.uuid === nextUuid)
  selectedColumnKeys.value = (nextSet?.columns || []).map((col) => col.key)
}

async function save(publish = false) {
  if (!canSave.value) {
    if (validation.value) notify(validation.value, 'error')
    return
  }
  saving.value = true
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
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>{{ isEdit ? '编辑比赛' : '新建比赛' }}</h1>
        <p>只有管理员指定的套题可选；创建者选择比赛使用的列（默认全选），设置公开或私有、是否提示错误项以及是否允许退回修改已提交的题目（设置后覆盖参赛者个人偏好）。比赛得分满分 100 分，由速度和正确率综合评定；低于最低录入速度或最低正确率时，本次比赛得分记为 0 分。</p>
      </div>
    </div>

    <div v-if="loading" class="card loading-block"><span class="spinner"></span>加载中…</div>

    <div v-else-if="locked" class="card">
      <h2>无法编辑</h2>
      <p>{{ locked }}</p>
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
        <label class="form-label" for="comp-set">比赛套题 *</label>
        <select
          v-if="sets.length"
          id="comp-set"
          v-model="bankUuid"
          class="select"
          style="max-width: 520px"
          @change="onBankChange"
        >
          <option value="" disabled>请选择套题</option>
          <option v-for="s in sets" :key="s.uuid" :value="s.uuid">
            {{ s.name }}（{{ s.question_count }} 题 · {{ s.owner?.nickname || '—' }}）
          </option>
        </select>
        <div v-else class="empty small">
          暂无可用套题。需要管理员先在「审核 → 套题管理」中，把已通过且公开的题库指定为比赛套题。
        </div>
        <div v-if="selectedSet" class="form-hint">
          {{ selectedSet.description || '暂无描述' }} · 共 {{ selectedSet.question_count }} 题 · 列：{{ columnsText(selectedSet.columns) }}
        </div>
      </div>

      <div v-if="selectedSet" class="form-row">
        <span class="form-label">比赛使用列 *</span>
        <ColumnPicker :columns="selectedSet.columns" v-model="selectedColumnKeys" />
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
          <option value="inherit">跟随参赛者个人偏好（默认）</option>
          <option value="true">提示错误项（覆盖个人设置）</option>
          <option value="false">不提示错误项（覆盖个人设置）</option>
        </select>
        <div class="form-hint">
          选择提示时，参赛者提交每行后会立即看到错误项标红；选择不提示时，答题过程中不显示逐项对错颜色，结束后仍可查看完整结果。
        </div>
      </div>

      <div class="form-row">
        <label class="form-label" for="comp-revision">退回修改</label>
        <select id="comp-revision" v-model="revisionMode" class="select" style="max-width: 520px">
          <option value="inherit">跟随参赛者个人偏好（默认）</option>
          <option value="true">允许退回修改（覆盖个人设置）</option>
          <option value="false">提交后不可修改（覆盖个人设置）</option>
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
            v-model.number="minSpeed"
            class="input"
            type="number"
            min="0"
            max="30000"
            step="1"
            style="max-width: 240px"
          />
          <div class="form-hint">0 表示不限制速度；阈值按所选列输入的字符数统计，不计空白字符（未加权）。得分中的速度系数另按字符难度加权计算。</div>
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
      </div>

      <div class="threshold-preview">
        <strong>当前阈值：</strong>
        速度 ≥ {{ Number(minSpeed) || 0 }} 字符/分钟，正确率 ≥
        {{ formatAccuracy(cleanAccuracy()) }}；达到阈值后按综合评分计分，低于任一阈值得分记为 0 分。
        <RouterLink to="/scoring">计分说明</RouterLink>
      </div>

      <p v-if="validation && (title || bankUuid)" class="form-error">{{ validation }}</p>

      <div class="row-actions" style="margin-top: 16px">
        <button class="btn btn-primary" type="button" :disabled="!canSave" @click="save(false)">
          <span v-if="saving" class="spinner"></span>{{ isEdit ? '保存修改' : '保存为草稿' }}
        </button>
        <button v-if="!isEdit" class="btn" type="button" :disabled="!canSave" @click="save(true)">
          <span v-if="saving" class="spinner"></span>保存并发布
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
  background: #fff8ec;
  border: 1px solid #f3d7a8;
  border-radius: 10px;
  padding: 10px 14px;
  font-size: 0.9rem;
  margin-top: 4px;
}
</style>
