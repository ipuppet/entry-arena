/** Field-level answer judgment helpers shared by the result page and history detail. */

export function isFieldInScope(answer, index) {
  return !!answer.fields_in_scope?.[index]
}

export function isBlankValue(value) {
  return String(value ?? '').trim() === ''
}

export function fieldResultText(answer, index) {
  if (!isFieldInScope(answer, index)) return '未完成'
  if (answer.fields_correct?.[index]) return '正确'
  return isBlankValue(answer.input_values?.[index]) ? '留空' : '错误'
}

/** `emptyClass` lets each view style unscored fields differently. */
export function fieldResultClass(answer, index, emptyClass = '') {
  if (!isFieldInScope(answer, index)) return emptyClass
  return answer.fields_correct?.[index] ? 'cell-ok' : 'cell-bad'
}
