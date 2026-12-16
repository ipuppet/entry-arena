import pluginVue from 'eslint-plugin-vue'

/**
 * 浏览器全局对象白名单。项目没有 Node API，仅需要前端运行时。
 * 只列出源码实际用到的名字，避免悄悄放过拼错的全局变量。
 */
const browserGlobals = {
  window: 'readonly',
  document: 'readonly',
  localStorage: 'readonly',
  sessionStorage: 'readonly',
  navigator: 'readonly',
  location: 'readonly',
  history: 'readonly',
  fetch: 'readonly',
  setTimeout: 'readonly',
  clearTimeout: 'readonly',
  setInterval: 'readonly',
  clearInterval: 'readonly',
  requestAnimationFrame: 'readonly',
  cancelAnimationFrame: 'readonly',
  requestIdleCallback: 'readonly',
  cancelIdleCallback: 'readonly',
  console: 'readonly',
  performance: 'readonly',
  WebSocket: 'readonly',
  FormData: 'readonly',
  URL: 'readonly',
  URLSearchParams: 'readonly',
  Intl: 'readonly',
  crypto: 'readonly',
  structuredClone: 'readonly',
  Event: 'readonly',
  CustomEvent: 'readonly',
  KeyboardEvent: 'readonly',
  HTMLElement: 'readonly',
  Node: 'readonly',
  ResizeObserver: 'readonly',
  matchMedia: 'readonly',
  getComputedStyle: 'readonly',
  confirm: 'readonly',
  alert: 'readonly',
  prompt: 'readonly',
}

export default [
  { ignores: ['dist/**', 'node_modules/**'] },
  ...pluginVue.configs['flat/essential'],
  {
    files: ['src/**/*.js'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: browserGlobals,
    },
    rules: {
      'no-undef': 'error',
      'no-unused-vars': [
        'warn',
        { args: 'after-used', ignoreRestSiblings: true, caughtErrors: 'none' },
      ],
    },
  },
  {
    files: ['src/**/*.vue'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: browserGlobals,
    },
    rules: {
      // 构建阶段不会发现模板里写错/已改名的绑定，靠这条规则兜底。
      'vue/no-undef-properties': 'error',
      'no-unused-vars': [
        'warn',
        { args: 'after-used', ignoreRestSiblings: true, caughtErrors: 'none' },
      ],
    },
  },
]
