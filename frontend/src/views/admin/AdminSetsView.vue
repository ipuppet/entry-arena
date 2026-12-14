<script setup>
import { onMounted, ref } from 'vue'
import api from '../../api/client'
import { notify } from '../../notify'
import { formatDateTime } from '../../utils/format'

const PAGE_SIZE = 15
const loading = ref(true)
const items = ref([])
const pagination = ref({ page: 1, page_size: PAGE_SIZE, total: 0, pages: 0 })
const page = ref(1)
const busyUuid = ref('')

async function load() {
  loading.value = true
  try {
    const { data } = await api.get('/admin/banks', {
      params: { status: 'approved', page: page.value, page_size: PAGE_SIZE },
    })
    items.value = data.items
    pagination.value = data.pagination
  } catch {
    // toast shown by interceptor
  } finally {
    loading.value = false
  }
}

function goPage(next) {
  if (next < 1 || next > pagination.value.pages || next === page.value) return
  page.value = next
  load()
}

async function toggleSet(bank) {
  if (busyUuid.value) return
  const next = !bank.is_competition_set
  if (next && bank.visibility !== 'public') {
    notify('只有公开且已通过审核的题库才能设为比赛套题', 'error')
    return
  }
  if (next && bank.question_count === 0) {
    notify('空题库不能设为比赛套题', 'error')
    return
  }
  busyUuid.value = bank.uuid
  try {
    const { data } = await api.patch(`/admin/banks/${bank.uuid}/competition-set`, {
      is_competition_set: next,
    })
    const index = items.value.findIndex((b) => b.uuid === bank.uuid)
    if (index !== -1) items.value[index] = data.bank
    notify(next ? '已设为比赛套题' : '已取消比赛套题', 'success')
  } catch {
    // toast shown by interceptor
  } finally {
    busyUuid.value = ''
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>比赛套题管理</h1>
        <p>
          管理员可以把「已通过且公开」的题库指定为比赛套题。创建比赛时，创建者只能从这些套题中选择题目。
        </p>
      </div>
      <div class="actions">
        <RouterLink class="btn" to="/admin/reviews">去审核题库</RouterLink>
      </div>
    </div>

    <div class="card">
      <div v-if="loading" class="loading-block"><span class="spinner"></span>加载中…</div>
      <div v-else-if="items.length === 0" class="empty">暂无已通过审核的题库。</div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>题库</th>
              <th>创建者</th>
              <th>可见性</th>
              <th class="text-right">题数</th>
              <th>更新时间</th>
              <th>比赛套题</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="bank in items" :key="bank.uuid">
              <td>
                <strong>{{ bank.name }}</strong>
                <div v-if="bank.description" class="muted small">{{ bank.description }}</div>
              </td>
              <td>
                {{ bank.owner?.nickname }}
                <div class="muted small">{{ bank.owner?.username }} · {{ bank.owner?.branch }}</div>
              </td>
              <td>
                <span class="tag" :class="bank.visibility === 'public' ? 'tag-approved' : 'tag-private'">
                  {{ bank.visibility === 'public' ? '公开' : '私有' }}
                </span>
              </td>
              <td class="num text-right">{{ bank.question_count }}</td>
              <td class="num small muted">{{ formatDateTime(bank.updated_at) }}</td>
              <td>
                <span v-if="bank.is_competition_set" class="tag tag-joined">已指定</span>
                <span v-else class="muted small">未指定</span>
              </td>
              <td class="text-right">
                <button
                  class="btn btn-sm"
                  style="white-space: nowrap"
                  :class="bank.is_competition_set ? '' : 'btn-primary'"
                  type="button"
                  :disabled="busyUuid === bank.uuid || (!bank.is_competition_set && bank.visibility !== 'public')"
                  :title="bank.visibility !== 'public' ? '只有公开题库可以设为比赛套题' : ''"
                  @click="toggleSet(bank)"
                >
                  <span v-if="busyUuid === bank.uuid" class="spinner"></span>
                  {{ bank.is_competition_set ? '取消指定' : '设为比赛套题' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="pagination.pages > 1" class="pagination">
        <button class="btn btn-sm" type="button" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
        <span>第 {{ page }} / {{ pagination.pages }} 页，共 {{ pagination.total }} 个</span>
        <button class="btn btn-sm" type="button" :disabled="page >= pagination.pages" @click="goPage(page + 1)">下一页</button>
      </div>
    </div>
  </div>
</template>
