// Compare page: baseline A vs candidate B from this session's captures,
// through POST /api/v1/comparisons (draft contract). Day 11 is the layout:
// the graph slot shows B's profile in normal colours. Day 14 colours it by
// delta_share and adds a red/blue legend next to the sample counts.

import { useEffect, useMemo, useState } from 'react'
import { api } from '../captureState'
import { isAbort, toApiError, type ApiError } from '../api'
import type { CaptureSummary, ComparisonResult, ProfileNode, StackDelta, StackKind } from '../contracts'
import { timeAgo } from '../format'
import { Flamegraph } from './Flamegraph'

const NO_BLOCKERS: ReadonlySet<string> = new Set()
const TOP_ROWS = 10
// Under this many percentage points a change is noise, drawn grey.
const NOISE_PP = 0.5

interface FunctionDelta {
  name: string
  baseline: number // % of samples where this frame is the leaf
  candidate: number
  delta: number // percentage points
}

function byLeaf(stacks: StackDelta[]): FunctionDelta[] {
  const rows = new Map<string, FunctionDelta>()
  for (const s of stacks) {
    const name = s.stack[s.stack.length - 1] ?? '(empty)'
    const row = rows.get(name) ?? { name, baseline: 0, candidate: 0, delta: 0 }
    row.baseline += 100 * s.baseline_share
    row.candidate += 100 * s.candidate_share
    row.delta += 100 * s.delta_share
    rows.set(name, row)
  }
  return [...rows.values()].sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta))
}

function candidateTree(stacks: StackDelta[]): ProfileNode {
  const root: ProfileNode = { name: 'all', value: 0, children: [] }
  for (const s of stacks) {
    if (s.candidate_count === 0) continue
    root.value += s.candidate_count
    let node = root
    for (const name of s.stack) {
      let child = node.children.find((c) => c.name === name)
      if (!child) {
        child = { name, value: 0, children: [] }
        node.children.push(child)
      }
      child.value += s.candidate_count
      node = child
    }
  }
  return root
}

// Reasons A and B are not like-for-like; shares still compute, but mean less.
function mismatches(a: CaptureSummary, b: CaptureSummary, view: StackKind): string[] {
  const out: string[] = []
  if (a.config.mode !== b.config.mode) out.push(`Modes differ (${a.config.mode} vs ${b.config.mode}).`)
  if (a.config.sample_rate_hz !== b.config.sample_rate_hz)
    out.push(`Sample rates differ (${a.config.sample_rate_hz} vs ${b.config.sample_rate_hz} Hz).`)
  if (a.config.pid !== b.config.pid) out.push(`Different processes (PID ${a.config.pid} vs ${b.config.pid}).`)
  if (view === 'task' && !(a.capabilities?.async_stacks && b.capabilities?.async_stacks))
    out.push('One capture has no async task stacks.')
  if (a.status === 'cancelled' || b.status === 'cancelled') out.push('A cancelled capture covers only part of its run.')
  return out
}

const deltaClass = (pp: number) => (pp >= NOISE_PP ? 'delta-up' : pp <= -NOISE_PP ? 'delta-down' : 'muted')
const fmtPp = (pp: number) => `${pp > 0 ? '+' : ''}${pp.toFixed(1)} pp`

interface Props {
  history: CaptureSummary[]
  nowMs: number
}

export function CompareView({ history, nowMs }: Props) {
  const finished = useMemo(
    () => history.filter((s) => s.status === 'completed' || s.status === 'cancelled'),
    [history],
  )
  const [baselineId, setBaselineId] = useState<string | null>(null)
  const [candidateId, setCandidateId] = useState<string | null>(null)
  const [view, setView] = useState<StackKind>('thread')
  const [result, setResult] = useState<ComparisonResult | null>(null)
  const [error, setError] = useState<ApiError | null>(null)

  // Default: newest finished capture is B, the one before it is A.
  useEffect(() => {
    const ids = new Set(finished.map((s) => s.capture_id))
    if (!candidateId || !ids.has(candidateId)) setCandidateId(finished[0]?.capture_id ?? null)
    if (!baselineId || !ids.has(baselineId)) setBaselineId(finished[1]?.capture_id ?? null)
  }, [finished, baselineId, candidateId])

  const baseline = finished.find((s) => s.capture_id === baselineId) ?? null
  const candidate = finished.find((s) => s.capture_id === candidateId) ?? null
  const ready = baseline !== null && candidate !== null && baselineId !== candidateId

  useEffect(() => {
    setResult(null)
    setError(null)
    if (!ready) return
    const ctrl = new AbortController()
    api
      .compare({ baseline_capture_id: baselineId!, candidate_capture_id: candidateId!, view }, ctrl.signal)
      .then(setResult)
      .catch((e) => {
        if (!isAbort(e)) setError(toApiError(e))
      })
    return () => ctrl.abort()
  }, [ready, baselineId, candidateId, view])

  const rows = useMemo(() => (result ? byLeaf(result.stacks) : []), [result])
  const tree = useMemo(() => (result ? candidateTree(result.stacks) : null), [result])
  const changed = rows.filter((r) => Math.abs(r.delta) >= NOISE_PP)
  const warnings = baseline && candidate ? mismatches(baseline, candidate, view) : []

  const head = (
    <div className="page-head">
      <h1>Compare captures</h1>
      <span className="muted">Share of samples in B minus share in A, in percentage points.</span>
    </div>
  )

  if (finished.length < 2) {
    return (
      <>
        {head}
        <p className="panel empty">
          Comparing needs two finished captures from this session. {finished.length === 1 ? 'You have one.' : 'You have none yet.'}
        </p>
      </>
    )
  }

  const picker = (label: string, value: string | null, onChange: (id: string) => void) => (
    <label className="field">
      <span>{label}</span>
      <select className="input mono compare-select" value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        {finished.map((s) => (
          <option key={s.capture_id} value={s.capture_id}>
            {s.capture_id.slice(0, 8)} · PID {s.config.pid} · {s.config.mode} · {timeAgo(s.created_at, nowMs)}
          </option>
        ))}
      </select>
    </label>
  )

  return (
    <>
      {head}

      <div className="capture-bar">
        {picker('Baseline · A', baselineId, setBaselineId)}
        <button
          className="pill"
          aria-label="Swap baseline and candidate"
          onClick={() => {
            setBaselineId(candidateId)
            setCandidateId(baselineId)
          }}
        >
          ⇄ Swap
        </button>
        {picker('Candidate · B', candidateId, setCandidateId)}
        <span className="spacer" />
        <div role="group" aria-label="Stack view" className="pills">
          <button className="pill" aria-pressed={view === 'thread'} onClick={() => setView('thread')}>
            Thread
          </button>
          <button className="pill" aria-pressed={view === 'task'} onClick={() => setView('task')}>
            Task
          </button>
        </div>
      </div>

      {warnings.length > 0 && (
        <div className="banner banner-warn" role="note">
          <b>Not like-for-like.</b>
          {warnings.map((w) => (
            <span key={w}>{w}</span>
          ))}
        </div>
      )}

      {error && (
        <div role="alert" className="banner banner-error">
          <b className="mono">{error.code}</b>
          <span>{error.message}</span>
        </div>
      )}

      {!ready ? (
        <p className="panel empty">Pick two different captures.</p>
      ) : !result ? (
        !error && <p className="panel empty">Comparing…</p>
      ) : (
        <>
          <section className="panel" aria-label="Differential flamegraph">
            <p className="muted compare-legend">
              B's profile · {result.candidate_total_samples.toLocaleString('en-US')} samples (A had{' '}
              {result.baseline_total_samples.toLocaleString('en-US')})
            </p>
            {tree && <Flamegraph profile={tree} blockerLabels={NO_BLOCKERS} focus={null} />}
          </section>

          <section className="panel" aria-label="Biggest changes">
            <h2 className="tile-title">Biggest changes by function (self samples)</h2>
            {changed.length === 0 ? (
              <p className="empty">No function moved by {NOISE_PP} pp or more.</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">Function</th>
                      <th scope="col" className="num">A</th>
                      <th scope="col" className="num">B</th>
                      <th scope="col" className="num">Change</th>
                    </tr>
                  </thead>
                  <tbody>
                    {changed.slice(0, TOP_ROWS).map((r) => (
                      <tr key={r.name}>
                        <td className="mono">{r.name}</td>
                        <td className="mono num">{r.baseline.toFixed(1)}%</td>
                        <td className="mono num">{r.candidate.toFixed(1)}%</td>
                        <td className={`mono num ${deltaClass(r.delta)}`}>{fmtPp(r.delta)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="footnote">Shares are percent of each capture's samples, not CPU time.</p>
          </section>
        </>
      )}
    </>
  )
}
