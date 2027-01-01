// Live stream state for the Live page. While a capture is active, keeps its
// stream open, holds the newest profile snapshot, and reconnects with
// backoff if the connection drops before the capture ends. Every snapshot
// is a full profile, not a delta (docs/websocket-stream-contract.md), so a
// reconnect needs no catch-up request: the next snapshot replaces the old.

import { useEffect, useState } from 'react'
import { CLOSE_POLICY_VIOLATION } from './api'
import { api } from './captureState'
import { TERMINAL_STATUSES, type CaptureSummary, type ProfileNode, type StackKind } from './contracts'

export type ConnectionState = 'idle' | 'connecting' | 'live' | 'reconnecting' | 'closed'

export interface LiveFeed {
  state: ConnectionState
  sequence: number | null // of the last profile event
  receivedAtMs: number | null
  profile: ProfileNode | null
}

export const IDLE_FEED: LiveFeed = { state: 'idle', sequence: null, receivedAtMs: null, profile: null }

// Wait before reconnect attempt 1, 2, 3...; the last value repeats.
const RETRY_MS = [1000, 2000, 5000]

export function useLiveFeed(summary: CaptureSummary | null, view: StackKind): LiveFeed {
  const [feed, setFeed] = useState<LiveFeed>(IDLE_FEED)
  const id = summary?.capture_id
  const active = summary != null && !TERMINAL_STATUSES.has(summary.status)

  // Snapshots belong to one capture and one view.
  useEffect(() => setFeed(IDLE_FEED), [id, view])

  useEffect(() => {
    if (!id) return
    if (!active) {
      // Polling saw the end first, or the summary event did: keep the last snapshot.
      setFeed((f) => (f.state === 'idle' ? f : { ...f, state: 'closed' }))
      return
    }
    let stopped = false // set by cleanup or the summary event; no reconnect after it
    let attempt = 0
    let timer = 0
    let close: (() => void) | null = null

    const connect = () => {
      setFeed((f) => ({ ...f, state: attempt === 0 ? 'connecting' : 'reconnecting' }))
      close = api.openStream(id, view, {
        onOpen: () => {
          attempt = 0
          setFeed((f) => ({ ...f, state: 'live' }))
        },
        onEvent: (e) => {
          if (stopped || e.capture_id !== id) return
          if (e.type === 'profile') {
            setFeed({ state: 'live', sequence: e.sequence, receivedAtMs: Date.now(), profile: e.profile })
          } else {
            stopped = true
            setFeed((f) => ({ ...f, state: 'closed' }))
          }
        },
        onClose: (code) => {
          close = null
          if (stopped) return
          if (code === CLOSE_POLICY_VIOLATION) {
            stopped = true
            setFeed((f) => ({ ...f, state: 'closed' }))
            return
          }
          const wait = RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)]
          attempt += 1
          setFeed((f) => ({ ...f, state: 'reconnecting' }))
          timer = window.setTimeout(connect, wait)
        },
      })
    }
    connect()

    return () => {
      stopped = true
      clearTimeout(timer)
      close?.()
    }
  }, [id, view, active])

  return feed
}
