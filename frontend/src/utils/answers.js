/** Field-level answer judgment helpers shared by the result page and history detail. */

export function isFieldScored(answer, index) {
  return !!answer.fields_scored?.[index]
}

export function isBlankValue(value) {
  return String(value ?? '').trim() === ''
}

export function fieldResultText(answer, index) {
  if (!isFieldScored(answer, index)) return '未完成'
  if (answer.fields_correct?.[index]) return '正确'
  return isBlankValue(answer.input_values?.[index]) ? '留空' : '错误'
}

/** `emptyClass` lets each view style unscored fields differently. */
export function fieldResultClass(answer, index, emptyClass = '') {
  if (!isFieldScored(answer, index)) return emptyClass
  return answer.fields_correct?.[index] ? 'cell-ok' : 'cell-bad'
}
