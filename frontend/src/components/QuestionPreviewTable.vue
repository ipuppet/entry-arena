<script setup>
defineProps({
  columns: { type: Array, default: () => [] },
  questions: { type: Array, default: () => [] },
})
</script>

<template>
  <table class="table question-preview-table">
    <thead>
      <tr>
        <th style="width: 60px">题号</th>
        <th v-for="col in columns" :key="col.key">{{ col.header }}</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="q in questions" :key="q.seq">
        <td class="num muted">{{ q.seq }}</td>
        <td
          v-for="(col, index) in columns"
          :key="`${q.seq}-${col.key}`"
          class="preview-value"
        >
          {{ q.values?.[index] }}
        </td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped>
.preview-value {
  font-family: var(--mono);
  font-size: 0.86rem;
  word-break: break-word;
  max-width: 320px;
}
</style>
