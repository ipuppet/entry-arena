<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import api from '../../api/client'
import { notify } from '../../notify'
import { bankStatusLabel, columnsLabel, formatDateTime } from '../../utils/format'
import QuestionPreviewTable from '../../components/QuestionPreviewTable.vue'
import { confirmAction } from '../../utils/confirm'

const route = useRoute()
const router = useRouter()

const isLoading = ref(true)
const bank = ref(null)
const reason = ref('')
const submitting = ref(false)
const reasonError = ref('')

async function load() {
  isLoading.value = true
  try {
    const { data } = await api.get(`/admin/banks/${route.params.uuid}`)
    bank.value = data.bank
  } catch {
    bank.value = null
  } finally {
    isLoading.value = false
  }
}

async function review(action) {
  if (submitting.value || !bank.value) return
  reasonError.value = ''
  if (action === 'reject') {
    if (!reason.value.trim()) {
      reasonError.value = '驳回必须填写原因'
      return
    }
    if (reason.value.trim().length > 500) {
      reasonError.value = '驳回原因不能超过 500 个字符'
      return
    }
  } else {
    const confirmed = await confirmAction(
      `确定通过题库「${bank.value.name}」吗？通过后将对全体用户可用。`,
      { title: '通过审核', confirmText: '通过' }
    )
    if (!confirmed) return
  }
  submitting.value = true
  try {
    await api.post(`/admin/banks/${bank.value.uuid}/review`, {
      action,
      reason: action === 'reject' ? reason.value.trim() : undefined,
    })
    notify(action === 'approve' ? '审核已通过' : '已驳回该题库', 'success')
    router.push({ name: 'admin-reviews' })
  } catch {
    // toast shown by interceptor
  } finally {
    submitting.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>审核题库</h1>
        <p>请仔细核对题目内容；提交审核期间创建者无法修改题目。</p>
      </div>
      <div class="actions">
        <RouterLink class="btn btn-ghost" to="/admin/reviews">返回审核列表</RouterLink>
      </div>
    </div>

    <div v-if="isLoading" class="card loading-block"><span class="spinner"></span>加载中…</div>
    <div v-else-if="!bank" class="card empty">题库不存在或加载失败。</div>

    <template v-else>
      <div class="card">
        <div class="modal-header" style="align-items: center">
          <div>
            <h2 style="margin-bottom: 4px">{{ bank.name }}</h2>
            <span class="tag" :class="`tag-${bank.status}`">{{ bankStatusLabel(bank.status) }}</span>
            <span class="tag" :class="bank.visibility === 'private' ? 'tag-private' : ''">
              {{ bank.visibility === 'private' ? '私有' : '公开' }}
            </span>
            <span class="muted small">列：{{ columnsLabel(bank.columns) }}</span>
          </div>
        </div>
        <p v-if="bank.description" style="white-space: pre-line">{{ bank.description }}</p>
        <div class="stat-grid" style="margin-bottom: 0">
          <div class="stat-card">
            <div class="label">创建者</div>
            <div style="font-weight: 600">{{ bank.owner?.nickname }}</div>
            <div class="muted small">{{ bank.owner?.username }} · {{ bank.owner?.branch }}</div>
          </div>
          <div class="stat-card">
            <div class="label">题目数</div>
            <div class="value">{{ bank.questions?.length ?? bank.question_count }}</div>
          </div>
          <div class="stat-card">
            <div class="label">最近更新</div>
            <div style="font-weight: 600" class="num small">{{ formatDateTime(bank.updated_at) }}</div>
          </div>
          <div class="stat-card">
            <div class="label">审核信息</div>
            <div class="small">
              <template v-if="bank.reviewed_at">
                {{ bank.reviewer?.nickname || '管理员' }} · {{ formatDateTime(bank.reviewed_at) }}
              </template>
              <template v-else>尚未审核</template>
            </div>
          </div>
        </div>
        <p v-if="bank.reject_reason" class="form-error" style="margin-top: 12px">
          上次驳回原因：{{ bank.reject_reason }}
        </p>
      </div>

      <div class="card">
        <div class="card-title">题目列表（共 {{ bank.questions?.length || 0 }} 题）</div>
        <div v-if="!bank.questions || bank.questions.length === 0" class="empty">该题库没有题目。</div>
        <div v-else class="question-preview">
          <QuestionPreviewTable :columns="bank.columns" :questions="bank.questions" />
        </div>
      </div>

      <div v-if="bank.status === 'pending'" class="card">
        <div class="card-title">审核决定</div>
        <div class="form-row">
          <label class="form-label" for="reject-reason">驳回原因（驳回时必填，最多 500 字）</label>
          <textarea
            id="reject-reason"
            v-model="reason"
            class="textarea"
            style="min-height: 80px; font-family: inherit; font-size: 0.95rem"
            maxlength="500"
            placeholder="例如：存在非数字字符 / 题目重复度过高"
          ></textarea>
          <div class="form-hint">{{ reason.length }} / 500</div>
          <p v-if="reasonError" class="form-error">{{ reasonError }}</p>
        </div>
        <div class="row-actions">
          <button class="btn btn-primary btn-lg" type="button" :disabled="submitting" @click="review('approve')">
            <span v-if="submitting" class="spinner"></span>通过
          </button>
          <button class="btn btn-danger btn-lg" type="button" :disabled="submitting" @click="review('reject')">
            驳回
          </button>
        </div>
      </div>
      <div v-else class="card">
        <p class="muted" style="margin: 0">
          该题库当前不是审核中状态，无需再次处理。
          <RouterLink to="/admin/reviews">返回审核列表</RouterLink>
        </p>
      </div>
    </template>
  </div>
</template>
