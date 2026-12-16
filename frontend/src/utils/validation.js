export const PASSWORD_MIN_LENGTH = 8
export const PASSWORD_MAX_LENGTH = 128

/**
 * Validate a new-password pair. Returns an error message, or '' when valid.
 * `current` is optional and only used by the change-password form.
 */
export function validateNewPassword(password, confirmPassword, { current = '' } = {}) {
  if (password.length < PASSWORD_MIN_LENGTH || password.length > PASSWORD_MAX_LENGTH) {
    return `新密码长度须为 ${PASSWORD_MIN_LENGTH}–${PASSWORD_MAX_LENGTH} 个字符`
  }
  if (password !== confirmPassword) return '两次输入的新密码不一致'
  if (current && password === current) return '新密码不能与当前密码相同'
  return ''
}
