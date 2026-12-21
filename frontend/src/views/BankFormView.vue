<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api from '../api/client'
import { useAuthStore } from '../stores/auth'
import { notify } from '../notify'
import { bankStatusLabel } from '../utils/format'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const MAX_COLUMNS = 12
const MAX_ROWS = 1000
const MAX_HEADER_LENGTH = 20
const MAX_CELL_LENGTH = 120
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024
const UPLOAD_EXTENSIONS = ['pdf', 'xlsx', 'xlsm']

const currentUuid = ref(route.params.uuid || '')
const isNew = computed(() => !currentUuid.value)
const isLoading = ref(false)
const submitting = ref(false)
const isLocked = ref(false)
const lockedMessage = ref('')

const name = ref('')
const description = ref('')
const visibility = ref('private')
const mode = ref('manual')
const columns = ref([])
const rows = ref([])
let nextRowId = 0

const showValidation = ref(false)
const editorEl = ref(null)
const gridScrollEl = ref(null)

const uploadInput = ref(null)
const uploadFile = ref(null)
const uploadError = ref('')
const uploadNotice = ref('')
const uploading = ref(false)
const isDragActive = ref(false)
const importMeta = ref(null)

const charLength = (value) => Array.from(String(value ?? '')).length

function formatFileSize(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes} B`
}

function fileExtension(filename) {
  const parts = String(filename || '').toLowerCase().split('.')
  return parts.length > 1 ? parts.pop() : ''
}

function uploadFileError(file) {
  if (!file) return '请选择要上传的文件'
  if (charLength(file.name) > 255) return '文件名过长，请重命名后再上传'
  if (!UPLOAD_EXTENSIONS.includes(fileExtension(file.name))) {
    return '仅支持 PDF 或 Excel（.xlsx / .xlsm）文件'
  }
  if (file.size === 0) return '文件为空，请重新选择'
  if (file.size > MAX_UPLOAD_BYTES) return '文件大小不能超过 10MB'
  return ''
}

function setUploadFile(file) {
  if (uploading.value) return
  uploadNotice.value = ''
  const error = uploadFileError(file)
  if (error) {
    uploadFile.value = null
    uploadError.value = error
    if (uploadInput.value) uploadInput.value.value = ''
    return
  }
  uploadError.value = ''
  uploadFile.value = file
}

function onFileChange(event) {
  const file = event.target.files?.[0]
  setUploadFile(file)
  // Clear the native input so choosing the same file again still fires change.
  event.target.value = ''
}

function chooseFile() {
  if (uploading.value) return
  uploadInput.value?.click()
}

function onDrop(event) {
  isDragActive.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) setUploadFile(file)
}

function setMode(next) {
  if (uploading.value) return
  mode.value = next
}

function createRow(values = [], count = columns.value.length) {
  const normalized = Array.from({ length: count }, (_, index) => String(values?.[index] ?? ''))
  return { id: nextRowId++, values: normalized }
}

function rowHasContent(row) {
  return row.values.some((value) => String(value ?? '').trim() !== '')
}

const hasEditorContent = computed(
  () =>
    rows.value.some((row) => rowHasContent(row)) ||
    columns.value.some((col) => String(col.header ?? '').trim() !== '')
)

function initBlankEditor() {
  // Start with a ready-to-fill table: two common columns and one empty row.
  // The user can rename/remove them before filling anything in.
  columns.value = [
    { key: null, header: '' },
    { key: null, header: '' },
  ]
  rows.value = [createRow([])]
}

async function parseUpload() {
  if (uploading.value) return
  const error = uploadFileError(uploadFile.value)
  if (error) {
    uploadError.value = error
    return
  }
  if (
    hasEditorContent.value &&
    !window.confirm('解析文件会用导入结果覆盖下方表格中的列和题目，确定继续吗？')
  ) {
    return
  }
  uploading.value = true
  uploadError.value = ''
  uploadNotice.value = ''
  try {
    const formData = new FormData()
    formData.append('file', uploadFile.value)
    const { data } = await api.post('/banks/import', formData, {
      timeout: 60000,
      silent: true,
    })
    const parsedColumns = Array.isArray(data.columns) ? data.columns : []
    const parsedQuestions = Array.isArray(data.questions) ? data.questions : []
    columns.value = parsedColumns.map((col) => ({ key: col.key ?? null, header: col.header }))
    rows.value = parsedQuestions.map((question) => createRow(question.values || []))
    importMeta.value = {
      format: data.format === 'pdf' ? 'PDF' : 'Excel',
      filename: uploadFile.value?.name || '已上传文件',
      rowCount: parsedQuestions.length,
      columnCount: parsedColumns.length,
    }
    showValidation.value = false
    uploadNotice.value = `已解析 ${data.row_count} 道题、${parsedColumns.length} 列（${
      data.format === 'pdf' ? 'PDF' : 'Excel'
    }），已载入下方表格，可逐格校对修改后保存。`
    notify('文件解析成功', 'success')
    await nextTick()
    editorEl.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  } catch (error) {
    uploadError.value = error.apiMessage || '文件解析失败，请稍后重试'
  } finally {
    uploading.value = false
  }
}

function columnLabel(index) {
  return String(columns.value[index]?.header ?? '').trim() || `第 ${index + 1} 列`
}

// Only pure numeric values with correctly grouped ASCII commas are treated as
// thousands separators.  Addresses, prose, or malformed "1,23" stay untouched.
const THOUSANDS_SEPARATOR_PATTERN = /^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$/

function hasThousandsSeparator(value) {
  return THOUSANDS_SEPARATOR_PATTERN.test(String(value ?? '').trim())
}

const thousandsSeparatorCounts = computed(() =>
  columns.value.map((_, colIndex) =>
    rows.value.reduce(
      (count, row) => count + (hasThousandsSeparator(row.values[colIndex]) ? 1 : 0),
      0
    )
  )
)

function removeThousandsSeparators(index) {
  const matches = rows.value.filter((row) => hasThousandsSeparator(row.values[index]))
  if (matches.length === 0) return
  if (
    !window.confirm(
      `将移除第 ${index + 1} 列「${columnLabel(index)}」中 ${
        matches.length
      } 个单元格的千分位逗号，仅处理如 1,234.56 的纯数字格式，其余内容保持不变。确定继续吗？`
    )
  ) {
    return
  }
  matches.forEach((row) => {
    row.values[index] = String(row.values[index] ?? '').replace(/,/g, '')
  })
  notify(`已移除第 ${index + 1} 列 ${matches.length} 个单元格的千分位逗号`, 'success')
}

const columnProblems = computed(() => {
  const emptyMessage =
    columns.value.length === 0
      ? '请至少添加 1 列'
      : columns.value.length > MAX_COLUMNS
        ? `最多 ${MAX_COLUMNS} 列`
        : ''
  if (emptyMessage) return { message: emptyMessage, indices: new Set() }

  const foldedCounts = new Map()
  columns.value.forEach((col) => {
    const header = String(col.header ?? '').trim()
    if (!header) return
    const folded = header.toLocaleLowerCase()
    foldedCounts.set(folded, (foldedCounts.get(folded) || 0) + 1)
  })

  const indices = new Set()
  for (let index = 0; index < columns.value.length; index += 1) {
    const raw = columns.value[index].header
    const header = String(raw ?? '').trim()
    if (!header) {
      indices.add(index)
      return { message: `请填写第 ${index + 1} 列表头`, indices }
    }
    if (header.length > MAX_HEADER_LENGTH || /[\t\r\n]/.test(header)) {
      indices.add(index)
      return {
        message: `第 ${index + 1} 列表头须为 1–${MAX_HEADER_LENGTH} 个字符，且不能包含 Tab 或换行`,
        indices,
      }
    }
    if ((foldedCounts.get(header.toLocaleLowerCase()) || 0) > 1) {
      indices.add(index)
      return { message: `表头「${header}」重复，请使用不同的列名`, indices }
    }
  }
  return { message: '', indices }
})

const columnsError = computed(() => columnProblems.value.message)
const invalidHeaders = computed(() => columnProblems.value.indices)

const invalidCells = computed(() => {
  const invalid = new Map()
  const columnCount = columns.value.length
  rows.value.forEach((row, rowIndex) => {
    for (let colIndex = 0; colIndex < columnCount; colIndex += 1) {
      const value = String(row.values[colIndex] ?? '').trim()
      if (!value) {
        invalid.set(`${rowIndex}:${colIndex}`, '不能为空')
      } else if (charLength(value) > MAX_CELL_LENGTH) {
        invalid.set(`${rowIndex}:${colIndex}`, `不能超过 ${MAX_CELL_LENGTH} 个字符`)
      }
    }
  })
  return invalid
})

function cellError(rowIndex, colIndex) {
  return invalidCells.value.get(`${rowIndex}:${colIndex}`) || ''
}

function isCellInvalid(rowIndex, colIndex) {
  return showValidation.value && invalidCells.value.has(`${rowIndex}:${colIndex}`)
}

const gridMinWidth = computed(() => `${56 + columns.value.length * 204 + 132}px`)

const validationMessage = computed(() => {
  if (!name.value.trim()) return '请填写题库名称'
  if (charLength(name.value.trim()) > 64) return '题库名称不能超过 64 个字符'
  if (charLength(description.value) > 500) return '描述不能超过 500 个字符'
  if (columnsError.value) return columnsError.value
  if (rows.value.length === 0) return '请至少添加 1 道题目'
  if (rows.value.length > MAX_ROWS) return `最多 ${MAX_ROWS} 道题目`
  for (let rowIndex = 0; rowIndex < rows.value.length; rowIndex += 1) {
    for (let colIndex = 0; colIndex < columns.value.length; colIndex += 1) {
      const error = cellError(rowIndex, colIndex)
      if (error) {
        return `第 ${rowIndex + 1} 题第 ${colIndex + 1} 列「${columnLabel(colIndex)}」${error}`
      }
    }
  }
  return ''
})

function focusHeader(index) {
  nextTick(() => {
    const el = editorEl.value?.querySelector(`[data-header="${index}"]`)
    if (!el) return
    el.focus({ preventScroll: true })
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  })
}

function focusCell(rowIndex, colIndex) {
  nextTick(() => {
    const el = gridScrollEl.value?.querySelector(`[data-cell="${rowIndex}:${colIndex}"]`)
    if (!el) return
    el.focus({ preventScroll: true })
    if (el instanceof HTMLInputElement) {
      el.setSelectionRange(el.value.length, el.value.length)
    }
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  })
}

function focusFirstInvalid() {
  if (!name.value.trim() || charLength(name.value.trim()) > 64) {
    document.getElementById('bank-name')?.focus()
    return
  }
  if (charLength(description.value) > 500) {
    document.getElementById('bank-desc')?.focus()
    return
  }
  if (columnsError.value) {
    const index = invalidHeaders.value.size ? Math.min(...invalidHeaders.value) : 0
    focusHeader(index)
    return
  }
  if (rows.value.length === 0) {
    editorEl.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    return
  }
  for (let rowIndex = 0; rowIndex < rows.value.length; rowIndex += 1) {
    for (let colIndex = 0; colIndex < columns.value.length; colIndex += 1) {
      if (invalidCells.value.has(`${rowIndex}:${colIndex}`)) {
        focusCell(rowIndex, colIndex)
        return
      }
    }
  }
}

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
  columns.value.push({ key: null, header: '' })
  rows.value.forEach((row) => row.values.push(''))
  focusHeader(columns.value.length - 1)
}

function removeColumn(index) {
  if (columns.value.length <= 1) return
  const hasData = rows.value.some((row) => String(row.values[index] ?? '').trim() !== '')
  if (
    hasData &&
    !window.confirm(`删除「${columnLabel(index)}」列会同时删除该列下的全部内容，确定继续吗？`)
  ) {
    return
  }
  rows.value.forEach((row) => row.values.splice(index, 1))
  columns.value.splice(index, 1)
  focusHeader(Math.min(index, columns.value.length - 1))
}

function addRow(focusColumnIndex = 0) {
  if (rows.value.length >= MAX_ROWS) {
    notify(`最多 ${MAX_ROWS} 道题目`, 'error')
    return
  }
  rows.value.push(createRow([]))
  focusCell(rows.value.length - 1, Math.min(focusColumnIndex, columns.value.length - 1))
}

function duplicateRow(index) {
  if (rows.value.length >= MAX_ROWS) {
    notify(`最多 ${MAX_ROWS} 道题目`, 'error')
    return
  }
  rows.value.splice(index + 1, 0, createRow([...rows.value[index].values]))
}

function removeRow(index) {
  if (rowHasContent(rows.value[index]) && !window.confirm(`确定删除第 ${index + 1} 题吗？`)) {
    return
  }
  rows.value.splice(index, 1)
  if (rows.value.length > 0) {
    focusCell(Math.min(index, rows.value.length - 1), 0)
  }
}

function moveRow(index, offset) {
  const target = index + offset
  if (target < 0 || target >= rows.value.length) return
  const [moved] = rows.value.splice(index, 1)
  rows.value.splice(target, 0, moved)
}

function handleCellKeydown(event, rowIndex, colIndex) {
  if (event.isComposing) return
  if (event.ctrlKey || event.metaKey || event.altKey) return
  const columnCount = columns.value.length

  if (event.key === 'Enter') {
    event.preventDefault()
    if (event.shiftKey) {
      if (rowIndex > 0) focusCell(rowIndex - 1, 0)
      return
    }
    if (rowIndex < rows.value.length - 1) {
      focusCell(rowIndex + 1, 0)
      return
    }
    // Enter on the last populated row adds a new row and starts at its first column.
    if (rows.value.length < MAX_ROWS && rowHasContent(rows.value[rowIndex])) {
      addRow(0)
    }
    return
  }

  if (event.shiftKey || columnCount === 0) return
  if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (rowIndex > 0) focusCell(rowIndex - 1, colIndex)
    return
  }
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (rowIndex < rows.value.length - 1) focusCell(rowIndex + 1, colIndex)
    return
  }
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return

  // Left/right keep their normal text-cursor behavior inside a cell and only
  // move to the adjacent cell once the collapsed caret reaches the text edge.
  const input = event.currentTarget
  if (!(input instanceof HTMLInputElement)) return
  if (input.selectionStart !== input.selectionEnd) return
  if (event.key === 'ArrowLeft' && input.selectionStart === 0) {
    if (colIndex > 0) {
      event.preventDefault()
      focusCell(rowIndex, colIndex - 1)
    } else if (rowIndex > 0) {
      event.preventDefault()
      focusCell(rowIndex - 1, columnCount - 1)
    }
    return
  }
  if (event.key === 'ArrowRight' && input.selectionStart === input.value.length) {
    if (colIndex < columnCount - 1) {
      event.preventDefault()
      focusCell(rowIndex, colIndex + 1)
    } else if (rowIndex < rows.value.length - 1) {
      event.preventDefault()
      focusCell(rowIndex + 1, 0)
    }
  }
}

async function loadBank() {
  if (!currentUuid.value) return
  mode.value = 'manual'
  isLoading.value = true
  try {
    const { data } = await api.get(`/banks/${currentUuid.value}`)
    const bank = data.bank
    if (bank.owner?.uuid !== auth.user?.uuid) {
      isLocked.value = true
      lockedMessage.value = '只有题库创建者可以编辑该题库。'
      return
    }
    if (bank.status !== 'draft' && bank.status !== 'rejected') {
      isLocked.value = true
      lockedMessage.value = `该题库当前状态为「${bankStatusLabel(bank.status)}」，内容已锁定，不可编辑。`
      return
    }
    name.value = bank.name
    description.value = bank.description || ''
    visibility.value = bank.visibility
    syncColumns(bank.columns)
    rows.value = (bank.questions || []).map((question) => createRow(question.values || []))
    showValidation.value = false
  } catch {
    // toast shown by interceptor
  } finally {
    isLoading.value = false
  }
}

async function save() {
  if (uploading.value) return
  if (validationMessage.value) {
    showValidation.value = true
    notify(validationMessage.value, 'error')
    focusFirstInvalid()
    return
  }
  showValidation.value = false
  submitting.value = true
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
      questions: rows.value.map((row) => ({
        values: row.values.map((value) => String(value ?? '').trim()),
      })),
    })
    syncColumns(data.bank?.columns)
    notify('题库已保存', 'success')
    router.push('/banks')
  } catch {
    // toast shown by interceptor; stay on page so the user's input is not lost
  } finally {
    submitting.value = false
  }
}

if (!currentUuid.value) initBlankEditor()
onMounted(loadBank)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>{{ isNew ? '新建题库' : '编辑题库' }}</h1>
        <p>
          像表格一样管理题目：列名可直接在表头修改，每个格子对应一道题的一项内容。行顺序即练习顺序，题目允许重复。
        </p>
      </div>
    </div>

    <div v-if="isLoading" class="card loading-block"><span class="spinner"></span>加载题库…</div>

    <div v-else-if="isLocked" class="card">
      <h2>无法编辑</h2>
      <p>{{ lockedMessage }}</p>
      <RouterLink class="btn btn-primary" to="/banks">返回题库</RouterLink>
    </div>

    <div v-else class="card">
      <div v-if="isNew" class="form-row">
        <span class="form-label">新增方式 *</span>
        <div class="mode-switch" role="tablist" aria-label="新增方式">
          <button
            type="button"
            role="tab"
            class="mode-option"
            :class="{ active: mode === 'manual' }"
            :aria-selected="mode === 'manual'"
            :disabled="uploading"
            @click="setMode('manual')"
          >
            <strong>手动输入</strong>
            <span>直接在表格中逐格填写</span>
          </button>
          <button
            type="button"
            role="tab"
            class="mode-option"
            :class="{ active: mode === 'upload' }"
            :aria-selected="mode === 'upload'"
            :disabled="uploading"
            @click="setMode('upload')"
          >
            <strong>文件上传</strong>
            <span>PDF / Excel 解析后进入表格预览</span>
          </button>
        </div>
      </div>

      <div v-if="mode === 'upload'" class="form-row">
        <span class="form-label">上传文件 *</span>
        <div
          class="upload-box"
          :class="{ dragging: isDragActive, 'has-file': !!uploadFile }"
          @dragover.prevent="isDragActive = true"
          @dragleave.prevent="isDragActive = false"
          @drop.prevent="onDrop"
        >
          <input
            ref="uploadInput"
            class="upload-input"
            type="file"
            accept=".pdf,.xlsx,.xlsm,application/pdf,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel.sheet.macroEnabled.12"
            @change="onFileChange"
          />
          <template v-if="uploadFile">
            <div class="upload-file">
              <strong>{{ uploadFile.name }}</strong>
              <span class="muted small">{{ formatFileSize(uploadFile.size) }}</span>
            </div>
          </template>
          <p v-else class="upload-hint">拖拽文件到此处，或点击下方按钮选择文件</p>
          <div class="upload-actions">
            <button class="btn btn-sm" type="button" :disabled="uploading" @click="chooseFile">
              {{ uploadFile ? '重新选择' : '选择文件' }}
            </button>
            <button
              class="btn btn-sm btn-primary"
              type="button"
              :disabled="!uploadFile || uploading"
              @click="parseUpload"
            >
              <span v-if="uploading" class="spinner"></span>{{ uploading ? '解析中…' : '解析文件' }}
            </button>
          </div>
        </div>
        <div class="form-hint">
          支持 PDF 与 Excel（.xlsx / .xlsm），单个文件不超过 10MB。文件仅用于本次解析，解析完成后服务器会立即删除，不会保存。
          Excel 读取第一个有数据的工作表（首行为表头）；PDF 按固定表格模板解析。解析完成后在下方表格中预览和修改，保存前不会写入题库。
        </div>
        <div v-if="uploadError" class="form-error">{{ uploadError }}</div>
        <div v-if="uploadNotice" class="upload-notice">{{ uploadNotice }}</div>
      </div>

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
          <option value="private">私有（默认，仅自己可用）</option>
          <option value="public">公开（审核通过后所有用户可查看和练习）</option>
        </select>
        <div class="form-hint">私有题库保存后即可自己练习，无需审核；公开题库或设为比赛套题需要单独提交管理员审核。</div>
      </div>

      <section ref="editorEl" class="question-editor" aria-labelledby="question-editor-title">
        <div class="editor-toolbar">
          <div class="editor-heading">
            <h2 id="question-editor-title">题目表格 <span class="required-mark">*</span></h2>
            <div class="editor-counts" aria-live="polite">
              <span class="count-pill">{{ rows.length }} 道题</span>
              <span class="count-pill">{{ columns.length }} 列</span>
            </div>
          </div>
          <div class="editor-actions">
            <button
              class="btn btn-sm editor-add"
              type="button"
              :disabled="rows.length >= MAX_ROWS"
              @click="addRow(0)"
            >
              ＋ 添加题目
            </button>
            <button
              class="btn btn-sm"
              type="button"
              :disabled="columns.length >= MAX_COLUMNS"
              @click="addColumn"
            >
              ＋ 添加列
            </button>
          </div>
        </div>

        <div v-if="mode === 'upload' && importMeta" class="import-preview-bar">
          <span class="import-check" aria-hidden="true">✓</span>
          <span>
            <strong>导入预览</strong>
            · {{ importMeta.filename }} · {{ importMeta.format }} · 解析时 {{ importMeta.rowCount }} 道题 ×
            {{ importMeta.columnCount }} 列
          </span>
          <span class="import-tip">已展开在下方，可逐格校对修改；含千分位的列可在表头一键移除逗号</span>
        </div>

        <div ref="gridScrollEl" class="grid-scroll">
          <table class="question-grid" :style="{ minWidth: gridMinWidth }" aria-label="题目表格">
            <colgroup>
              <col class="col-index" />
              <col v-for="(_, index) in columns" :key="index" />
              <col class="col-actions" />
            </colgroup>
            <thead>
              <tr>
                <th class="grid-index grid-corner" scope="col">#</th>
                <th v-for="(col, index) in columns" :key="index" class="grid-head-cell" scope="col">
                  <div class="head-meta">
                    <span>第 {{ index + 1 }} 列</span>
                    <span class="head-tools">
                      <button
                        v-if="
                          mode === 'upload' &&
                          importMeta &&
                          thousandsSeparatorCounts[index] > 0
                        "
                        type="button"
                        class="header-clean"
                        :title="`移除第 ${index + 1} 列中 ${
                          thousandsSeparatorCounts[index]
                        } 个单元格的千分位逗号`"
                        :aria-label="`移除第 ${index + 1} 列千分位逗号，共 ${
                          thousandsSeparatorCounts[index]
                        } 个单元格`"
                        @click="removeThousandsSeparators(index)"
                      >
                        移除千分位
                        <span class="header-clean-count">{{
                          thousandsSeparatorCounts[index]
                        }}</span>
                      </button>
                      <button
                        type="button"
                        class="header-remove"
                        :disabled="columns.length <= 1"
                        :title="columns.length <= 1 ? '至少保留 1 列' : '删除该列'"
                        :aria-label="`删除第 ${index + 1} 列`"
                        @click="removeColumn(index)"
                      >
                        <svg
                          width="12"
                          height="12"
                          viewBox="0 0 16 16"
                          fill="none"
                          stroke="currentColor"
                          stroke-width="1.8"
                          stroke-linecap="round"
                          aria-hidden="true"
                        >
                          <path d="M4 4l8 8M12 4l-8 8" />
                        </svg>
                      </button>
                    </span>
                  </div>
                  <input
                    :data-header="index"
                    v-model="col.header"
                    class="header-input"
                    :class="{ invalid: showValidation && invalidHeaders.has(index) }"
                    type="text"
                    :maxlength="MAX_HEADER_LENGTH"
                    placeholder="输入列名"
                    :aria-label="`第 ${index + 1} 列表头`"
                    :aria-invalid="showValidation && invalidHeaders.has(index)"
                  />
                </th>
                <th class="grid-index grid-actions-head" scope="col">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, rowIndex) in rows" :key="row.id" class="grid-row">
                <th scope="row" class="grid-index row-number">{{ rowIndex + 1 }}</th>
                <td v-for="(col, colIndex) in columns" :key="colIndex" class="grid-cell">
                  <input
                    :data-cell="`${rowIndex}:${colIndex}`"
                    v-model="row.values[colIndex]"
                    class="cell-input"
                    :class="{ invalid: isCellInvalid(rowIndex, colIndex) }"
                    type="text"
                    :maxlength="MAX_CELL_LENGTH"
                    :placeholder="`输入${columnLabel(colIndex)}`"
                    :aria-label="`第 ${rowIndex + 1} 题，${columnLabel(colIndex)}`"
                    :aria-invalid="isCellInvalid(rowIndex, colIndex)"
                    :title="showValidation ? cellError(rowIndex, colIndex) : ''"
                    @keydown="handleCellKeydown($event, rowIndex, colIndex)"
                  />
                </td>
                <td class="grid-action-cell">
                  <button
                    type="button"
                    class="icon-btn"
                    :disabled="rowIndex === 0"
                    :title="rowIndex === 0 ? '已经是第一题' : '上移'"
                    :aria-label="`上移第 ${rowIndex + 1} 题`"
                    @click="moveRow(rowIndex, -1)"
                  >
                    <svg
                      width="15"
                      height="15"
                      viewBox="0 0 16 16"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.7"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      aria-hidden="true"
                    >
                      <path d="M4 9.5 8 5.5l4 4" />
                    </svg>
                  </button>
                  <button
                    type="button"
                    class="icon-btn"
                    :disabled="rowIndex === rows.length - 1"
                    :title="rowIndex === rows.length - 1 ? '已经是最后一题' : '下移'"
                    :aria-label="`下移第 ${rowIndex + 1} 题`"
                    @click="moveRow(rowIndex, 1)"
                  >
                    <svg
                      width="15"
                      height="15"
                      viewBox="0 0 16 16"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.7"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      aria-hidden="true"
                    >
                      <path d="M4 6.5 8 10.5l4-4" />
                    </svg>
                  </button>
                  <button
                    type="button"
                    class="icon-btn"
                    title="复制此题"
                    :aria-label="`复制第 ${rowIndex + 1} 题`"
                    @click="duplicateRow(rowIndex)"
                  >
                    <svg
                      width="15"
                      height="15"
                      viewBox="0 0 16 16"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.5"
                      stroke-linecap="round"
                      stroke-linejoin="round"
                      aria-hidden="true"
                    >
                      <rect x="5.5" y="5.5" width="7" height="7" rx="1.4" />
                      <path d="M10.5 5.5V4.8a1.3 1.3 0 0 0-1.3-1.3H4.8a1.3 1.3 0 0 0-1.3 1.3v4.4a1.3 1.3 0 0 0 1.3 1.3h.7" />
                    </svg>
                  </button>
                  <button
                    type="button"
                    class="icon-btn danger"
                    title="删除此题"
                    :aria-label="`删除第 ${rowIndex + 1} 题`"
                    @click="removeRow(rowIndex)"
                  >
                    <svg
                      width="15"
                      height="15"
                      viewBox="0 0 16 16"
                      fill="none"
                      stroke="currentColor"
                      stroke-width="1.6"
                      stroke-linecap="round"
                      aria-hidden="true"
                    >
                      <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
                    </svg>
                  </button>
                </td>
              </tr>
            </tbody>
          </table>

          <div v-if="rows.length === 0" class="grid-empty">
            <span class="grid-empty-icon" aria-hidden="true">▦</span>
            <strong>还没有题目</strong>
            <span>添加第一道题，或回到上方选择 PDF / Excel 导入。</span>
            <button class="btn btn-sm editor-add" type="button" @click="addRow(0)">
              ＋ 添加第一道题
            </button>
          </div>
        </div>

        <div class="editor-footer">
          <span class="form-hint">
            Enter 下一行第一列 · Shift+Enter 上一行第一列 · ↑↓ 切换行 · ←→ 到文字边界时切换格 · 每格最多
            {{ MAX_CELL_LENGTH }} 字
          </span>
          <span class="form-hint">
            最多 {{ MAX_ROWS }} 道题、{{ MAX_COLUMNS }} 列；列顺序就是练习和比赛时从左到右的录入顺序。
          </span>
        </div>
      </section>

      <div v-if="showValidation && validationMessage" class="validation-banner" role="alert">
        <span class="validation-badge" aria-hidden="true">!</span>
        <span>{{ validationMessage }}</span>
      </div>

      <div class="row-actions" style="margin-top: 16px">
        <button class="btn btn-primary" type="button" :disabled="submitting || uploading" @click="save">
          <span v-if="submitting" class="spinner"></span>保存
        </button>
        <RouterLink class="btn btn-ghost" to="/banks">取消</RouterLink>
        <span class="form-hint" style="margin: 0">填写完整后即可保存；提交审核请在题库列表中进行。</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mode-switch {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  max-width: 560px;
}

.mode-option {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  color: var(--text);
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.mode-option span {
  font-size: 0.8rem;
  color: var(--text-muted);
}

.mode-option.active {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.mode-option:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.upload-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 22px 16px;
  border: 1.5px dashed var(--border);
  border-radius: 10px;
  background: #fbfcfe;
  text-align: center;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.upload-box.dragging {
  border-color: var(--primary);
  background: var(--primary-soft);
}

.upload-box.has-file {
  border-style: solid;
}

.upload-input {
  display: none;
}

.upload-hint {
  margin: 0;
  color: var(--text-muted);
  font-size: 0.9rem;
}

.upload-file {
  display: flex;
  flex-direction: column;
  gap: 2px;
  word-break: break-all;
}

.upload-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}

.upload-notice {
  margin-top: 8px;
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--primary-soft);
  color: var(--primary-dark);
  font-size: 0.88rem;
}

/* ---------------- Question table editor ---------------- */

.question-editor {
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface);
  overflow: hidden;
  scroll-margin-top: 72px;
}

.editor-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-bottom: 1px solid var(--border);
  background: linear-gradient(180deg, #fbfcff 0%, #f7f9fd 100%);
}

.editor-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.editor-heading h2 {
  margin: 0;
  font-size: 1rem;
}

.required-mark {
  color: var(--danger);
  font-weight: 700;
}

.editor-counts {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.count-pill {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 9px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: #fff;
  color: var(--text-muted);
  font-size: 0.78rem;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.editor-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.editor-add {
  background: var(--primary-soft);
  border-color: transparent;
  color: var(--primary-dark);
  font-weight: 600;
}

.editor-add:hover:not(:disabled) {
  background: #dbe4ff;
  border-color: transparent;
}

.import-preview-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-bottom: 1px solid #dcece5;
  background: #f0f7f4;
  color: #26624c;
  font-size: 0.86rem;
}

.import-check {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--success);
  color: #fff;
  font-size: 0.72rem;
  font-weight: 700;
}

.import-tip {
  color: #56816f;
}

.grid-scroll {
  max-height: min(62vh, 620px);
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}

.question-grid {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
}

.col-index {
  width: 56px;
}

.col-actions {
  width: 132px;
}

.question-grid thead th {
  position: sticky;
  top: 0;
  z-index: 3;
  padding: 8px 10px 9px;
  border-bottom: 1px solid var(--border);
  background: #f8faff;
  color: var(--text-muted);
  font-size: 0.78rem;
  font-weight: 600;
  text-align: left;
}

.question-grid .grid-index {
  position: sticky;
  z-index: 4;
  width: 56px;
  padding: 0;
  background: #f8faff;
  text-align: center;
}

.question-grid thead .grid-index {
  z-index: 6;
  background: #f3f6fc;
}

.question-grid thead .grid-corner {
  left: 0;
  border-right: 1px solid var(--border);
  font-family: var(--numeric);
  font-variant-numeric: tabular-nums;
}

.question-grid thead .grid-actions-head {
  right: 0;
  width: 132px;
  border-left: 1px solid var(--border);
  text-align: center;
}

.head-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-height: 20px;
  margin-bottom: 5px;
  color: var(--text-muted);
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.head-tools {
  display: inline-flex;
  align-items: center;
  flex: none;
  gap: 2px;
}

.header-clean {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 20px;
  padding: 0 6px;
  border: 1px solid #f0d6a8;
  border-radius: 999px;
  background: #fff7e6;
  color: #935500;
  font: inherit;
  font-size: 0.68rem;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  transition: background 0.12s ease, border-color 0.12s ease, color 0.12s ease;
}

.header-clean:hover {
  border-color: #e7c281;
  background: #ffedc7;
  color: #7a4600;
}

.header-clean:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 1px;
}

.header-clean-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 15px;
  height: 15px;
  padding: 0 3px;
  border-radius: 999px;
  background: rgba(178, 106, 0, 0.14);
  color: #8a4e00;
  font-family: var(--numeric);
  font-size: 0.64rem;
  font-variant-numeric: tabular-nums;
}

.header-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #98a2b3;
  cursor: pointer;
}

.header-remove:hover:not(:disabled) {
  background: var(--danger-soft);
  color: var(--danger);
}

.header-remove:disabled {
  cursor: not-allowed;
  opacity: 0.28;
}

.header-input {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: #fff;
  color: var(--text);
  font: inherit;
  font-size: 0.92rem;
  font-weight: 650;
  outline: none;
  transition: border-color 0.12s ease, box-shadow 0.12s ease;
}

.header-input::placeholder {
  color: #a4aec0;
  font-weight: 400;
}

.header-input:hover {
  border-color: var(--border);
}

.header-input:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(53, 89, 224, 0.14);
}

.header-input.invalid {
  border-color: #e6a3a3;
  background: #fffafa;
}

.grid-row {
  --grid-row-bg: #fff;
}

.grid-row:hover,
.grid-row:focus-within {
  --grid-row-bg: #fafbff;
}

.grid-row > td,
.grid-row > th {
  border-bottom: 1px solid #edf0f5;
  background: var(--grid-row-bg);
}

.grid-row:last-child > td,
.grid-row:last-child > th {
  border-bottom: 0;
}

.question-grid tbody .grid-index {
  z-index: 2;
  background: var(--grid-row-bg);
}

.row-number {
  left: 0;
  border-right: 1px solid #edf0f5;
  color: var(--text-muted);
  font-family: var(--numeric);
  font-size: 0.8rem;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  user-select: none;
}

.grid-cell {
  padding: 0;
}

.cell-input {
  display: block;
  width: 100%;
  height: 44px;
  padding: 9px 12px;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: var(--text);
  font: inherit;
  font-size: 0.92rem;
  outline: none;
  box-shadow: inset 0 0 0 2px transparent;
  transition: background 0.1s ease, box-shadow 0.1s ease;
}

.cell-input::placeholder {
  color: #b2bbca;
}

.cell-input:hover {
  background: rgba(53, 89, 224, 0.03);
}

.cell-input:focus {
  position: relative;
  z-index: 1;
  background: #fff;
  box-shadow: inset 0 0 0 2px var(--primary);
}

.cell-input.invalid {
  background: #fff7f7;
  box-shadow: inset 0 0 0 1.5px #e3a1a1;
}

.cell-input.invalid:focus {
  box-shadow: inset 0 0 0 2px var(--danger);
}

.grid-action-cell {
  position: sticky;
  right: 0;
  z-index: 2;
  width: 132px;
  padding: 0 6px;
  border-left: 1px solid #edf0f5;
  background: var(--grid-row-bg);
  white-space: nowrap;
  text-align: center;
  box-shadow: -4px 0 8px -8px rgba(16, 24, 40, 0.12);
}

.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 27px;
  height: 27px;
  margin: 0 1px;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #8d99ad;
  cursor: pointer;
  vertical-align: middle;
  transition: background 0.12s ease, color 0.12s ease;
}

.icon-btn:hover:not(:disabled) {
  background: var(--primary-soft);
  color: var(--primary-dark);
}

.icon-btn.danger:hover:not(:disabled) {
  background: var(--danger-soft);
  color: var(--danger);
}

.icon-btn:disabled {
  cursor: not-allowed;
  opacity: 0.28;
}

.icon-btn:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 1px;
}

.grid-empty {
  position: sticky;
  left: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 38px 18px 42px;
  background: #fff;
  color: var(--text-muted);
  font-size: 0.88rem;
  text-align: center;
}

.grid-empty-icon {
  color: #b6c0d3;
  font-size: 1.7rem;
  line-height: 1;
}

.grid-empty strong {
  color: var(--text);
  font-size: 0.95rem;
}

.grid-empty .btn {
  margin-top: 6px;
}

.editor-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px 16px;
  padding: 9px 14px;
  border-top: 1px solid var(--border);
  background: #fbfcfe;
}

.editor-footer .form-hint {
  margin: 0;
  font-size: 0.78rem;
}

.validation-banner {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-top: 14px;
  padding: 10px 12px;
  border: 1px solid #f0c2c2;
  border-radius: 8px;
  background: var(--danger-soft);
  color: #b23c3c;
  font-size: 0.88rem;
}

.validation-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 18px;
  height: 18px;
  margin-top: 1px;
  border-radius: 50%;
  background: var(--danger);
  color: #fff;
  font-size: 0.72rem;
  font-weight: 700;
}
</style>
