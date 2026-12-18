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
