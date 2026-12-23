import type { BlockerFinding } from '../contracts'
import { fmtMs, frameLocation, leafFrame, nsToMs } from '../format'

interface Props {
  findings: BlockerFinding[] | null
  thresholdMs: number
  selectedId: string | null
  onSelect: (finding: BlockerFinding) => void
}

export function FindingsPanel({ findings, thresholdMs, selectedId, onSelect }: Props) {
  const longest = findings?.length ? Math.max(...findings.map((f) => f.observed_span_ns)) : 1
  const ordered = findings ? [...findings].sort((a, b) => b.observed_span_ns - a.observed_span_ns) : []

  return (
    <section className="tile tile-findings" aria-label="Suspected blockers" style={{ animationDelay: '0.24s' }}>
      <div className="tile-title row-between">
        <h2 className="tile-title">Blocker findings</h2>
        <span className="muted">observed span · task</span>
      </div>

      {findings === null && <p className="muted">Waiting for the capture to finish.</p>}
      {findings?.length === 0 && <p className="muted">No running stack exceeded the {thresholdMs} ms threshold.</p>}

      <ul className="finding-list">
        {ordered.map((f, i) => {
          const leaf = leafFrame(f)
          const confirmed = f.confidence === 'confirmed'
          return (
            <li key={f.finding_id} style={{ animationDelay: `${0.3 + i * 0.08}s` }}>
              <button className="finding" aria-pressed={selectedId === f.finding_id} onClick={() => onSelect(f)}>
                <span className="finding-name">
                  <span className={confirmed ? 'badge badge-confirmed' : 'badge'}>{f.confidence}</span>
                  <b className="mono">{leaf.function_name}</b>
                </span>
                <span className="mono">
                  {fmtMs(nsToMs(f.observed_span_ns))}
                  {f.task_id && <span className="muted"> · {f.task_id}</span>}
                </span>
                <span className="mono muted">└ {frameLocation(leaf)}</span>
                <span className="finding-bar" aria-hidden="true">
                  <span style={{ width: `${(100 * f.observed_span_ns) / longest}%` }} />
                </span>
                <span className="finding-evidence">{f.evidence}</span>
              </button>
            </li>
          )
        })}
      </ul>
      {findings && findings.length > 0 && (
        <p className="footnote">
          External sampling yields suspected findings. Observed span is first-to-last matching sample, not exact
          continuous duration.
        </p>
      )}
    </section>
  )
}
