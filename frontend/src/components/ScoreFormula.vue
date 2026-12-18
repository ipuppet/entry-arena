<script setup>
import { formatFactor, formatScore } from '../utils/format'

defineProps({
  result: { type: Object, required: true },
})
</script>

<template>
  <div class="score-formula">
    <span class="muted">
      综合得分 = 100 × (1 − e<sup>−净加权速度 / 800</sup>)
    </span>
    <strong>
      100 × {{ formatFactor(result.speed_factor) }} ≈ {{ formatScore(result.raw_score) }}
    </strong>
    <span class="muted small">仅正确格计入净加权速度；错误、留空和未完成的格贡献 0。</span>
    <span v-if="result.competition && !result.thresholds_met" class="muted">
      （未达比赛阈值，最终得分记为 0）
    </span>
    <RouterLink class="score-guide-link" to="/scoring">计分说明 →</RouterLink>
  </div>
</template>
