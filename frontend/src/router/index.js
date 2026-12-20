import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { notify } from '../notify'

const routes = [
  {
    path: '/login',
    name: 'login',
    component: () => import('../views/LoginView.vue'),
    meta: { public: true, guest: true },
  },
  {
    path: '/register',
    name: 'register',
    component: () => import('../views/RegisterView.vue'),
    meta: { public: true, guest: true },
  },
  {
    path: '/',
    name: 'home',
    component: () => import('../views/HomeView.vue'),
  },
  {
    path: '/practice/:sessionUuid',
    name: 'practice-session',
    component: () => import('../views/PracticeView.vue'),
  },
  {
    path: '/banks',
    name: 'banks',
    component: () => import('../views/BanksView.vue'),
  },
  {
    path: '/banks/new',
    name: 'bank-new',
    component: () => import('../views/BankFormView.vue'),
  },
  {
    path: '/banks/:uuid/edit',
    name: 'bank-edit',
    component: () => import('../views/BankFormView.vue'),
  },
  {
    path: '/profile',
    name: 'profile',
    component: () => import('../views/ProfileView.vue'),
  },
  {
    path: '/history',
    name: 'history',
    component: () => import('../views/HistoryView.vue'),
  },
  {
    path: '/scoring',
    name: 'scoring',
    component: () => import('../views/ScoringGuideView.vue'),
  },
  {
    path: '/competitions',
    name: 'competitions',
    component: () => import('../views/CompetitionsView.vue'),
  },
  {
    path: '/competitions/new',
    name: 'competition-new',
    component: () => import('../views/CompetitionFormView.vue'),
  },
  {
    path: '/competitions/:uuid',
    name: 'competition-detail',
    component: () => import('../views/CompetitionDetailView.vue'),
  },
  {
    path: '/competitions/:uuid/edit',
    name: 'competition-edit',
    component: () => import('../views/CompetitionFormView.vue'),
  },
  {
    path: '/admin/reviews',
    name: 'admin-reviews',
    component: () => import('../views/admin/AdminReviewsView.vue'),
    meta: { reviewer: true },
  },
  {
    path: '/admin/reviews/:uuid',
    name: 'admin-review-detail',
    component: () => import('../views/admin/AdminReviewDetailView.vue'),
    meta: { reviewer: true },
  },
  {
    path: '/admin/users',
    name: 'admin-users',
    component: () => import('../views/admin/AdminUsersView.vue'),
    meta: { admin: true },
  },
  {
    path: '/admin/sets',
    name: 'admin-competition-sets',
    component: () => import('../views/admin/AdminSetsView.vue'),
    meta: { reviewer: true },
  },
  {
    path: '/admin/audit',
    name: 'admin-audit',
    component: () => import('../views/admin/AdminAuditView.vue'),
    meta: { admin: true },
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  await auth.ensureLoaded()
  if (to.meta.public) {
    if (to.meta.guest && auth.isAuthenticated) return { name: 'home' }
    return true
  }
  if (!auth.isAuthenticated) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.meta.admin && !auth.isAdmin) {
    notify('需要管理员权限', 'error')
    return { name: 'home' }
  }
  if (to.meta.reviewer && !auth.canReview) {
    notify('需要审核员或管理员权限', 'error')
    return { name: 'home' }
  }
  return true
})

export default router
