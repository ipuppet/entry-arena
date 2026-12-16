<script setup>
import {
  columnsLabel,
  formatAccuracy,
  formatDateTime,
  formatDuration,
  formatScore,
  sessionStatusLabel,
} from '../utils/format'

defineProps({
  sessions: { type: Array, default: () => [] },
  /** Compact mode is used by the home page's "recent practice" card. */
  compact: { type: Boolean, default: false },
})
const emit = defineEmits(['open'])
</script>

<template>
  <div class="table-wrap">
    <table class="table">
      <thead>
        <tr>
          <th>开始时间</th>
          <th>题库</th>
          <th>状态</th>
          <th class="text-right">得分</th>
          <th class="text-right">正确率</th>
          <th v-if="!compact" class="text-right">速度(字符/分)</th>
          <th v-if="!compact" class="text-right">正确 / 计分项 / 总项数</th>
          <th class="text-right">用时</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="s in sessions" :key="s.uuid">
          <td class="num small">{{ formatDateTime(s.started_at) }}</td>
          <td>
            {{ s.bank_name }}
            <div v-if="!compact && s.columns?.length" class="muted small">
              列：{{ columnsLabel(s.columns) }}
            </div>
            <div v-if="s.competition" class="muted small">比赛：{{ s.competition.title }}</div>
          </td>
          <td><span class="tag" :class="`tag-${s.status}`">{{ sessionStatusLabel(s.status) }}</span></td>
          <td class="num text-right">
            {{ s.status === 'finished' ? formatScore(s.score) : '—' }}
            <div
              v-if="s.status === 'finished' && s.competition && !s.thresholds_met"
              class="muted small"
            >
              未达阈值
            </div>
          </td>
          <td class="num text-right">
            {{ s.status === 'finished' ? formatAccuracy(s.accuracy) : '—' }}
          </td>
          <td v-if="!compact" class="num text-right">
            {{ s.status === 'finished' ? s.speed_cpm : '—' }}
          </td>
          <td v-if="!compact" class="num text-right">
            {{ s.correct_cells }} / {{ s.counted_cells }} / {{ s.total_cells }}
          </td>
          <td class="num text-right">
            {{ s.status === 'finished' ? formatDuration(s.duration_ms) : '—' }}
          </td>
          <td class="text-right">
            <RouterLink
              v-if="s.status === 'in_progress'"
              :to="{ name: 'practice-session', params: { sessionUuid: s.uuid } }"
              class="btn btn-sm btn-primary"
            >
              {{ s.competition ? '继续答题' : '继续练习' }}
            </RouterLink>
            <RouterLink
              v-else-if="compact"
              :to="{ name: 'history', query: { open: s.uuid } }"
              class="small"
            >
              详情
            </RouterLink>
            <button
              v-else
              class="btn btn-sm"
              type="button"
              style="margin-left: 6px"
              @click="emit('open', s.uuid)"
            >
              详情
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
