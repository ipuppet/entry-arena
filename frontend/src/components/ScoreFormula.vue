<script setup>
import { formatFactor, formatScore } from '../utils/format'

defineProps({
  result: { type: Object, required: true },
})
</script>

<template>
  <div class="score-formula">
    <span class="muted">综合得分 = 100 × 速度系数 × 准确系数</span>
    <strong>
      100 × {{ formatFactor(result.speed_factor) }} × {{ formatFactor(result.accuracy_factor) }}
      ≈ {{ formatScore(result.raw_score) }}
    </strong>
    <span v-if="result.competition && !result.thresholds_met" class="muted">
      （未达比赛阈值，最终得分记为 0）
    </span>
    <RouterLink class="score-guide-link" to="/scoring">计分说明 →</RouterLink>
  </div>
</template>
