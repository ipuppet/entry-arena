<script setup>
import { formatDuration } from '../utils/format'
import { fieldResultClass, fieldResultText, isFieldInScope, isBlankValue } from '../utils/answers'

const props = defineProps({
  columns: { type: Array, default: () => [] },
  answers: { type: Array, default: () => [] },
  /** 'result' is the practice result page, 'detail' the history detail modal. */
  variant: { type: String, default: 'result' },
})

function resultClass(answer, index) {
  return fieldResultClass(answer, index, props.variant === 'detail' ? 'cell-empty' : '')
}
</script>

<template>
  <div class="table-wrap">
    <table class="table" :class="variant === 'detail' ? 'small-table' : 'answer-table'">
      <thead>
        <tr>
          <th>题号</th>
          <th v-for="col in columns" :key="`target-${col.key}`">目标{{ col.header }}</th>
          <th v-for="col in columns" :key="`input-${col.key}`">输入{{ col.header }}</th>
          <th class="text-right">用时</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="a in answers" :key="a.seq">
          <td class="num" :class="{ muted: variant === 'detail' }">{{ a.seq }}</td>
          <td
            v-for="(col, index) in columns"
            :key="`target-${a.seq}-${col.key}`"
            class="num"
            :class="{ 'detail-value': variant === 'detail' }"
          >
            {{ a.target_values?.[index] }}
          </td>
          <td
            v-for="(col, index) in columns"
            :key="`input-${a.seq}-${col.key}`"
            class="num"
            :class="[
              variant === 'result' ? 'result-input' : 'detail-value',
              resultClass(a, index),
            ]"
          >
            <template v-if="!a.answered && !isFieldInScope(a, index)">
              <span class="muted">—</span>
            </template>
            <template v-else>
              <span :class="variant === 'result' ? 'done-input' : 'cell-value'">
                {{ !isBlankValue(a.input_values?.[index]) ? a.input_values[index] : '（空）' }}
              </span>
              <small :class="variant === 'result' ? 'cell-points' : 'cell-result'">
                {{ fieldResultText(a, index) }}
              </small>
            </template>
          </td>
          <td class="num text-right">
            {{ a.elapsed_ms != null ? formatDuration(a.elapsed_ms) : '—' }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.answer-table {
  min-width: 1040px;
  font-size: 0.86rem;
}

.answer-table td {
  vertical-align: top;
}

.done-input {
  font-family: var(--mono);
  font-size: 0.86rem;
  letter-spacing: 0.01em;
  word-break: break-all;
}

.cell-points {
  display: block;
  margin-top: 2px;
  font-size: 0.72rem;
  font-weight: 500;
  color: var(--text-muted);
}

.result-input.cell-ok {
  background: #f4fbf7;
}

.result-input.cell-bad {
  background: #ffe4e4;
}

.result-input.cell-ok .done-input,
.result-input.cell-ok .cell-points {
  color: var(--success);
}

.result-input.cell-bad .done-input,
.result-input.cell-bad .cell-points {
  color: var(--danger);
}

.result-input.cell-bad .done-input {
  font-weight: 700;
}

.result-input.cell-ok .cell-points {
  font-weight: 700;
}

:deep(.small-table td),
:deep(.small-table th) {
  white-space: normal;
  vertical-align: top;
}

.detail-value {
  max-width: 220px;
  word-break: break-word;
}

.cell-value {
  display: inline-block;
}

.cell-result {
  display: block;
  margin-top: 2px;
  font-size: 0.72rem;
  color: var(--text-muted);
}

.cell-ok .cell-value,
.cell-ok .cell-result {
  color: var(--success);
}

.cell-bad .cell-value,
.cell-bad .cell-result {
  color: var(--danger);
  font-weight: 700;
}

.cell-empty .cell-result {
  color: var(--text-muted);
}
</style>
