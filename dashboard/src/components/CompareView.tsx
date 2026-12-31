// Compare page: baseline A vs candidate B from this session's captures,
// through POST /api/v1/comparisons (docs/comparison-contract.md). The graph
// is differential: width is one capture's samples, colour is the change in
// share from A to B (red grew, blue shrank, grey under NOISE_PP). Functions
// whose self share grew past NOISE_PP are regressions, drawn full red.
//
// API v1 has no "list captures" route, so captures saved by the CLI
// (artifacts/<id>/) are added here by ID. Those have no summary in the
// dashboard: the server still refuses unlike modes with a 422.

import { useCallback, useEffect, useMemo, useState } from 'react'
import type { FlameNode } from 'd3-flame-graph'
import { api } from '../captureState'
import { isAbort, toApiError, type ApiError } from '../api'
import type { CaptureSummary, Comparison, Frame, StackKind } from '../contracts'
import {
  NOISE_PP,
  buildDiffTree,
  byFunction,
  diffColor,
  fmtPp,
  maxAbsDelta,
  pathTo,
  regressions,
  type WidthSide,
} from '../diff'
import { fmtInt, timeAgo } from '../format'
import { Flamegraph } from './Flamegraph'

const NO_BLOCKERS: ReadonlySet<string> = new Set()
const TOP_ROWS = 10
const CAPTURE_ID = /^[0-9a-f]{32}$/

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
  const [result, setResult] = useState<Comparison | null>(null)
  const [side, setSide] = useState<WidthSide>('candidate')
  const [focus, setFocus] = useState<Frame[] | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [added, setAdded] = useState<string[]>([]) // newest first
  const [draftId, setDraftId] = useState('')

  // Session captures first (newest first), then IDs added by hand.
  const ids = useMemo(() => {
    const own = finished.map((s) => s.capture_id)
    return [...own, ...added.filter((id) => !own.includes(id))]
  }, [finished, added])

  // Default: newest is B, the one before it is A.
  useEffect(() => {
    if (!candidateId || !ids.includes(candidateId)) setCandidateId(ids[0] ?? null)
    if (!baselineId || !ids.includes(baselineId)) setBaselineId(ids[1] ?? null)
  }, [ids, baselineId, candidateId])

  const baseline = finished.find((s) => s.capture_id === baselineId) ?? null
  const candidate = finished.find((s) => s.capture_id === candidateId) ?? null
  const ready = baselineId !== null && candidateId !== null && baselineId !== candidateId
  const draft = draftId.trim().toLowerCase()
  const draftOk = CAPTURE_ID.test(draft)

  const addCapture = () => {
    if (!draftOk) return
    setAdded((a) => [draft, ...a.filter((x) => x !== draft)])
    // The new capture becomes B; the previous B moves to A.
    setBaselineId(candidateId)
    setCandidateId(draft)
    setDraftId('')
  }

  useEffect(() => {
    setResult(null)
    setError(null)
    setFocus(null)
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

  const rows = useMemo(() => (result ? byFunction(result.stacks) : []), [result])
  const tree = useMemo(() => (result ? buildDiffTree(result, side) : null), [result, side])
  const maxAbs = useMemo(() => (tree ? maxAbsDelta(tree) : 0), [tree])
  const regressed = useMemo(() => new Set(regressions(rows).map((r) => r.name)), [rows])
  const changed = rows.filter((r) => Math.abs(r.delta) >= NOISE_PP)

  // A regressed function is drawn at full strength wherever it appears.
  const colorFor = useCallback(
    (d: FlameNode) => {
      const delta = d.data.delta ?? 0
      return diffColor(delta, regressed.has(d.data.name) && delta > 0 ? 0 : maxAbs)
    },
    [maxAbs, regressed],
  )
  const describe = useCallback(
    (d: FlameNode) => {
      if (!result || d.data.base === undefined || d.data.cand === undefined) return null
      const a = (100 * d.data.base) / result.baseline_samples
      const b = (100 * d.data.cand) / result.candidate_samples
      const delta = d.data.delta ?? 0
      return (
        <>
          <span>
            A {a.toFixed(1)}% · B {b.toFixed(1)}% · <b className={deltaClass(delta)}>{fmtPp(delta)}</b>
          </span>
          {regressed.has(d.data.name) && <span className="text-red">Regression</span>}
        </>
      )
    },
    [result, regressed],
  )
  const warnings = baseline && candidate ? mismatches(baseline, candidate, view) : []

  const head = (
    <div className="page-head">
      <h1>Compare captures</h1>
      <span className="muted">Share of samples in B minus share in A, in percentage points.</span>
    </div>
  )

  const addForm = (
    <form
      className="compare-add"
      aria-label="Add a capture by ID"
      onSubmit={(e) => {
        e.preventDefault()
        addCapture()
      }}
    >
      <label className="field">
        <span>Add a saved capture by ID</span>
        <input
          className="input mono compare-select"
          placeholder="32 hex characters, e.g. from artifacts/"
          value={draftId}
          onChange={(e) => setDraftId(e.target.value)}
          aria-invalid={draft !== '' && !draftOk}
          spellCheck={false}
        />
      </label>
      <button className="pill" type="submit" disabled={!draftOk}>
        Add
      </button>
      {draft !== '' && !draftOk && <span className="muted">A capture ID is 32 hex characters.</span>}
    </form>
  )

  if (ids.length < 2) {
    return (
      <>
        {head}
        <p className="panel empty">
          Comparing needs two finished captures. {ids.length === 1 ? 'You have one.' : 'You have none yet.'} Run captures
          here, or add ones saved by the CLI.
        </p>
        {addForm}
      </>
    )
  }

  const optionLabel = (id: string) => {
    const s = finished.find((x) => x.capture_id === id)
    return s
      ? `${id.slice(0, 8)} · PID ${s.config.pid} · ${s.config.mode} · ${timeAgo(s.created_at, nowMs)}`
      : `${id.slice(0, 8)} · added by ID`
  }

  const picker = (label: string, value: string | null, onChange: (id: string) => void) => (
    <label className="field">
      <span>{label}</span>
      <select className="input mono compare-select" value={value ?? ''} onChange={(e) => onChange(e.target.value)}>
        {ids.map((id) => (
          <option key={id} value={id}>
            {optionLabel(id)}
          </option>
        ))}
      </select>
    </label>
  )

  return (
    <>
      {head}
      {addForm}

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
            <div className="compare-legend">
              <span className="muted">
                Width: {side === 'candidate' ? 'B' : 'A'} · {result.mode} · A {fmtInt(result.baseline_samples)} samples · B{' '}
                {fmtInt(result.candidate_samples)} samples
              </span>
              <span className="legend">
                <span className="swatch" style={{ background: diffColor(1, 1) }} /> grew in B
              </span>
              <span className="legend">
                <span className="swatch" style={{ background: diffColor(-1, 1) }} /> shrank in B
              </span>
              <span className="legend">
                <span className="swatch" style={{ background: diffColor(0, 1) }} /> under ±{NOISE_PP} pp
              </span>
              <span className={regressed.size ? 'delta-up' : 'muted'}>
                {regressed.size} {regressed.size === 1 ? 'regression' : 'regressions'}
              </span>
              <span className="spacer" />
              <div role="group" aria-label="Frame width" className="pills">
                <button className="pill" aria-pressed={side === 'candidate'} onClick={() => setSide('candidate')}>
                  Width: B
                </button>
                <button className="pill" aria-pressed={side === 'baseline'} onClick={() => setSide('baseline')}>
                  Width: A
                </button>
              </div>
            </div>
            {tree && (
              <Flamegraph
                profile={tree}
                blockerLabels={NO_BLOCKERS}
                focus={focus}
                colorFor={colorFor}
                describe={describe}
              />
            )}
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
                      <tr key={r.name} className={regressed.has(r.name) ? 'row-regressed' : undefined}>
                        <td className="mono">
                          <button
                            className="link-button mono"
                            title="Zoom the graph to this function"
                            onClick={() => setFocus(pathTo(result.stacks, r.name))}
                          >
                            {regressed.has(r.name) && <span aria-label="Regression">▲ </span>}
                            {r.name}
                          </button>
                        </td>
                        <td className="mono num">{r.baseline.toFixed(1)}%</td>
                        <td className="mono num">{r.candidate.toFixed(1)}%</td>
                        <td className={`mono num ${deltaClass(r.delta)}`}>{fmtPp(r.delta)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <p className="footnote">
              Shares are percent of each capture's samples, not CPU time. ▲ marks a regression: self share up{' '}
              {NOISE_PP} pp or more. Click a function to zoom to it.
            </p>
          </section>
        </>
      )}
    </>
  )
}
