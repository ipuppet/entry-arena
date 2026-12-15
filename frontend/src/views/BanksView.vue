<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import api from '../api/client'
import ColumnPicker from '../components/ColumnPicker.vue'
import { notify } from '../notify'
import { useAuthStore } from '../stores/auth'
import { usePracticeStore } from '../stores/practice'
import { columnsText, formatDateTime, statusLabel } from '../utils/format'

const auth = useAuthStore()
const practice = usePracticeStore()
const router = useRouter()
const PAGE_SIZE = 10

const loading = ref(true)
const banks = ref([])
const page = ref(1)
const pagination = ref({ page: 1, page_size: PAGE_SIZE, total: 0, pages: 0 })
const busyUuid = ref('')

const previewBank = ref(null)
const previewQuestions = ref([])
const previewColumns = ref([])
const previewLoading = ref(false)

const pickerBank = ref(null)
const selectedKeys = ref([])
const startingUuid = ref('')

const pages = computed(() => pagination.value.pages || 0)

async function load() {
  loading.value = true
  try {
    const { data } = await api.get('/banks', {
      params: { scope: 'all', page: page.value, page_size: PAGE_SIZE },
    })
    banks.value = data.items
    pagination.value = data.pagination
    if (page.value > 1 && banks.value.length === 0 && pagination.value.total > 0) {
      page.value -= 1
      await load()
    }
  } catch {
    // toast shown by interceptor
  } finally {
    loading.value = false
  }
}

function goPage(next) {
  if (next < 1 || next > pages.value || next === page.value) return
  page.value = next
  load()
}

function isOwner(bank) {
  return !!bank.owner && bank.owner.uuid === auth.user?.uuid
}

function canEdit(bank) {
  return isOwner(bank) && (bank.status === 'draft' || bank.status === 'rejected')
}

async function toggleVisibility(bank) {
  if (busyUuid.value) return
  const next = bank.visibility === 'private' ? 'public' : 'private'
  if (next === 'private') {
    const tip =
      '设为私有后，其他用户将无法在题库和练习页面看到它，同时会取消比赛套题标记；若正被已发布或进行中的比赛使用则暂时不能切换。确定继续吗？'
    if (!window.confirm(tip)) return
  }
  busyUuid.value = bank.uuid
  try {
    await api.put(`/banks/${bank.uuid}`, { visibility: next })
    if (next === 'public') {
      notify(
        bank.status === 'approved'
          ? '已设为公开，无需重新审核'
          : '已设为公开，提交审核并通过后其他用户才能看到',
        'success'
      )
    } else {
      notify('已设为私有', 'success')
    }
    await load()
  } catch {
    // toast shown by interceptor
  } finally {
    busyUuid.value = ''
  }
}

async function doAction(bank, action, successText) {
  if (busyUuid.value) return
  busyUuid.value = bank.uuid
  try {
    if (action === 'submit') {
      await api.post(`/banks/${bank.uuid}/submit`)
    } else if (action === 'withdraw') {
      const tip =
        bank.status === 'approved'
          ? '下架后题库将立即对其他用户不可用，并重新变为草稿。确定下架吗？'
          : '确定撤回审核并转为草稿吗？'
      if (!window.confirm(tip)) return
      await api.post(`/banks/${bank.uuid}/withdraw`)
    }
    notify(successText, 'success')
    await load()
  } catch {
    // toast shown by interceptor
  } finally {
    busyUuid.value = ''
  }
}

async function removeBank(bank) {
  if (busyUuid.value) return
  if (!window.confirm(`确定删除题库「${bank.name}」吗？已有练习记录会保留，但题库不可恢复。`)) return
  busyUuid.value = bank.uuid
  try {
    await api.delete(`/banks/${bank.uuid}`)
    notify('题库已删除', 'success')
    await load()
  } catch {
    // toast shown by interceptor
  } finally {
    busyUuid.value = ''
  }
}

async function openPreview(bank) {
  previewBank.value = bank
  previewQuestions.value = []
  previewColumns.value = bank.columns || []
  previewLoading.value = true
  try {
    const { data } = await api.post('/practice/sessions', { bank_uuid: bank.uuid, preview: true })
    previewQuestions.value = data.questions || []
    previewColumns.value = data.columns || bank.columns || []
  } catch {
    previewBank.value = null
  } finally {
    previewLoading.value = false
  }
}

function canSubmit(bank) {
  return isOwner(bank) && bank.visibility === 'public' && canEdit(bank)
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
        <h1>题库</h1>
        <p>这里展示所有公开题库，以及你创建的题库。新建题库默认私有，保存后即可自己练习；公开题库或设为比赛套题需单独提交管理员审核，审核通过后内容锁定。</p>
      </div>
      <div class="actions">
        <RouterLink class="btn btn-primary" to="/banks/new">+ 新建题库</RouterLink>
      </div>
    </div>

    <div class="card">
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="banks.length === 0" class="empty">
        暂无公开题库，你还没有创建题库。<RouterLink to="/banks/new">创建第一个题库 →</RouterLink>
      </div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>题库</th>
              <th>状态</th>
              <th class="text-right">题数</th>
              <th>可见性</th>
              <th>更新时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="bank in banks" :key="bank.uuid">
              <td>
                <strong>{{ bank.name }}</strong>
                <span v-if="isOwner(bank)" class="tag tag-joined owner-tag">我创建的</span>
                <div v-else-if="bank.owner" class="muted small">
                  {{ bank.owner.nickname }} · {{ bank.owner.branch }}
                </div>
                <div class="muted small">列：{{ columnsText(bank.columns) }}</div>
                <div v-if="bank.description" class="muted small">{{ bank.description }}</div>
                <div v-if="bank.status === 'rejected' && bank.reject_reason" class="form-error">
                  驳回原因：{{ bank.reject_reason }}
                </div>
              </td>
              <td><span class="tag" :class="`tag-${bank.status}`">{{ statusLabel(bank.status) }}</span></td>
              <td class="num text-right">{{ bank.question_count }}</td>
              <td>
                <button
                  v-if="isOwner(bank)"
                  class="btn btn-sm visibility-toggle"
                  :class="bank.visibility === 'private' ? 'is-private' : 'is-public'"
                  type="button"
                  :disabled="!!busyUuid"
                  :title="`点击设为${bank.visibility === 'private' ? '公开' : '私有'}`"
                  @click="toggleVisibility(bank)"
                >
                  <span v-if="busyUuid === bank.uuid" class="spinner"></span>
                  {{ bank.visibility === 'private' ? '私有' : '公开' }}
                </button>
                <span v-else class="tag">公开</span>
              </td>
              <td class="num small muted">{{ formatDateTime(bank.updated_at) }}</td>
              <td>
                <div class="actions">
                  <button class="btn btn-sm" type="button" @click="openPreview(bank)">预览</button>
                  <button
                    class="btn btn-sm btn-primary"
                    type="button"
                    :disabled="!!startingUuid"
                    @click="openPicker(bank)"
                  >
                    开始练习
                  </button>
                  <RouterLink
                    v-if="canEdit(bank)"
                    class="btn btn-sm"
                    :to="{ name: 'bank-edit', params: { uuid: bank.uuid } }"
                  >
                    编辑
                  </RouterLink>
                  <button
                    v-if="canSubmit(bank)"
                    class="btn btn-sm btn-primary"
                    type="button"
                    :disabled="busyUuid === bank.uuid"
                    @click="doAction(bank, 'submit', '已提交审核')"
                  >
                    提交审核
                  </button>
                  <span
                    v-if="isOwner(bank) && canEdit(bank) && bank.visibility === 'private'"
                    class="muted small"
                    title="私有题库无需审核，保存后即可自己练习"
                  >
                    私有题库无需审核
                  </span>
                  <button
                    v-if="isOwner(bank) && (bank.status === 'pending' || bank.status === 'approved')"
                    class="btn btn-sm"
                    type="button"
                    :disabled="busyUuid === bank.uuid"
                    @click="doAction(bank, 'withdraw', bank.status === 'approved' ? '题库已下架' : '已撤回为草稿')"
                  >
                    {{ bank.status === 'approved' ? '下架' : '撤回' }}
                  </button>
                  <button
                    v-if="isOwner(bank)"
                    class="btn btn-sm btn-danger"
                    type="button"
                    :disabled="busyUuid === bank.uuid"
                    @click="removeBank(bank)"
                  >
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="pages > 1" class="pagination">
        <button class="btn btn-sm" type="button" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
        <span>第 {{ page }} / {{ pages }} 页，共 {{ pagination.total }} 个</span>
        <button class="btn btn-sm" type="button" :disabled="page >= pages" @click="goPage(page + 1)">下一页</button>
      </div>
    </div>

    <div v-if="previewBank" class="modal-backdrop" @click.self="previewBank = null">
      <div class="modal modal-wide">
        <div class="modal-header">
          <div>
            <h2>{{ previewBank.name }}</h2>
            <span class="muted small">
              {{ statusLabel(previewBank.status) }} · 共 {{ previewQuestions.length }} 题 · 预览模式不计分、不入库
            </span>
          </div>
          <button class="modal-close" type="button" aria-label="关闭" @click="previewBank = null">×</button>
        </div>
        <div v-if="previewLoading" class="loading-block"><span class="spinner"></span>加载题目…</div>
        <div v-else-if="previewQuestions.length === 0" class="empty">这个题库还没有题目。</div>
        <div v-else class="question-preview">
          <table class="table">
            <thead>
              <tr>
                <th style="width: 60px">题号</th>
                <th v-for="col in previewColumns" :key="col.key">{{ col.header }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="q in previewQuestions" :key="q.seq">
                <td class="num muted">{{ q.seq }}</td>
                <td v-for="(col, index) in previewColumns" :key="`${q.seq}-${col.key}`" class="preview-value">
                  {{ q.values?.[index] }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div v-if="pickerBank" class="modal-backdrop" @click.self="closePicker">
      <div class="modal" style="max-width: 620px" role="dialog" aria-modal="true" aria-labelledby="bank-practice-title">
        <div class="modal-header">
          <div>
            <h2 id="bank-practice-title">选择练习列</h2>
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
.preview-value {
  font-family: var(--mono);
  font-size: 0.86rem;
  word-break: break-word;
  max-width: 320px;
}
.owner-tag {
  margin-left: 6px;
}
.visibility-toggle {
  border-radius: 999px;
  font-weight: 600;
}
.visibility-toggle.is-public {
  background: var(--primary-soft);
  border-color: transparent;
  color: var(--primary-dark);
}
.visibility-toggle.is-private {
  background: var(--surface-2);
  color: var(--text-muted);
}
</style>
