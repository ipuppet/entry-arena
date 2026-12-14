export function formatDuration(ms) {
  const total = Math.max(0, Math.round((ms || 0) / 1000))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(s).padStart(2, '0')
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

export function formatDateTime(iso) {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function formatAccuracy(value) {
  const n = Number(value || 0)
  return `${(n * 100).toFixed(1)}%`
}

/** Unicode characters in a value, ignoring all Unicode whitespace (matches backend). */
export function countCharacters(value) {
  return Array.from(String(value ?? '').replace(/\s/g, '')).length
}

/**
 * Relative weight units per character, mirrored from
 * backend/app/services/scoring.py.  Ten units equal one point, so the ratios
 * between character types stay the same while scores stay small.
 */
export function characterWeightUnits(char) {
  if (!char || /\s/u.test(char)) return 0
  if (/\p{Nd}/u.test(char)) return 6
  if (/\p{Ll}/u.test(char)) return 7
  if (/\p{Lu}/u.test(char)) return 9
  if (/\p{L}/u.test(char)) return 14
  if (/\p{P}/u.test(char)) return 6
  if (/\p{S}/u.test(char)) return 9
  return 7
}

const SCORE_UNIT = 10

/** Format a one-decimal score without trailing zeros (2.8, 3, 0). */
export function formatScore(value) {
  const n = Number(value || 0)
  if (!Number.isFinite(n)) return '0'
  return String(Math.round(n * 10) / 10)
}

/** Points earned by a fully correct cell (weighted units / 10). */
export function cellPoints(value) {
  const units = Array.from(String(value ?? '')).reduce(
    (sum, char) => sum + characterWeightUnits(char),
    0
  )
  return Math.round((units / SCORE_UNIT) * 10) / 10
}

export function columnsText(columns) {
  return (columns || []).map((c) => c.header).join(' / ')
}

export const STATUS_LABELS = {
  draft: '草稿',
  pending: '待审核',
  approved: '已通过',
  rejected: '已驳回',
  in_progress: '进行中',
  finished: '已完成',
  abandoned: '已放弃',
  open: '报名中',
  running: '比赛进行中',
  joined: '已加入',
}

export const COMPETITION_STATUS_LABELS = {
  draft: '草稿',
  open: '报名中',
  running: '比赛进行中',
  finished: '已结束',
}

export const PARTICIPANT_STATUS_LABELS = {
  joined: '已加入',
  in_progress: '答题中',
  finished: '已完成',
  abandoned: '未完成',
}

export function competitionStatusLabel(status) {
  return COMPETITION_STATUS_LABELS[status] || status
}

export function participantStatusLabel(status) {
  return PARTICIPANT_STATUS_LABELS[status] || status
}

export function statusLabel(status) {
  return STATUS_LABELS[status] || status
}

export const BANK_STATUS_OPTIONS = [
  { value: 'draft', label: '草稿' },
  { value: 'pending', label: '待审核' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
]
