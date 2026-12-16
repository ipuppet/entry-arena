import { defineStore } from 'pinia'
import api from '../api/client'
import { notify } from '../notify'
import { countCharacters } from '../utils/format'

const STORAGE_PREFIX = 'entry-arena.practice.'
const CACHE_VERSION = 2
const SYNC_TIMEOUT_MS = 8000

// One in-flight sync pipeline per page. Requests are serialized so a checkpoint
// and the terminal finish can never race over the same chain sequence.
let syncPromise = null
let retryAt = 0
let retryDelay = 1000
let lastNotifiedMessage = ''

function storageKey(uuid) {
  return STORAGE_PREFIX + uuid
}

function readCache(uuid) {
  try {
    return JSON.parse(localStorage.getItem(storageKey(uuid)) || 'null')
  } catch {
    return null
  }
}

function removeCache(uuid) {
  try {
    localStorage.removeItem(storageKey(uuid))
  } catch {
    // Storage may be unavailable (private mode / quota); resume is best-effort.
  }
}

function normalizeQuestion(q) {
  return {
    seq: q.seq,
    values: Array.isArray(q.values) ? q.values.map((v) => v ?? '') : [],
  }
}

function normalizeColumns(columns) {
  return (columns || []).map((c) => ({ key: c.key, header: c.header }))
}

function normalizeEntry(a) {
  return {
    input_values: Array.isArray(a.input_values) ? a.input_values.map((v) => v ?? '') : [],
    fields_correct: Array.isArray(a.fields_correct) ? a.fields_correct.map(Boolean) : [],
    elapsedMs: a.elapsed_ms ?? null,
  }
}

function normalizeDraft(raw, questions, columns) {
  if (!raw || typeof raw !== 'object') return null
  const seq = Number(raw.seq)
  if (!questions.some((q) => q.seq === seq)) return null
  if (!Array.isArray(raw.input_values)) return null
  return {
    seq,
    input_values: Array.from({ length: columns.length }, (_, index) =>
      raw.input_values[index] == null ? '' : String(raw.input_values[index])
    ),
    activeField: Number.isInteger(raw.activeField) ? raw.activeField : 0,
  }
}

function validOutbox(raw) {
  return (
    raw &&
    typeof raw === 'object' &&
    Number.isInteger(raw.seq) &&
    raw.seq >= 1 &&
    typeof raw.prev_hash === 'string' &&
    raw.snapshot &&
    Array.isArray(raw.snapshot.entries)
  )
}

function defaultCheckpoint() {
  return { seq: 0, hash: '' }
}

/**
 * Current practice / competition-attempt state.
 *
 * Server receipt timing:
 * - POST shown records the authoritative timing origin when the server receives
 *   the client's "questions displayed" acknowledgement.
 * - POST checkpoints confirms typed progress segments; its ack carries the new
 *   chain head, which is required for the next segment/final submission.
 * - POST finish records the server receive time; that is the only scored end.
 *
 * The local clock below is display-only (monotonic performance.now anchored to
 * a server elapsed value). It keeps running while offline and freezes locally
 * after the last cell is committed, while the server keeps its own receive
 * clock. Typed progress is cached locally and synced automatically on recovery.
 */
export const usePracticeStore = defineStore('practice', {
  state: () => ({
    session: null,
    columns: [], // [{ key, header }]
    questions: [], // [{ seq, values: string[] }]
    entries: {}, // seq -> { input_values: string[], fields_correct: boolean[], elapsedMs }
    editingSeq: null, // previously answered row currently being edited
    draft: null, // { seq, input_values: string[], activeField } current row typed locally
    result: null, // finished session returned by the server
    loading: false,

    timingReady: false,
    clockBaseElapsedMs: 0,
    clockAnchorPerfMs: null,
    // Local display freeze only, never sent as official elapsed time. A non-null
    // value means the attempt is completed locally and the finish is pending.
    completedElapsedMs: null,
    finishPending: false,

    checkpoint: defaultCheckpoint(), // last server-acked chain head
    outbox: null, // pending checkpoint payload kept byte-for-byte for idempotent retry
    checkpointDirty: false,
    syncing: false,
    syncOffline: false,
    syncError: '',
  }),
  getters: {
    // Progress is measured in question rows.  The API's total_count/answered_count
    // are scoring cells, so derive the row total from the loaded question list.
    total: (state) => state.questions.length,
    answeredList(state) {
      return Object.entries(state.entries)
        .map(([seq, entry]) => ({ seq: Number(seq), ...entry }))
        .sort((a, b) => a.seq - b.seq)
    },
    answeredCount() {
      return this.answeredList.length
    },
    correctCount() {
      return this.answeredList.reduce(
        (sum, entry) => sum + (entry.fields_correct || []).filter(Boolean).length,
        0
      )
    },
    totalChars() {
      // Match server scoring: each answer cell can contribute at most the
      // characters of its target. Extra typed text never inflates live speed.
      return this.answeredList.reduce((sum, entry) => {
        const question = this.questions.find((q) => q.seq === entry.seq)
        const targets = question?.values || []
        return (
          sum +
          (entry.input_values || []).reduce(
            (cellSum, value, index) =>
              cellSum +
              Math.min(
                countCharacters(value),
                countCharacters(targets[index] ?? '')
              ),
            0
          )
        )
      }, 0)
    },
    currentSeq() {
      if (this.editingSeq !== null) return this.editingSeq
      const next = this.questions.find((q) => !(q.seq in this.entries))
      return next ? next.seq : null
    },
  },
  actions: {
    elapsedAt(perfNow = performance.now()) {
      if (this.result) return this.result.duration_ms
      if (this.completedElapsedMs !== null) return this.completedElapsedMs
      if (!this.timingReady || this.clockAnchorPerfMs === null) return 0
      return Math.max(
        0,
        Math.round(
          this.clockBaseElapsedMs + Math.max(0, perfNow - this.clockAnchorPerfMs)
        )
      )
    },
    _anchorClock(serverElapsedMs) {
      if (this.completedElapsedMs !== null) return
      const elapsed = Number.isFinite(serverElapsedMs)
        ? Math.max(0, Math.round(serverElapsedMs))
        : this.elapsedAt()
      this.clockBaseElapsedMs = elapsed
      this.clockAnchorPerfMs = performance.now()
    },
    _resetRetry() {
      retryAt = 0
      retryDelay = 1000
      lastNotifiedMessage = ''
    },
    _isCurrent(uuid) {
      return (
        this.session?.uuid === uuid &&
        this.session.status === 'in_progress' &&
        !this.result
      )
    },
    reset() {
      this.session = null
      this.columns = []
      this.questions = []
      this.entries = {}
      this.editingSeq = null
      this.draft = null
      this.result = null
      this.timingReady = false
      this.clockBaseElapsedMs = 0
      this.clockAnchorPerfMs = null
      this.completedElapsedMs = null
      this.finishPending = false
      this.checkpoint = defaultCheckpoint()
      this.outbox = null
      this.checkpointDirty = false
      this.syncing = false
      this.syncOffline = false
      this.syncError = ''
      this._resetRetry()
    },
    _cachePayload() {
      const { answers: _answers, ...sessionMeta } = this.session || {}
      return {
        version: CACHE_VERSION,
        session: sessionMeta,
        columns: this.columns,
        questions: this.questions,
        entries: this.entries,
        draft: this.draft,
        timingReady: this.timingReady,
        completedElapsedMs: this.completedElapsedMs,
        finishPending: this.finishPending,
        checkpoint: this.checkpoint,
        outbox: this.outbox,
        checkpointDirty: this.checkpointDirty,
        localElapsedMs: this.elapsedAt(),
        savedAtMs: Date.now(),
      }
    },
    persist() {
      if (!this.session || this.session.status !== 'in_progress') return
      try {
        localStorage.setItem(
          storageKey(this.session.uuid),
          JSON.stringify(this._cachePayload())
        )
      } catch {
        // Storage may be unavailable (private mode / quota); resume is best-effort.
      }
    },
    setSession(session, questions, columns) {
      this.session = session
      this.columns = normalizeColumns(columns || session?.columns)
      this.questions = (questions || []).map(normalizeQuestion)
      this.entries = {}
      this.editingSeq = null
      this.draft = null
      this.completedElapsedMs = null
      this.finishPending = false
      this.result = null
      this.timingReady = false
      this.clockBaseElapsedMs = 0
      this.clockAnchorPerfMs = null
      this.checkpoint = defaultCheckpoint()
      this.outbox = null
      this.checkpointDirty = false
      this.syncOffline = false
      this.syncError = ''
      this._resetRetry()
      this.persist()
    },
    async start(bankUuid, columnKeys) {
      const payload = { bank_uuid: bankUuid }
      if (Array.isArray(columnKeys)) payload.column_keys = columnKeys
      const { data } = await api.post('/practice/sessions', payload)
      this.setSession(data.session, data.questions, data.columns)
      return data.session.uuid
    },
    _restoreLocalFromServerCache(session, raw) {
      // Entries are always restored (including caches written before version 2).
      if (raw && raw.entries && typeof raw.entries === 'object') {
        for (const [seq, entry] of Object.entries(raw.entries)) {
          if (this.questions.some((q) => q.seq === Number(seq))) {
            this.entries[Number(seq)] = normalizeEntry(entry)
          }
        }
      }
      const v2 = raw && raw.version === CACHE_VERSION
      const rawDraft = v2 ? normalizeDraft(raw.draft, this.questions, this.columns) : null
      const rawCompleted = v2 && Number.isFinite(raw.completedElapsedMs)
        ? Math.max(0, Math.round(raw.completedElapsedMs))
        : null
      this.timingReady = Boolean(session.timing_started_at)
      this.completedElapsedMs = this.timingReady ? rawCompleted : null
      this.finishPending = Boolean(
        this.timingReady && this.completedElapsedMs !== null && raw.finishPending
      )
      this.draft = this.finishPending ? null : rawDraft
      if (this.timingReady) {
        if (this.completedElapsedMs === null) {
          this._anchorClock(session.server_elapsed_ms)
        }
      }
      const serverSeq = Number.isInteger(session.checkpoint_seq)
        ? session.checkpoint_seq
        : 0
      const serverHash = session.checkpoint_hash || ''
      this.checkpoint = { seq: serverSeq, hash: serverHash }
      const candidate = v2 && validOutbox(raw.outbox) ? raw.outbox : null
      // If the server already accepted the outbox payload but its ack was lost,
      // the outbox seq equals the server head. Resending it is idempotent and
      // returns the same receipt. If the server is one behind, it is still the
      // next segment as long as its prev_hash matches the server head.
      const keepOutbox =
        this.timingReady &&
        candidate &&
        ((serverSeq > 0 && candidate.seq === serverSeq) ||
          (candidate.seq === serverSeq + 1 && candidate.prev_hash === serverHash))
      this.outbox = keepOutbox ? candidate : null
      if (!this.outbox && !this.finishPending) {
        this.checkpointDirty =
          Boolean(v2 && raw.checkpointDirty) ||
          this.answeredCount > 0 ||
          this.draft !== null
      } else {
        this.checkpointDirty = this.outbox ? Boolean(v2 && raw.checkpointDirty) : false
      }
    },
    _restoreOfflineCache(uuid) {
      const raw = readCache(uuid)
      if (
        !raw ||
        !raw.session ||
        raw.session.uuid !== uuid ||
        raw.session.status !== 'in_progress' ||
        !Array.isArray(raw.questions) ||
        !Array.isArray(raw.columns)
      ) {
        return false
      }
      this.session = raw.session
      this.columns = normalizeColumns(raw.columns)
      this.questions = raw.questions.map(normalizeQuestion)
      this.entries = {}
      if (raw.entries && typeof raw.entries === 'object') {
        for (const [seq, entry] of Object.entries(raw.entries)) {
          if (this.questions.some((q) => q.seq === Number(seq))) {
            this.entries[Number(seq)] = normalizeEntry(entry)
          }
        }
      }
      this.editingSeq = null
      this.result = null
      this.editingSeq = null
      this.timingReady = Boolean(raw.timingReady)
      const rawCompleted = Number.isFinite(raw.completedElapsedMs)
        ? Math.max(0, Math.round(raw.completedElapsedMs))
        : null
      this.completedElapsedMs = this.timingReady ? rawCompleted : null
      this.finishPending = Boolean(
        this.timingReady && this.completedElapsedMs !== null && raw.finishPending
      )
      this.draft = this.finishPending
        ? null
        : normalizeDraft(raw.draft, this.questions, this.columns)
      this.checkpoint = {
        seq: Number.isInteger(raw.checkpoint?.seq) ? raw.checkpoint.seq : 0,
        hash: typeof raw.checkpoint?.hash === 'string' ? raw.checkpoint.hash : '',
      }
      this.outbox = raw.version === CACHE_VERSION && validOutbox(raw.outbox)
        ? raw.outbox
        : null
      this.checkpointDirty = Boolean(raw.checkpointDirty)
      if (this.timingReady) {
        if (this.completedElapsedMs === null) {
          // No server round trip while offline: continue from the cached local
          // estimate using the wall gap since the last save. Display only.
          const base = Number.isFinite(raw.localElapsedMs)
            ? Math.max(0, raw.localElapsedMs)
            : 0
          const gap = Math.max(0, Date.now() - (raw.savedAtMs || Date.now()))
          this.clockBaseElapsedMs = base + gap
          this.clockAnchorPerfMs = performance.now()
        }
      }
      this.syncOffline = true
      this.syncError = ''
      return true
    },
    async load(uuid) {
      this.loading = true
      let data
      try {
        const response = await api.get(`/practice/sessions/${uuid}`, {
          silent: true,
          timeout: SYNC_TIMEOUT_MS,
        })
        data = response.data
      } catch (error) {
        if (!error.response && this._restoreOfflineCache(uuid)) {
          // The cached attempt is usable immediately; the sync loop will
          // reconcile with the server as soon as the network returns.
          this.loading = false
          return this.session
        }
        if (!error.response || error.response.status >= 500) {
          this.syncOffline = true
          notify('网络异常，练习暂未加载；恢复后请重试', 'error')
        } else {
          notify(error.apiMessage || '练习加载失败', 'error')
        }
        this.loading = false
        throw error
      }
      try {
        const session = data.session
        this.session = session
        this.columns = normalizeColumns(session.columns)
        this.questions = (session.answers || []).map((a) =>
          normalizeQuestion({ seq: a.seq, values: a.target_values })
        )
        this.entries = {}
        this.editingSeq = null
        this.draft = null
        this.completedElapsedMs = null
        this.finishPending = false
        this.result = session.status === 'finished' ? session : null
        this.timingReady = false
        this.clockBaseElapsedMs = 0
        this.clockAnchorPerfMs = null
        this.checkpoint = defaultCheckpoint()
        this.outbox = null
        this.checkpointDirty = false
        this.syncOffline = false
        this.syncError = ''
        this._resetRetry()
        if (session.status === 'in_progress') {
          const raw = readCache(uuid)
          this._restoreLocalFromServerCache(session, raw)
          for (const a of session.answers || []) {
            if (a.answered && !(a.seq in this.entries)) {
              this.entries[a.seq] = normalizeEntry(a)
            }
          }
          this.persist()
        } else {
          removeCache(uuid)
        }
        return session
      } finally {
        this.loading = false
      }
    },
    _snapshot() {
      const entries = this.answeredList.map((entry) => ({
        seq: entry.seq,
        inputs: [...(entry.input_values || [])],
        elapsed_ms: entry.elapsedMs ?? null,
      }))
      let draft = null
      if (
        this.draft &&
        this.timingReady &&
        this.completedElapsedMs === null &&
        this.questions.some((q) => q.seq === this.draft.seq)
      ) {
        draft = {
          seq: this.draft.seq,
          inputs: [...(this.draft.input_values || [])],
        }
      }
      return { entries, draft }
    },
    _makeCheckpointPayload() {
      return {
        seq: this.checkpoint.seq + 1,
        prev_hash: this.checkpoint.hash,
        snapshot: this._snapshot(),
      }
    },
    _makeFinishPayload() {
      const answers = this.answeredList.map((entry) => ({
        seq: entry.seq,
        inputs: [...(entry.input_values || [])],
        elapsed_ms: entry.elapsedMs ?? null,
      }))
      return {
        answers,
        checkpoint: {
          seq: this.checkpoint.seq + 1,
          prev_hash: this.checkpoint.hash,
          // The completed attempt is itself the terminal confirmed segment.
          snapshot: { entries: answers.map((a) => ({ ...a })), draft: null },
        },
      }
    },
    _mergeSessionMeta(session) {
      if (!this.session) return
      const { answers: _answers, ...meta } = session || {}
      this.session = { ...this.session, ...meta }
    },
    _applyShown(session) {
      this._mergeSessionMeta(session)
      this.timingReady = Boolean(session.timing_started_at)
      if (this.timingReady) this._anchorClock(session.server_elapsed_ms)
    },
    _applyFinished(session) {
      const uuid = session.uuid
      this.session = session
      this.columns = normalizeColumns(session.columns)
      this.editingSeq = null
      this.draft = null
      this.completedElapsedMs = null
      this.finishPending = false
      this.outbox = null
      this.checkpointDirty = false
      this.result = session
      this.syncOffline = false
      this.syncError = ''
      this._resetRetry()
      removeCache(uuid)
    },
    _ackCheckpoint(ack) {
      this.checkpoint = { seq: ack.seq, hash: ack.hash }
      this.outbox = null
      if (this.session) {
        this.session = {
          ...this.session,
          checkpoint_seq: ack.seq,
          checkpoint_hash: ack.hash,
        }
      }
      if (this.completedElapsedMs === null && Number.isFinite(ack.server_elapsed_ms)) {
        this._anchorClock(ack.server_elapsed_ms)
      }
      this.persist()
    },
    setDraft(seq, values, activeField = 0) {
      if (
        !this.session ||
        this.session.status !== 'in_progress' ||
        this.result ||
        this.completedElapsedMs !== null
      ) {
        return
      }
      if (seq === null || !this.questions.some((q) => q.seq === seq)) {
        this.draft = null
      } else {
        this.draft = {
          seq,
          input_values: Array.from({ length: this.columns.length }, (_, index) =>
            values?.[index] == null ? '' : String(values[index])
          ),
          activeField: Number.isInteger(activeField) ? activeField : 0,
        }
      }
      this.checkpointDirty = true
      this.persist()
    },
    record(seq, values, elapsedMs) {
      // Once the attempt has been frozen/completed no answer may change, even
      // if a caller tries to record again.
      if (this.completedElapsedMs !== null) return
      const q = this.questions.find((item) => item.seq === seq)
      if (!q) return
      const inputValues = (values || []).map((v) => (v == null ? '' : String(v)))
      const fieldsCorrect = q.values.map((target, index) => target === inputValues[index])
      this.entries[seq] = {
        input_values: inputValues,
        fields_correct: fieldsCorrect,
        elapsedMs,
      }
      if (this.editingSeq === seq) this.editingSeq = null
      this.checkpointDirty = true
      this.persist()
    },
    markCompleted(elapsedMs) {
      if (this.completedElapsedMs !== null || this.result) return
      const value = Number.isFinite(elapsedMs) ? elapsedMs : this.elapsedAt()
      this.completedElapsedMs = Math.max(0, Math.round(value))
      this.finishPending = true
      // The terminal checkpoint is part of finish; no further progress
      // checkpoints are generated, but an already-sent outbox is retried first.
      this.draft = null
      this.checkpointDirty = false
      this.persist()
      this.syncNow()
    },
    beginEdit(seq) {
      // Editing is only allowed while the attempt is still in progress.
      if (this.completedElapsedMs !== null || this.result) return false
      if (!(seq in this.entries)) return false
      if (!this.questions.some((item) => item.seq === seq)) return false
      this.editingSeq = seq
      return true
    },
    cancelEdit() {
      this.editingSeq = null
    },
    async syncNow(force = false) {
      if (!this.session || this.session.status !== 'in_progress' || this.result) return null
      if (syncPromise) return syncPromise
      if (!force && Date.now() < retryAt) return null
      if (this.syncError) return null
      const hasWork =
        !this.timingReady ||
        Boolean(this.outbox) ||
        this.finishPending ||
        this.checkpointDirty
      if (!hasWork) return null
      const promise = this._runSync()
        .catch(() => {
          // All normal failures are handled inside _runSync; never let a
          // background retry become an unhandled rejection.
        })
        .finally(() => {
          this.syncing = false
          if (syncPromise === promise) syncPromise = null
        })
      syncPromise = promise
      this.syncing = true
      return promise
    },
    _scheduleRetry(error, uuid) {
      if (!this._isCurrent(uuid)) return
      if (!error.response) {
        this.syncOffline = true
      }
      retryAt = Date.now() + retryDelay
      retryDelay = Math.min(10000, Math.max(1000, retryDelay * 2))
      const message = error.apiMessage || ''
      if (message && message !== lastNotifiedMessage) {
        lastNotifiedMessage = message
        notify(message, 'error')
      }
      this.persist()
    },
    async _reconcile(error, uuid) {
      if (!this._isCurrent(uuid)) return
      if (
        error?.apiCode &&
        ['COMPETITION_FINISHED', 'SESSION_NOT_ACTIVE', 'FORBIDDEN'].includes(error.apiCode)
      ) {
        this.syncError = error.apiMessage || '本次答题已失效，无法继续提交'
        this.syncOffline = false
        this.persist()
        return
      }
      let data
      try {
        const response = await api.get(`/practice/sessions/${uuid}`, {
          silent: true,
          timeout: SYNC_TIMEOUT_MS,
        })
        data = response.data
      } catch (fetchError) {
        this._scheduleRetry(fetchError, uuid)
        return
      }
      if (!this._isCurrent(uuid)) return
      const server = data.session
      if (server.status === 'finished') {
        this._applyFinished(server)
        return
      }
      if (server.status !== 'in_progress') {
        this._mergeSessionMeta(server)
        this.syncError = error?.apiMessage || '本次答题已失效，无法继续提交'
        this.syncOffline = false
        this.persist()
        return
      }
      // An out-of-order/conflict response means our cached chain head or
      // pending payload is stale. Re-anchor to the server head and rebuild the
      // next snapshot from the locally preserved progress.
      this._mergeSessionMeta(server)
      this.checkpoint = {
        seq: Number.isInteger(server.checkpoint_seq) ? server.checkpoint_seq : 0,
        hash: server.checkpoint_hash || '',
      }
      this.outbox = null
      this.timingReady = Boolean(server.timing_started_at)
      if (this.timingReady && this.completedElapsedMs === null) {
        this._anchorClock(server.server_elapsed_ms)
      }
      this.checkpointDirty = !this.finishPending &&
        (this.answeredCount > 0 || this.draft !== null)
      this._resetRetry()
      retryAt = Date.now() + 250
      this.syncOffline = false
      this.syncError = ''
      this.persist()
    },
    async _onRequestError(error, uuid) {
      if (!this._isCurrent(uuid)) return
      if (error.response?.status === 409) {
        await this._reconcile(error, uuid)
        return
      }
      this._scheduleRetry(error, uuid)
    },
    async _runSync() {
      const uuid = this.session?.uuid
      if (!uuid) return
      let loops = 0
      while (loops < 8 && this._isCurrent(uuid)) {
        loops += 1
        if (!this.timingReady) {
          let data
          try {
            const response = await api.post(
              `/practice/sessions/${uuid}/shown`,
              {},
              { silent: true, timeout: SYNC_TIMEOUT_MS }
            )
            data = response.data
          } catch (error) {
            await this._onRequestError(error, uuid)
            return
          }
          if (!this._isCurrent(uuid)) return
          this._resetRetry()
          this.syncOffline = false
          this._applyShown(data.session)
          this.persist()
          continue
        }
        if (this.outbox) {
          const payload = this.outbox
          let data
          try {
            const response = await api.post(
              `/practice/sessions/${uuid}/checkpoints`,
              payload,
              { silent: true, timeout: SYNC_TIMEOUT_MS }
            )
            data = response.data
          } catch (error) {
            await this._onRequestError(error, uuid)
            return
          }
          if (!this._isCurrent(uuid)) return
          this._resetRetry()
          this.syncOffline = false
          this._ackCheckpoint(data.ack)
          continue
        }
        if (this.finishPending) {
          const payload = this._makeFinishPayload()
          let data
          try {
            const response = await api.post(
              `/practice/sessions/${uuid}/finish`,
              payload,
              { silent: true, timeout: SYNC_TIMEOUT_MS }
            )
            data = response.data
          } catch (error) {
            await this._onRequestError(error, uuid)
            return
          }
          if (!this._isCurrent(uuid)) return
          this._resetRetry()
          this.syncOffline = false
          this._applyFinished(data.session)
          return
        }
        if (this.checkpointDirty) {
          this.outbox = this._makeCheckpointPayload()
          this.checkpointDirty = false
          this.persist()
          continue
        }
        break
      }
    },
    async finish() {
      if (!this.session || this.session.status !== 'in_progress') return this.result
      await this.syncNow(true)
      return this.result
    },
    async cancel() {
      if (!this.session?.uuid) return
      const uuid = this.session.uuid
      await api.post(`/practice/sessions/${uuid}/cancel`)
      removeCache(uuid)
      this.reset()
    },
  },
})
