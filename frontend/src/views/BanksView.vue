<script setup>
import { onMounted, ref } from 'vue'
import api from '../api/client'
import { notify } from '../notify'
import { useAuthStore } from '../stores/auth'
import { bankStatusLabel, columnsLabel, formatDateTime } from '../utils/format'
import PaginationBar from '../components/PaginationBar.vue'
import PracticeStartDialog from '../components/PracticeStartDialog.vue'
import QuestionPreviewTable from '../components/QuestionPreviewTable.vue'
import { usePagination } from '../composables/usePagination'
import { confirmAction } from '../utils/confirm'

const auth = useAuthStore()
const banks = ref([])
const busyUuid = ref('')

const previewBank = ref(null)
const previewQuestions = ref([])
const previewColumns = ref([])
const previewLoading = ref(false)

const pickerBank = ref(null)

const { isLoading, page, pagination, load, goPage } = usePagination(
  async (p) => {
    const { data } = await api.get('/banks', {
      params: { scope: 'all', page: p, page_size: 10 },
    })
    banks.value = data.items
    return data.pagination
  }
)

function isOwner(bank) {
  return !!bank.owner && bank.owner.uuid === auth.user?.uuid
}

function canEdit(bank) {
  return isOwner(bank) && (bank.status === 'ready' || bank.status === 'rejected')
}

function showsReviewStatus(bank) {
  return isOwner(bank) && bank.status !== 'ready'
}

async function toggleVisibility(bank) {
  if (busyUuid.value) return
  const next = bank.visibility === 'private' ? 'public' : 'private'
  if (next === 'private') {
    const confirmed = await confirmAction(
      '设为私有后，其他用户将无法在题库和练习页面看到它，同时会取消比赛套题标记；若正被报名中或进行中的比赛使用则暂时不能切换。确定继续吗？',
      { title: '设为私有', confirmText: '设为私有' }
    )
    if (!confirmed) return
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

async function submitOrWithdraw(bank, action, message) {
  if (busyUuid.value) return
  if (action === 'withdraw') {
    const tip =
      bank.status === 'approved'
        ? '下架后题库将立即对其他用户不可用，并回到已就绪状态。确定下架吗？'
        : '确定撤回审核并转为已就绪状态吗？'
    const confirmed = await confirmAction(tip, {
      title: bank.status === 'approved' ? '下架题库' : '撤回审核',
      confirmText: '确定',
    })
    if (!confirmed) return
  }
  busyUuid.value = bank.uuid
  try {
    if (action === 'submit') {
      await api.post(`/banks/${bank.uuid}/submit`)
    } else if (action === 'withdraw') {
      await api.post(`/banks/${bank.uuid}/withdraw`)
    }
    notify(message, 'success')
    await load()
  } catch {
    // toast shown by interceptor
  } finally {
    busyUuid.value = ''
  }
}

async function deleteBank(bank) {
  if (busyUuid.value) return
  const confirmed = await confirmAction(
    `确定删除题库「${bank.name}」吗？已有练习记录会保留，但题库不可恢复。`,
    { title: '删除题库', confirmText: '删除', danger: true }
  )
  if (!confirmed) return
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
  pickerBank.value = bank
}

function closePicker() {
  pickerBank.value = null
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>题库</h1>
        <p>这里展示所有公开题库，以及你创建的题库。新建题库默认私有，保存后即可自己练习，也可以直接用于自己创建的比赛的套题；公开或由管理员设为比赛套题需单独提交审核，审核通过后内容锁定。</p>
      </div>
      <div class="actions">
        <RouterLink class="btn btn-primary" to="/banks/new">+ 新建题库</RouterLink>
      </div>
    </div>

    <div class="card">
      <div v-if="isLoading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="banks.length === 0" class="empty">
        暂无公开题库，你还没有创建题库。<RouterLink to="/banks/new">创建第一个题库 →</RouterLink>
      </div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>题库</th>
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
                <span
                  v-if="showsReviewStatus(bank)"
                  class="tag"
                  :class="`tag-${bank.status}`"
                >
                  {{ bankStatusLabel(bank.status) }}
                </span>
                <div v-if="!isOwner(bank) && bank.owner" class="muted small">
                  {{ bank.owner.nickname }} · {{ bank.owner.branch }}
                </div>
                <div class="muted small">列：{{ columnsLabel(bank.columns) }}</div>
                <div v-if="bank.description" class="muted small">{{ bank.description }}</div>
                <div v-if="bank.status === 'rejected' && bank.reject_reason" class="form-error">
                  驳回原因：{{ bank.reject_reason }}
                </div>
              </td>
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
                  <button class="btn btn-sm btn-primary" type="button" @click="openPicker(bank)">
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
                    @click="submitOrWithdraw(bank, 'submit', '已提交审核')"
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
                    @click="submitOrWithdraw(bank, 'withdraw', bank.status === 'approved' ? '题库已下架' : '已撤回为已就绪')"
                  >
                    {{ bank.status === 'approved' ? '下架' : '撤回' }}
                  </button>
                  <button
                    v-if="isOwner(bank)"
                    class="btn btn-sm btn-danger"
                    type="button"
                    :disabled="busyUuid === bank.uuid"
                    @click="deleteBank(bank)"
                  >
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <PaginationBar
        :page="page"
        :pages="pagination.pages"
        :total="pagination.total"
        unit="个"
        @change="goPage"
      />
    </div>

    <div v-if="previewBank" class="modal-backdrop" @click.self="previewBank = null">
      <div class="modal modal-wide">
        <div class="modal-header">
          <div>
            <h2>{{ previewBank.name }}</h2>
            <span class="muted small">
              <template v-if="showsReviewStatus(previewBank)">
                {{ bankStatusLabel(previewBank.status) }} ·
              </template>
              共 {{ previewQuestions.length }} 题 · 预览模式不计分、不入库
            </span>
          </div>
          <button class="modal-close" type="button" aria-label="关闭" @click="previewBank = null">×</button>
        </div>
        <div v-if="previewLoading" class="loading-block"><span class="spinner"></span>加载题目…</div>
        <div v-else-if="previewQuestions.length === 0" class="empty">这个题库还没有题目。</div>
        <div v-else class="question-preview">
          <QuestionPreviewTable :columns="previewColumns" :questions="previewQuestions" />
        </div>
      </div>
    </div>

    <PracticeStartDialog v-if="pickerBank" :bank="pickerBank" @close="closePicker" />
  </div>
</template>

<style scoped>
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
