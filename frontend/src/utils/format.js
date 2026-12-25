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

/** Format a one-decimal score without trailing zeros (14.1, 3, 0). */
export function formatScore(value) {
  const n = Number(value || 0)
  if (!Number.isFinite(n)) return '0'
  return String(Math.round(n * 10) / 10)
}

/** Format a 0–1 score factor (for example speed_factor) as a percentage. */
export function formatFactor(value) {
  const n = Number(value || 0)
  if (!Number.isFinite(n)) return '0.0%'
  return `${(Math.round(n * 1000) / 10).toFixed(1)}%`
}

export function columnsLabel(columns) {
  return (columns || []).map((c) => c.header).join(' / ')
}

const BANK_STATUS_LABELS = {
  ready: '已就绪',
  pending: '审核中',
  approved: '已通过',
  rejected: '已驳回',
}

const SESSION_STATUS_LABELS = {
  in_progress: '进行中',
  finished: '已完成',
  abandoned: '已放弃',
}

const COMPETITION_STATUS_LABELS = {
  draft: '草稿',
  open: '报名中',
  running: '比赛进行中',
  finished: '已结束',
}

const PARTICIPANT_STATUS_LABELS = {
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

export function bankStatusLabel(status) {
  return BANK_STATUS_LABELS[status] || status
}

export function sessionStatusLabel(status) {
  return SESSION_STATUS_LABELS[status] || status
}

// Competition-level settings override a participant's personal preference.
// The `value` strings double as the <option> values in the edit form, while
// the functions format the resolved boolean (or null = inherit) for display.
export const ERROR_HINT_OPTIONS = [
  { value: 'inherit', label: '跟随参赛者个人偏好（默认）' },
  { value: 'true', label: '提示错误项（覆盖个人设置）' },
  { value: 'false', label: '不提示错误项（覆盖个人设置）' },
]

export const ANSWER_REVISION_OPTIONS = [
  { value: 'inherit', label: '跟随参赛者个人偏好（默认）' },
  { value: 'true', label: '允许退回修改（覆盖个人设置）' },
  { value: 'false', label: '不允许退回修改（覆盖个人设置）' },
]

export function errorHintLabel(value) {
  if (value === null || value === undefined) return '跟随个人偏好'
  return value ? '提示错误项' : '不提示错误项'
}

export function answerRevisionLabel(value) {
  if (value === null || value === undefined) return '跟随个人偏好'
  return value ? '允许退回修改' : '不允许退回修改'
}

/** Format a number of seconds as "N 分钟" or "N 秒". */
export function formatCountdown(seconds) {
  const value = Math.max(0, Math.round(Number(seconds || 0)))
  if (value > 0 && value % 60 === 0) return `${value / 60} 分钟`
  return `${value} 秒`
}
