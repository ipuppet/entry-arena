/**
 * Human-readable scoring metadata shown on the scoring guide page.
 * Keep in sync with backend/app/services/scoring.py.
 */
export const WEIGHT_GROUPS = [
  { label: '数字、标点', units: 6 },
  { label: '小写字母', units: 7 },
  { label: '大写字母、符号', units: 9 },
  { label: '汉字等其他文字', units: 14 },
  { label: '其余字符', units: 7 },
]

export const ACCURACY_ANCHORS = [
  { accuracy: '≤50%', factor: '0' },
  { accuracy: '60%', factor: '6%' },
  { accuracy: '70%', factor: '22%' },
  { accuracy: '80%', factor: '45%' },
  { accuracy: '90%', factor: '70%' },
  { accuracy: '95%', factor: '85%' },
  { accuracy: '98%', factor: '95%' },
  { accuracy: '100%', factor: '100%' },
]
