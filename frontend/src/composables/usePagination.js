import { ref } from 'vue'

/**
 * Server-side pagination state.
 *
 * `fetchPage(page)` must request one page, assign the rows to the caller's
 * state and return the API `pagination` object. API errors are already
 * surfaced by the axios interceptor, so they are swallowed here just like the
 * per-view loaders used to do.
 */
export function usePagination(fetchPage, { pageSize = 10, fallbackOnEmptyPage = false } = {}) {
  const loading = ref(true)
  const page = ref(1)
  const pagination = ref({ page: 1, page_size: pageSize, total: 0, pages: 0 })

  async function load() {
    loading.value = true
    try {
      let result = await fetchPage(page.value)
      // A deletion can empty the current last page; step back to the last page
      // that still has rows (previously only BanksView handled this).
      if (
        fallbackOnEmptyPage &&
        page.value > 1 &&
        result?.total > 0 &&
        result.pages < page.value
      ) {
        page.value = Math.max(1, result.pages)
        result = await fetchPage(page.value)
      }
      if (result) pagination.value = result
    } catch {
      // toast shown by interceptor
    } finally {
      loading.value = false
    }
  }

  function goPage(next) {
    if (next < 1 || next > pagination.value.pages || next === page.value) return
    page.value = next
    load()
  }

  function resetPage() {
    page.value = 1
  }

  return { loading, page, pagination, load, goPage, resetPage }
}
