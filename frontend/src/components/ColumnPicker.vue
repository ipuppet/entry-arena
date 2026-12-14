<script setup>
import { computed } from 'vue'

const props = defineProps({
  columns: { type: Array, default: () => [] },
  modelValue: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue'])

const selected = computed(() => new Set(props.modelValue))

function isSelected(key) {
  return selected.value.has(key)
}

function toggle(key) {
  const next = new Set(props.modelValue)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  // Keep the bank's column order regardless of click order.
  emit(
    'update:modelValue',
    props.columns.filter((col) => next.has(col.key)).map((col) => col.key)
  )
}

function selectAll() {
  emit(
    'update:modelValue',
    props.columns.map((col) => col.key)
  )
}

function clearAll() {
  emit('update:modelValue', [])
}
</script>

<template>
  <div class="column-picker">
    <div class="picker-toolbar">
      <div class="picker-tools">
        <button class="btn btn-sm" type="button" @click="selectAll">全选</button>
        <button class="btn btn-sm btn-ghost" type="button" :disabled="modelValue.length === 0" @click="clearAll">
          清空
        </button>
      </div>
      <span class="muted small">已选 {{ modelValue.length }} / {{ columns.length }} 列</span>
    </div>
    <div class="picker-grid">
      <label
        v-for="(col, index) in columns"
        :key="col.key"
        class="picker-item"
        :class="{ checked: isSelected(col.key) }"
      >
        <input type="checkbox" :checked="isSelected(col.key)" @change="toggle(col.key)" />
        <span class="picker-order">{{ index + 1 }}</span>
        <span class="picker-header">{{ col.header }}</span>
      </label>
    </div>
    <p v-if="modelValue.length === 0" class="form-error">至少选择 1 列</p>
  </div>
</template>

<style scoped>
.column-picker {
  margin: 12px 0;
}

.picker-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.picker-tools {
  display: flex;
  gap: 8px;
}

.picker-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 8px;
}

.picker-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 10px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: #fff;
  cursor: pointer;
  user-select: none;
  transition: border-color 0.12s, background 0.12s;
}

.picker-item:hover {
  border-color: #b8c4e6;
}

.picker-item.checked {
  border-color: #9fb2ef;
  background: var(--primary-soft);
}

.picker-item input {
  accent-color: var(--primary);
  cursor: pointer;
  margin: 0;
}

.picker-order {
  color: var(--text-muted);
  font-family: var(--mono);
  font-size: 0.78rem;
}

.picker-header {
  font-weight: 500;
  word-break: break-word;
}
</style>
