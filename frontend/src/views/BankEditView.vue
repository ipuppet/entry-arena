<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api from '../api/client'
import { useAuthStore } from '../stores/auth'
import { notify } from '../notify'
import { statusLabel } from '../utils/format'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const MAX_COLUMNS = 12
const MAX_HEADER_LENGTH = 20
const MAX_CELL_LENGTH = 120

const currentUuid = ref(route.params.uuid || '')
const isNew = computed(() => !currentUuid.value)
const loading = ref(false)
const saving = ref(false)
const locked = ref(false)
const lockedMessage = ref('')

const name = ref('')
const description = ref('')
const visibility = ref('public')
const columns = ref([])
const questionsText = ref('')
const headerEls = []

const charLength = (value) => Array.from(String(value ?? '')).length

function setHeaderEl(index, el) {
  headerEls[index] = el
}

const columnsError = computed(() => {
  if (columns.value.length === 0) return '请至少添加 1 列'
  if (columns.value.length > MAX_COLUMNS) return `最多 ${MAX_COLUMNS} 列`
  const seen = new Set()
  for (let index = 0; index < columns.value.length; index += 1) {
    const raw = columns.value[index].header
    const header = String(raw ?? '').trim()
    if (!header) return `请填写第 ${index + 1} 列表头`
    if (header.length > MAX_HEADER_LENGTH || /[\t\r\n]/.test(header)) {
      return `第 ${index + 1} 列表头须为 1–${MAX_HEADER_LENGTH} 个字符，且不能包含 Tab 或换行`
    }
    const folded = header.toLocaleLowerCase()
    if (seen.has(folded)) return `表头「${header}」重复，请使用不同的列名`
    seen.add(folded)
  }
  return ''
})

const parsed = computed(() => {
  const rows = []
  const invalid = []
  const totalLines = questionsText.value
    .split(/\r?\n/)
    .filter((line) => line.trim() !== '').length
  questionsText.value.split(/\r?\n/).forEach((rawLine, lineIndex) => {
    if (rawLine.trim() === '') return
    const cells = rawLine.split('\t').map((cell) => cell.trim())
    const columnCount = columns.value.length
    if (cells.length !== columnCount) {
      invalid.push({
        line: lineIndex + 1,
        text: rawLine,
        reason: `需要 ${columnCount} 列（用 Tab 分隔），当前 ${cells.length} 列`,
      })
      return
    }
    const emptyIndex = cells.findIndex((cell) => cell === '')
    if (emptyIndex !== -1) {
      invalid.push({
        line: lineIndex + 1,
        text: rawLine,
        reason: `第 ${emptyIndex + 1} 列内容为空`,
      })
      return
    }
    const longIndex = cells.findIndex((cell) => charLength(cell) > MAX_CELL_LENGTH)
    if (longIndex !== -1) {
      invalid.push({
        line: lineIndex + 1,
        text: rawLine,
        reason: `第 ${longIndex + 1} 列内容不能超过 ${MAX_CELL_LENGTH} 个字符`,
      })
      return
    }
    rows.push({ values: cells })
  })
  return { rows, invalid, totalLines }
})

const validation = computed(() => {
  if (!name.value.trim()) return '请填写题库名称'
  if (charLength(name.value.trim()) > 64) return '题库名称不能超过 64 个字符'
  if (charLength(description.value) > 500) return '描述不能超过 500 个字符'
  if (columnsError.value) return columnsError.value
  if (parsed.value.totalLines === 0) return '请至少录入 1 道题目'
  if (parsed.value.totalLines > 1000) return '最多 1000 道题目'
  if (parsed.value.invalid.length > 0) {
    const first = parsed.value.invalid[0]
    return `第 ${first.line} 行格式有误：${first.reason}`
  }
  return ''
})

const canSave = computed(() => !validation.value && !saving.value)

const questionLabel = computed(() => {
  if (columns.value.length === 0) return '题目（请先添加列）'
  const labels = columns.value.map((col, index) => col.header.trim() || `第 ${index + 1} 列`)
  return `题目（每行 ${columns.value.length} 列：${labels.join('、')}，用 Tab 分隔）`
})

const questionsPlaceholder = computed(() => {
  if (columns.value.length === 0) return '请先在上方添加列，再录入题目'
  return columns.value.map((_, index) => `第${index + 1}列内容`).join('\t')
})

function syncColumns(bankColumns) {
  if (!Array.isArray(bankColumns) || bankColumns.length === 0) return
  columns.value = bankColumns.map((col) => ({ key: col.key, header: col.header }))
}

function payloadColumns() {
  return columns.value.map((col) =>
    col.key ? { key: col.key, header: col.header.trim() } : { header: col.header.trim() }
  )
}

function addColumn() {
  if (columns.value.length >= MAX_COLUMNS) return
  const hadColumns = columns.value.length > 0
  columns.value.push({ key: null, header: '' })
  if (hadColumns) {
    // Keep each existing row aligned: a new trailing cell needs a trailing tab.
    questionsText.value = questionsText.value
      .split(/\r?\n/)
      .map((line) => (line.trim() === '' ? line : `${line}\t`))
      .join('\n')
  }
  const index = columns.value.length - 1
  nextTick(() => headerEls[index]?.focus())
}

function removeColumn(index) {
  columns.value.splice(index, 1)
  questionsText.value = questionsText.value
    .split(/\r?\n/)
    .map((line) => {
      if (line.trim() === '') return line
      const cells = line.split('\t')
      if (index < cells.length) cells.splice(index, 1)
      return cells.join('\t')
    })
    .join('\n')
}

function onQuestionsKeydown(event) {
  if (event.key !== 'Tab' || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) {
    return
  }
  if (event.isComposing) return
  // 在题目文本框内按 Tab 应插入列分隔符，而不是把焦点移到下一个控件。
  // Shift+Tab 仍保留浏览器原生的焦点回退行为。
  event.preventDefault()
  const el = event.target
  el.setRangeText('\t', el.selectionStart, el.selectionEnd, 'end')
  el.dispatchEvent(new Event('input', { bubbles: true }))
}

async function loadBank() {
  if (!currentUuid.value) return
  loading.value = true
  try {
    const { data } = await api.get(`/banks/${currentUuid.value}`)
    const bank = data.bank
    if (bank.owner?.uuid !== auth.user?.uuid) {
      locked.value = true
      lockedMessage.value = '只有题库创建者可以编辑该题库。'
      return
    }
    if (bank.status !== 'draft' && bank.status !== 'rejected') {
      locked.value = true
      lockedMessage.value = `该题库当前状态为「${statusLabel(bank.status)}」，内容已锁定，不可编辑。`
      return
    }
    name.value = bank.name
    description.value = bank.description || ''
    visibility.value = bank.visibility
    syncColumns(bank.columns)
    questionsText.value = (bank.questions || [])
      .map((q) => (q.values || []).join('\t'))
      .join('\n')
  } catch {
    // toast shown by interceptor
  } finally {
    loading.value = false
  }
}

async function save(submitAfter) {
  if (!canSave.value) {
    if (validation.value) notify(validation.value, 'error')
    return
  }
  saving.value = true
  try {
    const payload = {
      name: name.value.trim(),
      description: description.value.trim(),
      visibility: visibility.value,
    }
    if (!currentUuid.value) {
      const { data } = await api.post('/banks', { ...payload, columns: payloadColumns() })
      currentUuid.value = data.bank.uuid
      syncColumns(data.bank.columns)
    } else {
      await api.put(`/banks/${currentUuid.value}`, payload)
    }
    const { data } = await api.put(`/banks/${currentUuid.value}/questions`, {
      columns: payloadColumns(),
      questions: parsed.value.rows,
    })
    syncColumns(data.bank?.columns)
    if (submitAfter) {
      await api.post(`/banks/${currentUuid.value}/submit`)
    }
    notify(submitAfter ? '已保存并提交审核' : '已保存为草稿', 'success')
    router.push('/banks')
  } catch {
    // toast shown by interceptor; stay on page so the user's input is not lost
  } finally {
    saving.value = false
  }
}

onMounted(loadBank)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>{{ isNew ? '新建题库' : '编辑题库' }}</h1>
        <p>
          自定义表头和每列内容：每行一道题，各列内容按顺序用 <strong>Tab</strong> 分隔（可从表格软件直接复制粘贴）。
          行顺序即练习顺序，题目允许重复。
        </p>
      </div>
    </div>

    <div v-if="loading" class="card loading-block"><span class="spinner"></span>加载题库…</div>

    <div v-else-if="locked" class="card">
      <h2>无法编辑</h2>
      <p>{{ lockedMessage }}</p>
      <RouterLink class="btn btn-primary" to="/banks">返回题库</RouterLink>
    </div>

    <div v-else class="card">
      <div class="form-row">
        <label class="form-label" for="bank-name">题库名称 *</label>
        <input id="bank-name" v-model="name" class="input" maxlength="64" placeholder="例如：柜面数字基础练习" />
      </div>

      <div class="form-row">
        <label class="form-label" for="bank-desc">描述</label>
        <textarea
          id="bank-desc"
          v-model="description"
          class="textarea"
          style="min-height: 70px; font-family: inherit; font-size: 0.95rem"
          maxlength="500"
          placeholder="可选，最多 500 字"
        ></textarea>
        <div class="form-hint">{{ description.length }} / 500</div>
      </div>

      <div class="form-row" style="max-width: 280px">
        <label class="form-label" for="bank-vis">可见性</label>
        <select id="bank-vis" v-model="visibility" class="select">
          <option value="public">公开（所有用户可查看和练习）</option>
          <option value="private">私有（仅自己可用）</option>
        </select>
        <div class="form-hint">可见性可随时在题库列表中切换，无需重新审核；题目内容仍在提交审核后锁定。</div>
      </div>

      <div class="form-row">
        <span class="form-label">题库列（表头与顺序）*</span>
        <div class="column-editor">
          <div v-if="columns.length" class="column-head">
            <span>列序</span>
            <span>表头（1–{{ MAX_HEADER_LENGTH }} 个字符）</span>
            <span></span>
          </div>
          <p v-if="columns.length === 0" class="column-empty">
            还没有列。请点击下方「添加列」自行添加至少 1 列。
          </p>
          <div v-for="(col, index) in columns" :key="index" class="column-row">
            <span class="column-no">{{ index + 1 }}</span>
            <input
              :id="`bank-col-${index}`"
              :ref="(el) => setHeaderEl(index, el)"
              v-model="col.header"
              class="input"
              type="text"
              :maxlength="MAX_HEADER_LENGTH"
              :placeholder="`第 ${index + 1} 列表头`"
              :aria-label="`第 ${index + 1} 列表头`"
            />
            <button
              class="btn btn-sm btn-ghost column-del"
              type="button"
              title="删除该列"
              @click="removeColumn(index)"
            >
              删除
            </button>
          </div>
          <div class="column-actions">
            <button
              class="btn btn-sm"
              type="button"
              :disabled="columns.length >= MAX_COLUMNS"
              @click="addColumn"
            >
              ＋ 添加列
            </button>
            <span class="form-hint">最多 {{ MAX_COLUMNS }} 列；列顺序即练习和比赛时从左到右的录入顺序。</span>
          </div>
        </div>
        <div v-if="columnsError && columns.length" class="form-error">{{ columnsError }}</div>
      </div>

      <div class="form-row">
        <label class="form-label" for="bank-questions">{{ questionLabel }}</label>
        <textarea
          id="bank-questions"
          v-model="questionsText"
          class="textarea"
          style="min-height: 240px"
          spellcheck="false"
          :placeholder="questionsPlaceholder"
          @keydown="onQuestionsKeydown"
        ></textarea>
        <div class="form-hint">
          共 {{ parsed.rows.length }} 道有效题目
          <template v-if="parsed.invalid.length">
            · <span class="form-error" style="display: inline">{{ parsed.invalid.length }} 行格式有误</span>
          </template>
          · 每项内容 1–{{ MAX_CELL_LENGTH }} 个字，可包含数字、字母、中文、空格和标点（不能包含 Tab 或换行）
        </div>
        <div class="form-hint">在题目框内按 Tab 会插入制表符（切换列），不会跳到其他控件；按 Shift+Tab 可离开文本框。</div>
        <div v-if="parsed.invalid.length" class="form-error">
          <div v-for="item in parsed.invalid.slice(0, 5)" :key="item.line">
            第 {{ item.line }} 行：{{ item.reason }}（「{{ item.text.slice(0, 30) }}」）
          </div>
          <div v-if="parsed.invalid.length > 5">……还有 {{ parsed.invalid.length - 5 }} 行</div>
        </div>
      </div>

      <p v-if="validation && (name || questionsText)" class="form-error">{{ validation }}</p>

      <div class="row-actions" style="margin-top: 16px">
        <button class="btn btn-primary" type="button" :disabled="!canSave" @click="save(false)">
          <span v-if="saving" class="spinner"></span>保存草稿
        </button>
        <button class="btn" type="button" :disabled="!canSave" @click="save(true)">
          <span v-if="saving" class="spinner"></span>保存并提交审核
        </button>
        <RouterLink class="btn btn-ghost" to="/banks">取消</RouterLink>
      </div>
    </div>
  </div>
</template>

<style scoped>
.column-editor {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
  background: #fbfcfe;
}

.column-head,
.column-row {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr) 64px;
  gap: 10px;
  align-items: center;
}

.column-head {
  font-size: 0.78rem;
  color: var(--text-muted);
  padding: 0 2px 6px;
}

.column-row {
  margin-bottom: 8px;
}

.column-no {
  color: var(--text-muted);
  font-family: var(--mono);
  font-size: 0.82rem;
  text-align: center;
}

.column-empty {
  margin: 0 0 8px;
  padding: 10px 4px;
  color: var(--text-muted);
  font-size: 0.9rem;
}

.column-del {
  color: var(--danger);
  width: 100%;
}

.column-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 4px;
}

.column-actions .form-hint {
  margin-top: 0;
}
</style>
