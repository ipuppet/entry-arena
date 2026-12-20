<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from './stores/auth'
import { dismissToast, toasts } from './notify'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

const showChrome = computed(() => auth.isAuthenticated && !route.meta.public)

async function handleLogout() {
  await auth.logout()
  router.push({ name: 'login' })
}
</script>

<template>
  <div class="app-shell">
    <header v-if="showChrome" class="topbar">
      <div class="topbar-inner">
        <RouterLink class="brand" to="/">⌨️ 录入竞技场</RouterLink>
        <nav class="nav">
          <RouterLink to="/" exact-active-class="active">练习</RouterLink>
          <RouterLink to="/banks" active-class="active">题库</RouterLink>
          <RouterLink to="/competitions" active-class="active">比赛</RouterLink>
          <RouterLink to="/history" active-class="active">历史</RouterLink>
          <RouterLink to="/scoring" active-class="active">计分说明</RouterLink>
          <template v-if="auth.canReview">
            <RouterLink to="/admin/reviews" active-class="active">审核</RouterLink>
            <RouterLink to="/admin/sets" active-class="active">套题</RouterLink>
          </template>
          <template v-if="auth.isAdmin">
            <RouterLink to="/admin/users" active-class="active">用户</RouterLink>
            <RouterLink to="/admin/audit" active-class="active">日志</RouterLink>
          </template>
        </nav>
        <div class="user-menu">
          <RouterLink class="user-meta user-profile-link" to="/profile" title="个人中心">
            {{ auth.user?.nickname }}
            <small v-if="auth.isAdmin" class="role-badge">管理员</small>
            <small v-else-if="auth.isReviewer" class="role-badge">审核员</small>
          </RouterLink>
          <button class="btn btn-ghost btn-sm" type="button" @click="handleLogout">退出</button>
        </div>
      </div>
    </header>

    <main class="main">
      <RouterView />
    </main>

    <div class="toast-container" aria-live="polite">
      <div v-for="t in toasts" :key="t.id" class="toast" :class="`toast-${t.type}`" role="status">
        <span class="toast-message">{{ t.message }}</span>
        <button
          class="toast-close"
          type="button"
          aria-label="关闭消息"
          title="关闭消息"
          @click="dismissToast(t.id)"
        >
          ×
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.user-profile-link {
  border-radius: 6px;
  padding: 3px 6px;
  transition: color 0.12s ease, background 0.12s ease;
}

.user-profile-link:hover {
  color: var(--text);
  background: var(--surface-2);
  text-decoration: none;
}
</style>
