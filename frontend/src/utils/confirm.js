import { ElMessageBox } from 'element-plus'
import 'element-plus/es/components/message-box/style/css'

/**
 * Show an Element Plus confirmation dialog and resolve to true only when the
 * user confirms. Cancelling or closing the dialog resolves to false so callers
 * can simply `if (!(await confirmAction(...))) return`.
 */
export async function confirmAction(
  message,
  { title = '请确认', confirmText = '确定', danger = false } = {}
) {
  try {
    await ElMessageBox.confirm(message, title, {
      type: 'warning',
      confirmButtonText: confirmText,
      cancelButtonText: '取消',
      confirmButtonClass: danger ? 'el-button--danger' : undefined,
      closeOnClickModal: false,
      distinguishCancelAndClose: true,
    })
    return true
  } catch {
    return false
  }
}
