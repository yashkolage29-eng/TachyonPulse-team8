import type { CaptureSummary, CaptureStatus } from '../contracts'
import { elapsedSeconds, timeAgo } from '../format'

interface Props {
  history: CaptureSummary[]
  nowMs: number
  canRerun: boolean
  onRerun: (summary: CaptureSummary) => void
}

const STATUS_CLASS: Record<CaptureStatus, string> = {
  queued: 'status-muted',
  running: 'status-live',
  stopping: 'status-live',
  completed: 'status-ok',
  cancelled: 'status-muted',
  failed: 'status-bad',
}

function result(s: CaptureSummary): string {
  if (s.error) return `${s.error.code}: ${s.error.message}`
  if (s.status === 'cancelled') return 'Partial profile'
  if (s.status === 'completed') return `${s.sample_count.toLocaleString('en-US')} samples`
  return 'In progress'
}

export function RecentCaptures({ history, nowMs, canRerun, onRerun }: Props) {
  if (history.length === 0) {
    return <p className="empty">No captures yet in this session.</p>
  }
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Started</th>
            <th scope="col">PID</th>
            <th scope="col" className="num">Duration</th>
            <th scope="col">Status</th>
            <th scope="col">Result</th>
            <th scope="col"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody>
          {history.map((s) => {
            const elapsed = elapsedSeconds(s, nowMs)
            return (
              <tr key={s.capture_id}>
                <td>{timeAgo(s.created_at, nowMs)}</td>
                <td className="mono">{s.config.pid}</td>
                <td className="mono num">{elapsed == null ? '—' : `${elapsed.toFixed(1)}s`}</td>
                <td>
                  <span className={`status ${STATUS_CLASS[s.status]}`}>{s.status}</span>
                </td>
                <td>{result(s)}</td>
                <td className="num">
                  {s.status === 'failed' && s.error?.retryable && (
                    <button className="btn btn-primary btn-small" disabled={!canRerun} onClick={() => onRerun(s)}>
                      Re-run
                    </button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
