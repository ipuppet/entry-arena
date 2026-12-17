<script setup>
import { computed } from 'vue'
import { formatAccuracy, formatDuration, formatFactor, formatScore } from '../utils/format'

const props = defineProps({
  result: { type: Object, required: true },
  /** Show the final score as the first card (used where no big score header exists). */
  includeScore: { type: Boolean, default: false },
})

const unfinishedCount = computed(() => {
  const total = Number(props.result.total_cells || 0)
  const answered = Number(props.result.counted_cells || 0)
  return Math.max(0, total - answered)
})
</script>

<template>
  <div class="stat-grid">
    <div v-if="includeScore" class="stat-card">
      <div class="label">得分（满分 100）</div>
      <div class="value">{{ formatScore(result.score) }}</div>
    </div>
    <div class="stat-card">
      <div class="label">正确率</div>
      <div class="value">{{ formatAccuracy(result.accuracy) }}</div>
      <div class="sub">准确系数 {{ formatFactor(result.accuracy_factor) }}</div>
    </div>
    <div class="stat-card">
      <div class="label">录入速度</div>
      <div class="value">{{ result.speed_cpm }} <small>字符/分</small></div>
      <div class="sub">加权速度 {{ formatScore(result.weighted_speed_cpm) }} 加权单位/分</div>
      <div class="sub">速度系数 {{ formatFactor(result.speed_factor) }}</div>
      <div
        v-if="result.speed_plausible === false && result.duration_ms > 0"
        class="sub"
        style="color: var(--danger)"
      >
        速度超出合理范围，本次速度系数按 0 计
      </div>
    </div>
    <div class="stat-card">
      <div class="label">用时</div>
      <div class="value">{{ formatDuration(result.duration_ms) }}</div>
    </div>
    <div class="stat-card">
      <div class="label">正确 / 错误或留空 / 未完成</div>
      <div class="value">
        {{ result.correct_cells }} / {{ result.wrong_cells }} / {{ unfinishedCount }}
      </div>
    </div>
  </div>
</template>
