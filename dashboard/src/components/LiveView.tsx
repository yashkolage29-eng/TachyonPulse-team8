// Live page: the profile of the running capture, refreshed by the stream
// (WS /api/v1/captures/{id}/stream, every 2 s). Day 11 is the layout only:
// App passes IDLE_FEED until the mock feed (Day 12) and the WebSocket client
// (Day 13) fill LiveFeed in.

import { useMemo, useState } from 'react'
import { TERMINAL_STATUSES, type CaptureSummary, type ProfileNode } from '../contracts'
import { elapsedSeconds, fmtInt } from '../format'
import { Flamegraph } from './Flamegraph'

export type ConnectionState = 'idle' | 'connecting' | 'live' | 'reconnecting' | 'closed'

export interface LiveFeed {
  state: ConnectionState
  sequence: number | null // of the last profile event
  receivedAtMs: number | null
  profile: ProfileNode | null
}

export const IDLE_FEED: LiveFeed = { state: 'idle', sequence: null, receivedAtMs: null, profile: null }

const CONNECTION_TEXT: Record<ConnectionState, string> = {
  idle: 'Stream not connected',
  connecting: 'Connecting',
  live: 'Live',
  reconnecting: 'Reconnecting',
  closed: 'Stream closed',
}

const CONNECTION_CLASS: Record<ConnectionState, string> = {
  idle: 'status-muted',
  connecting: 'status-muted',
  live: 'status-live',
  reconnecting: 'status-bad',
  closed: 'status-muted',
}

const NO_BLOCKERS: ReadonlySet<string> = new Set()
const TOP_N = 5

interface SelfFrame {
  name: string
  self: number
  share: number
}

// Frames with the most self samples (samples where the frame is the leaf),
// summed over every place the frame appears in the tree.
function topSelf(root: ProfileNode, n: number): SelfFrame[] {
  const self = new Map<string, number>()
  const walk = (node: ProfileNode) => {
    const kids = node.children.reduce((sum, k) => sum + k.value, 0)
    if (node !== root && node.value > kids) self.set(node.name, (self.get(node.name) ?? 0) + node.value - kids)
    node.children.forEach(walk)
  }
  walk(root)
  return [...self]
    .sort((a, b) => b[1] - a[1])
    .slice(0, n)
    .map(([name, s]) => ({ name, self: s, share: root.value ? (100 * s) / root.value : 0 }))
}

interface Props {
  summary: CaptureSummary | null
  feed: LiveFeed
  nowMs: number
  onStop: () => void
  onShowResults: () => void
}

export function LiveView({ summary, feed, nowMs, onStop, onShowResults }: Props) {
  // Paused = a frozen snapshot is shown while new ones keep arriving.
  const [frozen, setFrozen] = useState<ProfileNode | null>(null)
  const paused = frozen !== null
  const shown = frozen ?? feed.profile
  const top = useMemo(() => (shown ? topSelf(shown, TOP_N) : []), [shown])

  if (!summary) {
    return (
      <div className="welcome">
        <h1>No capture running</h1>
        <p>Start a capture from Overview. Its flamegraph updates here every 2 seconds while it samples.</p>
      </div>
    )
  }

  const active = !TERMINAL_STATUSES.has(summary.status)
  const elapsed = elapsedSeconds(summary, nowMs)
  const age = feed.receivedAtMs == null ? null : Math.max(0, Math.round((nowMs - feed.receivedAtMs) / 1000))
  const stale = feed.state === 'reconnecting'

  return (
    <>
      <div className="page-head">
        <h1>Live profile</h1>
        <span className="mono muted">capture {summary.capture_id.slice(0, 8)} · PID {summary.config.pid}</span>
        <span className="spacer" />
        {active ? (
          <button className="btn btn-stop" onClick={onStop}>
            Stop
          </button>
        ) : (
          <button className="btn btn-primary" onClick={onShowResults}>
            Show results
          </button>
        )}
      </div>

      <div className="status-line" aria-live="polite">
        <span className={`status ${CONNECTION_CLASS[feed.state]}`}>
          <span className={feed.state === 'live' ? 'dot live' : 'dot'} />
          {CONNECTION_TEXT[feed.state]}
        </span>
        <span className="mono muted">{feed.sequence == null ? 'no snapshots yet' : `snapshot #${feed.sequence}`}</span>
        {age != null && <span className="mono muted">updated {age}s ago</span>}
        {!active && (
          <span className="warning">
            Capture {summary.status}.{shown ? ' Showing the last snapshot.' : ''}
          </span>
        )}
        <span className="spacer" />
        <button
          className="pill"
          aria-pressed={paused}
          disabled={!feed.profile}
          onClick={() => setFrozen(paused ? null : feed.profile)}
        >
          {paused ? 'Resume updates' : 'Pause updates'}
        </button>
      </div>

      <div className="live-grid">
        <section className={stale ? 'panel stale' : 'panel'} aria-label="Live flamegraph">
          {shown ? (
            <Flamegraph profile={shown} blockerLabels={NO_BLOCKERS} focus={null} />
          ) : (
            <p className="empty">
              {active
                ? 'Waiting for the first snapshot. The stream sends one every 2 seconds.'
                : 'No snapshot arrived for this capture. Its final profile is under Overview.'}
            </p>
          )}
        </section>

        <aside className="live-side">
          <div className="tile">
            <h2 className="tile-title">This capture</h2>
            <dl className="kv">
              <dt>Elapsed</dt>
              <dd className="mono">
                {elapsed == null ? '—' : `${elapsed.toFixed(0)} / ${summary.config.duration_s}s`}
              </dd>
              <dt>Samples</dt>
              <dd className="mono">{fmtInt(summary.sample_count)}</dd>
              <dt>Rate</dt>
              <dd className="mono">
                {summary.effective_sample_rate_hz == null
                  ? `${summary.config.sample_rate_hz} Hz req.`
                  : `${summary.effective_sample_rate_hz.toFixed(1)} Hz`}
              </dd>
              <dt>Dropped</dt>
              <dd className="mono">{summary.dropped_sample_count == null ? '—' : fmtInt(summary.dropped_sample_count)}</dd>
            </dl>
          </div>

          <div className="tile">
            <h2 className="tile-title">Top frames by self samples</h2>
            {top.length === 0 ? (
              <p className="muted side-empty">Appears with the first snapshot.</p>
            ) : (
              <ol className="side-list">
                {top.map((f) => (
                  <li key={f.name}>
                    <span className="mono side-name" title={f.name}>
                      {f.name}
                    </span>
                    <span className="mono">{f.share.toFixed(1)}%</span>
                    <span className="side-bar" aria-hidden="true">
                      <span style={{ width: `${f.share}%` }} />
                    </span>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </aside>
      </div>
    </>
  )
}
