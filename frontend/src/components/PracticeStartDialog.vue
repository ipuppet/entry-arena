<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import ColumnPicker from './ColumnPicker.vue'
import { usePracticeStore } from '../stores/practice'

const props = defineProps({
  bank: { type: Object, required: true },
})
const emit = defineEmits(['close'])

const router = useRouter()
const practice = usePracticeStore()

const selectedKeys = ref((props.bank.columns || []).map((col) => col.key))
const starting = ref(false)

function close() {
  if (starting.value) return
  emit('close')
}

async function startPractice() {
  if (selectedKeys.value.length === 0 || starting.value) return
  starting.value = true
  try {
    const sessionUuid = await practice.start(props.bank.uuid, selectedKeys.value)
    emit('close')
    router.push({ name: 'practice-session', params: { sessionUuid } })
  } catch {
    // toast shown by interceptor
  } finally {
    starting.value = false
  }
}
</script>

<template>
  <div class="modal-backdrop" @click.self="close">
    <div
      class="modal"
      style="max-width: 620px"
      role="dialog"
      aria-modal="true"
      aria-labelledby="practice-column-title"
    >
      <div class="modal-header">
        <div>
          <h2 id="practice-column-title">选择练习列</h2>
          <p class="muted small">{{ bank.name }} · 默认全选，可取消不需要的列</p>
        </div>
        <button class="modal-close" type="button" aria-label="关闭" :disabled="starting" @click="close">
          ×
        </button>
      </div>
      <ColumnPicker :columns="bank.columns" v-model="selectedKeys" />
      <p class="muted small">本次练习只显示并判定勾选的列；完成后的记录会保留本次使用的列快照。</p>
      <div class="row-actions" style="margin-top: 14px">
        <button
          class="btn btn-primary"
          type="button"
          :disabled="!selectedKeys.length || starting"
          @click="startPractice"
        >
          <span v-if="starting" class="spinner"></span>开始练习
        </button>
        <button class="btn btn-ghost" type="button" :disabled="starting" @click="close">取消</button>
      </div>
    </div>
  </div>
</template>
