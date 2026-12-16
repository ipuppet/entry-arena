<script setup>
defineProps({
  page: { type: Number, required: true },
  pages: { type: Number, required: true },
  total: { type: Number, required: true },
  /** Unit shown after the total, e.g. 条 / 场 / 个 / 位用户. */
  unit: { type: String, default: '条' },
})
defineEmits(['change'])
</script>

<template>
  <div v-if="pages > 1" class="pagination">
    <button
      class="btn btn-sm"
      type="button"
      :disabled="page <= 1"
      @click="$emit('change', page - 1)"
    >
      上一页
    </button>
    <span>第 {{ page }} / {{ pages }} 页，共 {{ total }} {{ unit }}</span>
    <button
      class="btn btn-sm"
      type="button"
      :disabled="page >= pages"
      @click="$emit('change', page + 1)"
    >
      下一页
    </button>
  </div>
</template>
