import { ElMessageBox } from 'element-plus'
import 'element-plus/es/components/message-box/style/css'

/**
 * Show an Element Plus confirmation dialog and resolve to true only when the
 * user confirms. Cancelling or closing the dialog resolves to false so callers
 * can simply `if (!(await confirmAction(...))) return`.
 */
export async function confirmAction(
  message,
  { title = '请确认', confirmText = '确定', cancelText = '取消', type = 'warning', danger = false } = {}
) {
  try {
    await ElMessageBox.confirm(message, title, {
      type,
      confirmButtonText: confirmText,
      cancelButtonText: cancelText,
      confirmButtonClass: danger ? 'el-button--danger' : undefined,
      closeOnClickModal: false,
      distinguishCancelAndClose: true,
    })
    return true
  } catch {
    return false
  }
}
