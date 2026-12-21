// Capture lifecycle for the UI: start, stop, poll every 1 s while active,
// fetch profile and findings once terminal, cancel everything on unmount.
// Keeps a session-only history list: API v1 has no "list captures" route.

import { useCallback, useEffect, useState } from 'react'
import { ApiError, httpApi, isAbort, toApiError, type Api } from './api'
import { mockApi } from './mock'
import {
  TERMINAL_STATUSES,
  type BlockerFinding,
  type CaptureConfig,
  type CaptureSummary,
  type ProfileNode,
  type StackKind,
} from './contracts'

export const api: Api = import.meta.env.VITE_MOCK === '1' ? mockApi : httpApi

const POLL_MS = 1000
const HISTORY_LIMIT = 10

export interface CaptureState {
  summary: CaptureSummary | null
  profile: ProfileNode | null
  findings: BlockerFinding[] | null
  error: ApiError | null
  starting: boolean
  view: StackKind
  history: CaptureSummary[]
  start: (config: CaptureConfig) => Promise<void>
  stop: () => Promise<void>
  setView: (view: StackKind) => void
  dismissError: () => void
}

export function useCapture(): CaptureState {
  const [summary, setSummary] = useState<CaptureSummary | null>(null)
  const [profile, setProfile] = useState<ProfileNode | null>(null)
  const [findings, setFindings] = useState<BlockerFinding[] | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [starting, setStarting] = useState(false)
  const [view, setView] = useState<StackKind>('thread')
  const [history, setHistory] = useState<CaptureSummary[]>([])

  const id = summary?.capture_id
  const status = summary?.status
  const terminal = status !== undefined && TERMINAL_STATUSES.has(status)
  const hasProfile = status === 'completed' || status === 'cancelled'

  // Poll while the capture is active. setTimeout chain, so a slow response
  // never overlaps the next request.
  useEffect(() => {
    if (!id || terminal) return
    const ctrl = new AbortController()
    let timer = 0
    const tick = async () => {
      try {
        setSummary(await api.getCapture(id, ctrl.signal))
      } catch (e) {
        if (isAbort(e)) return
        const err = toApiError(e)
        setError(err)
        if (!err.retryable) return // e.g. CAPTURE_NOT_FOUND: stop polling
      }
      timer = window.setTimeout(tick, POLL_MS)
    }
    timer = window.setTimeout(tick, POLL_MS)
    return () => {
      ctrl.abort()
      clearTimeout(timer)
    }
  }, [id, terminal])

  // Profile: fetched when terminal, and again when the view changes.
  useEffect(() => {
    setProfile(null)
    if (!id || !hasProfile) return
    const ctrl = new AbortController()
    api
      .getProfile(id, view, ctrl.signal)
      .then(setProfile)
      .catch((e) => {
        if (!isAbort(e)) setError(toApiError(e))
      })
    return () => ctrl.abort()
  }, [id, hasProfile, view])

  useEffect(() => {
    setFindings(null)
    if (!id || !hasProfile) return
    const ctrl = new AbortController()
    api
      .getFindings(id, ctrl.signal)
      .then(setFindings)
      .catch((e) => {
        if (!isAbort(e)) setError(toApiError(e))
      })
    return () => ctrl.abort()
  }, [id, hasProfile])

  // Session history: newest first, one row per capture.
  useEffect(() => {
    if (!summary) return
    setHistory((h) =>
      [summary, ...h.filter((x) => x.capture_id !== summary.capture_id)].slice(0, HISTORY_LIMIT),
    )
  }, [summary])

  // A backend without async stacks cannot serve the task view.
  useEffect(() => {
    if (summary?.capabilities && !summary.capabilities.async_stacks) setView('thread')
  }, [summary?.capabilities])

  const start = useCallback(async (config: CaptureConfig) => {
    setStarting(true)
    setError(null)
    try {
      setSummary(await api.startCapture(config))
    } catch (e) {
      setError(toApiError(e))
    } finally {
      setStarting(false)
    }
  }, [])

  const stop = useCallback(async () => {
    if (!id) return
    try {
      setSummary(await api.stopCapture(id))
    } catch (e) {
      setError(toApiError(e))
    }
  }, [id])

  const dismissError = useCallback(() => setError(null), [])

  return { summary, profile, findings, error, starting, view, history, start, stop, setView, dismissError }
}
