import { useEffect, useMemo, useRef, useState } from 'react'
import { api, useCapture } from './captureState'
import { useLiveFeed } from './liveFeed'
import { DEFAULT_CONFIG, TERMINAL_STATUSES, type BlockerFinding, type CaptureConfig } from './contracts'
import { frameLabel, leafFrame } from './format'
import { filterProfile, NO_FILTER, type ProfileFilter } from './filter'
import { FilterBar } from './components/FilterBar'
import { Sidebar, type Section } from './components/Sidebar'
import { CapturePanel } from './components/CapturePanel'
import { CapabilitiesTile, StatTiles } from './components/StatTiles'
import { FindingsPanel } from './components/FindingsPanel'
import { Flamegraph } from './components/Flamegraph'
import { RecentCaptures } from './components/RecentCaptures'
import { LiveView } from './components/LiveView'
import { CompareView } from './components/CompareView'

type Tab = 'flamegraph' | 'captures'

const STATUS_TEXT: Record<string, string> = {
  queued: 'Queued',
  running: 'Sampling',
  stopping: 'Stopping',
  completed: 'Completed',
  cancelled: 'Cancelled · partial profile',
  failed: 'Failed',
}

function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(t)
  }, [ms])
  return now
}

export default function App() {
  const cap = useCapture()
  const { summary, profile, findings, error, view } = cap
  const now = useNow()
  const liveFeed = useLiveFeed(summary, view)
  const [config, setConfig] = useState<CaptureConfig>(DEFAULT_CONFIG)
  const [tab, setTab] = useState<Tab>('flamegraph')
  const [section, setSection] = useState<Section>('overview')
  const [selected, setSelected] = useState<BlockerFinding | null>(null)
  const [scrollTick, setScrollTick] = useState(0)
  const overviewRef = useRef<HTMLDivElement>(null)
  const findingsRef = useRef<HTMLDivElement>(null)
  const bottomRef = useRef<HTMLDivElement>(null)

  const active = summary !== null && !TERMINAL_STATUSES.has(summary.status)
  const asyncOk = summary?.capabilities?.async_stacks ?? true
  const cpuOk = summary?.capabilities?.cpu_mode ?? false

  const blockerLabels = useMemo(
    () => new Set((findings ?? []).map((f) => frameLabel(leafFrame(f)))),
    [findings],
  )

  const [filter, setFilter] = useState<ProfileFilter>(NO_FILTER)
  const shownProfile = useMemo(() => profile && filterProfile(profile, filter), [profile, filter])

  // A new capture clears the old selection.
  useEffect(() => setSelected(null), [summary?.capture_id])
  // Entry frames differ per capture and per view, so filters do not carry over.
  useEffect(() => setFilter(NO_FILTER), [summary?.capture_id, view])

  const navigate = (s: Section) => {
    setSection(s)
    if (s === 'flamegraph') setTab('flamegraph')
    if (s === 'captures') setTab('captures')
    // Scrolling waits for the effect below: the capture page may not be mounted yet.
    setScrollTick((n) => n + 1)
  }

  // Live and compare are their own pages; the other sections scroll the capture page.
  const page = section === 'live' || section === 'compare' ? section : 'capture'

  useEffect(() => {
    if (scrollTick === 0) return
    if (page !== 'capture') {
      window.scrollTo({ top: 0, behavior: 'smooth' })
      return
    }
    const target = section === 'overview' ? overviewRef : section === 'findings' ? findingsRef : bottomRef
    target.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    // Runs per click, not per section change: clicking the same item scrolls again.
  }, [scrollTick])

  const selectFinding = (f: BlockerFinding) => {
    setSelected((cur) => (cur?.finding_id === f.finding_id ? null : f))
    setTab('flamegraph')
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const errorBanner = error && (
    <div role="alert" className="banner banner-error">
      <b className="mono">{error.code}</b>
      <span>{error.message}</span>
      {error.code === 'ATTACH_DENIED' && (
        <span className="muted">Check that this user may read the process. TachyonPulse never needs blanket root.</span>
      )}
      <span className="spacer" />
      <span className="muted">{error.retryable ? 'Retryable' : 'Not retryable'}</span>
      <button className="pill" onClick={cap.dismissError}>
        Dismiss
      </button>
    </div>
  )

  return (
    <div className="shell">
      <Sidebar active={section} onNavigate={navigate} pid={summary?.config.pid ?? null} />

      <main className="main">
        {page === 'live' ? (
          <>
            {errorBanner}
            {/* Keyed by capture so a paused snapshot never carries over to the next capture. */}
            <LiveView
              key={summary?.capture_id ?? 'none'}
              summary={summary}
              feed={liveFeed}
              nowMs={now}
              onStop={cap.stop}
              onShowResults={() => navigate('overview')}
            />
          </>
        ) : page === 'compare' ? (
          <CompareView history={cap.history} nowMs={now} />
        ) : (
          <>
            <CapturePanel
              config={config}
              onChange={setConfig}
              active={active}
              starting={cap.starting}
              cpuModeSupported={cpuOk}
              onStart={cap.start}
              onStop={cap.stop}
            />

            {errorBanner}

            {summary && (
              <div className="status-line" aria-live="polite">
                <span className={`status status-${summary.status}`}>
                  <span className={active ? 'dot live' : 'dot'} />
                  {STATUS_TEXT[summary.status]}
                </span>
                <span className="mono muted">capture {summary.capture_id.slice(0, 8)}</span>
                {summary.warnings.map((w) => (
                  <span key={w} className="warning">
                    {w}
                  </span>
                ))}
                {summary.status === 'cancelled' && <span className="warning">Stopped early: profile covers part of the run.</span>}
              </div>
            )}

            <div ref={overviewRef} />
            {summary ? (
              <>
                <StatTiles summary={summary} findings={findings} nowMs={now} />
                <div ref={findingsRef} className="tiles">
                  <FindingsPanel
                    findings={findings}
                    thresholdMs={summary.config.blocker_threshold_ms}
                    selectedId={selected?.finding_id ?? null}
                    onSelect={selectFinding}
                  />
                  <CapabilitiesTile summary={summary} />
                </div>
              </>
            ) : (
              <div className="welcome">
                <h1>Attach to a running Python process</h1>
                <p>
                  Enter the PID of an authorized local process and start a capture. TachyonPulse samples thread and async-task
                  stacks from outside the process, with no restart or code change.
                </p>
              </div>
            )}

            <div ref={bottomRef} className="tabs-row">
              <div role="tablist" aria-label="Results" className="pills">
                <button role="tab" className="pill" aria-selected={tab === 'flamegraph'} onClick={() => setTab('flamegraph')}>
                  {active && <span className="dot live red" />}Flamegraph
                </button>
                <button role="tab" className="pill" aria-selected={tab === 'captures'} onClick={() => setTab('captures')}>
                  Recent captures
                </button>
              </div>
              <span className="spacer" />
              {tab === 'flamegraph' && (
                <>
                  <div role="group" aria-label="Stack view" className="pills">
                    <button className="pill" aria-pressed={view === 'thread'} onClick={() => cap.setView('thread')}>
                      Thread
                    </button>
                    <button
                      className="pill"
                      aria-pressed={view === 'task'}
                      disabled={!asyncOk}
                      title={asyncOk ? undefined : 'This backend does not expose async task stacks'}
                      onClick={() => cap.setView('task')}
                    >
                      Task
                    </button>
                  </div>
                  {summary && profile && (
                    <a className="pill pill-solid" href={api.foldedUrl(summary.capture_id, view)} download>
                      Download folded ↗
                    </a>
                  )}
                </>
              )}
            </div>

            <section className="panel" role="tabpanel" aria-label={tab === 'flamegraph' ? 'Flamegraph' : 'Recent captures'}>
              {tab === 'captures' ? (
                <RecentCaptures
                  history={cap.history}
                  nowMs={now}
                  canRerun={!active && !cap.starting}
                  onRerun={(s) => {
                    setConfig(s.config)
                    cap.start(s.config)
                  }}
                />
              ) : profile && shownProfile ? (
                <>
                  {profile.value > 0 && (
                    <FilterBar
                      profile={profile}
                      shownSamples={shownProfile.value}
                      view={view}
                      filter={filter}
                      onChange={setFilter}
                    />
                  )}
                  <Flamegraph
                    profile={shownProfile}
                    blockerLabels={blockerLabels}
                    focus={selected?.frames ?? null}
                    emptyText={profile.value > 0 ? 'No stacks match these filters.' : undefined}
                  />
                </>
              ) : (
                <p className="empty">
                  {!summary
                    ? 'The flamegraph appears here after a capture.'
                    : active
                      ? 'Sampling… the profile appears when the capture finishes.'
                      : summary.status === 'failed'
                        ? 'Failed captures have no profile.'
                        : 'Loading profile…'}
                </p>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  )
}
