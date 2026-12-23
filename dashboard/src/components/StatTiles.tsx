import type { ReactNode } from 'react'
import type { BlockerFinding, CaptureSummary } from '../contracts'
import { elapsedSeconds, fmtInt, nsToMs } from '../format'
import { useCountUp } from '../useCountUp'

interface Props {
  summary: CaptureSummary
  findings: BlockerFinding[] | null
  nowMs: number
}

// Bars of each finding's observed span, in time order, against the threshold.
function StallChart({ findings, thresholdMs }: { findings: BlockerFinding[]; thresholdMs: number }) {
  const sorted = [...findings].sort((a, b) => a.first_seen_ns - b.first_seen_ns)
  const max = Math.max(thresholdMs * 1.5, ...sorted.map((f) => nsToMs(f.observed_span_ns)))
  const H = 70
  const y = (ms: number) => H - (ms / max) * (H - 6)
  const slot = 300 / Math.max(sorted.length, 1)
  return (
    <svg className="chart" viewBox={`0 0 300 ${H}`} preserveAspectRatio="none" aria-hidden="true">
      <line x1="0" x2="300" y1={y(thresholdMs)} y2={y(thresholdMs)} className="threshold" />
      {sorted.map((f, i) => {
        const ms = nsToMs(f.observed_span_ns)
        const w = Math.min(28, slot * 0.6)
        return (
          <rect
            key={f.finding_id}
            className="bar"
            style={{ animationDelay: `${0.2 + i * 0.08}s` }}
            x={i * slot + (slot - w) / 2}
            width={w}
            y={y(ms)}
            height={H - y(ms)}
            rx="3"
            fill={ms >= thresholdMs ? '#F0524F' : '#4CC45A'}
          />
        )
      })}
    </svg>
  )
}

function Tile({ title, children, delay, wide }: { title: string; children: ReactNode; delay: number; wide?: boolean }) {
  return (
    <section className={wide ? 'tile tile-wide' : 'tile'} style={{ animationDelay: `${delay}s` }} aria-label={title}>
      <h2 className="tile-title">{title}</h2>
      {children}
    </section>
  )
}

export function StatTiles({ summary, findings, nowMs }: Props) {
  const threshold = summary.config.blocker_threshold_ms
  const longestMs = findings?.length ? Math.max(...findings.map((f) => nsToMs(f.observed_span_ns))) : 0
  const longest = useCountUp(longestMs)
  const samples = useCountUp(summary.sample_count)
  const rate = summary.effective_sample_rate_hz
  const rateShown = useCountUp(rate ?? 0)
  const elapsed = elapsedSeconds(summary, nowMs)
  const progress = elapsed == null ? 0 : Math.min(1, elapsed / summary.config.duration_s)

  return (
    <div className="tiles">
      <Tile title="Longest event-loop stall" delay={0} wide>
        <div className="tile-head">
          <span className="big">{findings ? `${longest.toFixed(1)} ms` : '—'}</span>
          <dl className="kv">
            <dt>Threshold</dt>
            <dd className="mono">{threshold} ms</dd>
            <dt>Suspected</dt>
            <dd className="mono">{findings ? findings.length : '—'}</dd>
          </dl>
        </div>
        {findings && findings.length > 0 ? (
          <>
            <StallChart findings={findings} thresholdMs={threshold} />
            <span className="legend">
              <span className="dash" /> {threshold} ms threshold · one bar per finding, in time order
            </span>
          </>
        ) : (
          <p className="muted">{findings ? `No stalls over ${threshold} ms.` : 'Findings appear when the capture ends.'}</p>
        )}
      </Tile>

      <Tile title="Effective rate" delay={0.06}>
        <span className="big">{rate == null ? '—' : `${rateShown.toFixed(1)} Hz`}</span>
        <dl className="kv">
          <dt>Requested</dt>
          <dd className="mono">{summary.config.sample_rate_hz} Hz</dd>
          <dt>Dropped</dt>
          <dd className="mono">{summary.dropped_sample_count ?? '—'}</dd>
        </dl>
        <div className="meter">
          <div style={{ width: `${rate == null ? 0 : Math.min(100, (100 * rate) / summary.config.sample_rate_hz)}%` }} />
        </div>
      </Tile>

      <Tile title="Capture" delay={0.12}>
        <span className="big">{elapsed == null ? '—' : `${elapsed.toFixed(1)} s`}</span>
        <dl className="kv">
          <dt>Samples</dt>
          <dd className="mono">{fmtInt(samples)}</dd>
          <dt>Planned</dt>
          <dd className="mono">{summary.config.duration_s} s</dd>
        </dl>
        <div className="meter">
          <div style={{ width: `${progress * 100}%` }} />
        </div>
      </Tile>

    </div>
  )
}

export function CapabilitiesTile({ summary }: { summary: CaptureSummary }) {
  const caps = summary.capabilities
  return (
    <Tile title="Capabilities" delay={0.18}>
      {caps ? (
        <ul className="caps">
          <li>Thread stacks <b className={caps.thread_stacks ? 'text-green' : 'muted'}>{caps.thread_stacks ? 'yes' : 'no'}</b></li>
          <li>Async stacks <b className={caps.async_stacks ? 'text-green' : 'muted'}>{caps.async_stacks ? 'yes' : 'no'}</b></li>
          <li>Task identity <b className={caps.task_identity ? 'text-green' : 'muted'}>{caps.task_identity ? 'yes' : 'no'}</b></li>
          <li>CPU mode <b className={caps.cpu_mode ? 'text-green' : 'muted'}>{caps.cpu_mode ? 'yes' : 'no'}</b></li>
        </ul>
      ) : (
        <p className="muted">Reported once the sampler attaches.</p>
      )}
    </Tile>
  )
}
