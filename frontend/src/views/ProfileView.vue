<script setup>
import { computed, ref } from 'vue'
import { notify } from '../notify'
import { useAuthStore } from '../stores/auth'

const auth = useAuthStore()

const nickname = ref(auth.user?.nickname || '')
const branch = ref(auth.user?.branch || '')
const saving = ref(false)

const nicknameLength = computed(() => Array.from(nickname.value.trim()).length)
const branchLength = computed(() => Array.from(branch.value.trim()).length)

const validation = computed(() => {
  if (nicknameLength.value < 1) return '请填写昵称'
  if (nicknameLength.value > 32) return '昵称不能超过 32 个字符'
  if (branchLength.value < 1) return '请填写支行'
  if (branchLength.value > 64) return '支行不能超过 64 个字符'
  return ''
})

async function save() {
  if (saving.value) return
  if (validation.value) {
    notify(validation.value, 'error')
    return
  }
  saving.value = true
  try {
    await auth.updateProfile({
      nickname: nickname.value.trim(),
      branch: branch.value.trim(),
    })
    nickname.value = auth.user?.nickname || ''
    branch.value = auth.user?.branch || ''
    notify('个人资料已保存', 'success')
  } catch {
    // toast shown by interceptor
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div>
    <div class="page-header">
      <div>
        <h1>个人资料</h1>
        <p>修改你的昵称和支行信息；用户名用于登录，暂时不可修改。</p>
      </div>
    </div>

    <div class="card" style="max-width: 560px">
      <div class="form-row">
        <label class="form-label" for="profile-username">用户名</label>
        <input
          id="profile-username"
          class="input"
          type="text"
          :value="auth.user?.username || ''"
          disabled
          readonly
        />
        <div class="form-hint">用户名暂不支持修改。</div>
      </div>

      <div class="form-row">
        <label class="form-label" for="profile-nickname">昵称 *</label>
        <input
          id="profile-nickname"
          v-model="nickname"
          class="input"
          type="text"
          maxlength="32"
          placeholder="请输入昵称"
        />
        <div class="form-hint">{{ nicknameLength }} / 32</div>
      </div>

      <div class="form-row">
        <label class="form-label" for="profile-branch">支行 *</label>
        <input
          id="profile-branch"
          v-model="branch"
          class="input"
          type="text"
          maxlength="64"
          placeholder="请输入所属支行"
        />
        <div class="form-hint">{{ branchLength }} / 64</div>
      </div>

      <p v-if="validation" class="form-error">{{ validation }}</p>

      <div class="row-actions" style="margin-top: 16px">
        <button class="btn btn-primary" type="button" :disabled="saving || !!validation" @click="save">
          <span v-if="saving" class="spinner"></span>保存
        </button>
        <RouterLink class="btn btn-ghost" to="/">返回</RouterLink>
      </div>
    </div>
  </div>
</template>
