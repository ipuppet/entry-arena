import { defineStore } from 'pinia'
import api from '../api/client'
import { countCharacters } from '../utils/format'

const STORAGE_PREFIX = 'entry-arena.practice.'

function storageKey(uuid) {
  return STORAGE_PREFIX + uuid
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

function countValues(values) {
  return (values || []).reduce((sum, value) => sum + countCharacters(value), 0)
}

/**
 * Current practice / competition-attempt state.
 *
 * Per-question progress is cached in localStorage so a refresh can resume an
 * in-progress session; the server remains the source of truth for scoring and
 * records. Sessions snapshot the selected column layout, so every question and
 * answer in the store is stored as an ordered value array matching `columns`.
 */
export const usePracticeStore = defineStore('practice', {
  state: () => ({
    session: null,
    columns: [], // [{ key, header }]
    questions: [], // [{ seq, values: string[] }]
    entries: {}, // seq -> { input_values: string[], fields_correct: boolean[], elapsedMs }
    editingSeq: null, // previously answered row currently being edited
    result: null, // finished session returned by the server
    loading: false,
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
      // characters of its target.  Extra typed text never inflates live speed.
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
    reset() {
      this.session = null
      this.columns = []
      this.questions = []
      this.entries = {}
      this.editingSeq = null
      this.result = null
    },
    persist() {
      if (!this.session || this.session.status !== 'in_progress') return
      try {
        localStorage.setItem(
          storageKey(this.session.uuid),
          JSON.stringify({ entries: this.entries, savedAt: Date.now() })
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
      this.result = null
      this.persist()
    },
    async start(bankUuid, columnKeys) {
      const payload = { bank_uuid: bankUuid }
      if (Array.isArray(columnKeys)) payload.column_keys = columnKeys
      const { data } = await api.post('/practice/sessions', payload)
      this.setSession(data.session, data.questions, data.columns)
      return data.session.uuid
    },
    async load(uuid) {
      this.loading = true
      try {
        const { data } = await api.get(`/practice/sessions/${uuid}`)
        const session = data.session
        this.session = session
        this.columns = normalizeColumns(session.columns)
        this.questions = (session.answers || []).map((a) =>
          normalizeQuestion({ seq: a.seq, values: a.target_values })
        )
        this.entries = {}
        this.editingSeq = null
        this.result = session.status === 'finished' ? session : null
        if (session.status === 'in_progress') {
          try {
            const raw = JSON.parse(localStorage.getItem(storageKey(uuid)) || 'null')
            if (raw && raw.entries) {
              for (const [seq, entry] of Object.entries(raw.entries)) {
                if (this.questions.some((q) => q.seq === Number(seq))) {
                  this.entries[Number(seq)] = normalizeEntry(entry)
                }
              }
            }
          } catch {
            // ignore corrupt local cache
          }
          for (const a of session.answers || []) {
            if (a.answered && !(a.seq in this.entries)) {
              this.entries[a.seq] = normalizeEntry(a)
            }
          }
        } else {
          try {
            localStorage.removeItem(storageKey(uuid))
          } catch {
            // ignore
          }
        }
        return session
      } finally {
        this.loading = false
      }
    },
    record(seq, values, elapsedMs) {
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
      this.persist()
    },
    beginEdit(seq) {
      if (!(seq in this.entries)) return false
      if (!this.questions.some((item) => item.seq === seq)) return false
      this.editingSeq = seq
      return true
    },
    cancelEdit() {
      this.editingSeq = null
    },
    async finish() {
      const answers = this.answeredList.map((e) => ({
        seq: e.seq,
        inputs: e.input_values,
        elapsed_ms: e.elapsedMs ?? null,
      }))
      const { data } = await api.post(`/practice/sessions/${this.session.uuid}/finish`, {
        answers,
      })
      this.session = data.session
      this.columns = normalizeColumns(data.session.columns)
      this.editingSeq = null
      this.result = data.session
      try {
        localStorage.removeItem(storageKey(this.session.uuid))
      } catch {
        // ignore
      }
      return data.session
    },
    async cancel() {
      if (!this.session?.uuid) return
      const uuid = this.session.uuid
      await api.post(`/practice/sessions/${uuid}/cancel`)
      try {
        localStorage.removeItem(storageKey(uuid))
      } catch {
        // ignore unavailable storage
      }
      this.reset()
    },
  },
})
