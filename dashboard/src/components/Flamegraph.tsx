import { useEffect, useRef, useState, type ReactNode } from 'react'
import { select } from 'd3-selection'
import flamegraph, { type FlameGraph, type FlameNode } from 'd3-flame-graph'
import type { Frame, ProfileNode } from '../contracts'
import { fmtInt, frameLabel, matchesLabel } from '../format'

interface Props {
  profile: ProfileNode
  blockerLabels: ReadonlySet<string>
  focus: Frame[] | null // root -> leaf path of a finding to zoom into
  // Optional overrides, used by the Compare page's differential graph.
  colorFor?: (d: FlameNode) => string
  describe?: (d: FlameNode) => ReactNode // extra hover details
  emptyText?: string // shown instead of the graph when profile.value is 0
}

interface SearchResult {
  frames: number // matching frames, nested ones included
  samples: number // samples under a match, each subtree counted once
  total: number // samples in the whole profile, not just the zoomed part
}

// Search matches win over every other colour, blockers included, so a
// match is never hidden. Amber is not used anywhere else in the graph.
const MATCH_COLOR = '#F5C04A'

interface Hover {
  name: string
  value: number
  self: number
  share: number
  blocker: boolean
  extra: ReactNode
}

const prefersReducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

// Green family for application code, greys for the runtime. Width carries
// the data; colour only says "ours" vs "stdlib" and marks blockers.
function frameColor(name: string, isBlocker: boolean): string {
  if (isBlocker) return '#F0524F'
  if (name === 'all') return '#3A3A3A'
  if (name.includes('(simulator/app.py')) return '#4CC45A'
  if (name.includes('(simulator/')) return '#9BE0A3'
  return '#4A4A4A'
}

// Follow the finding's frames down from the root; returns the deepest match.
function findPath(root: FlameNode, frames: Frame[]): FlameNode | null {
  const labels = frames.map(frameLabel)
  let best: FlameNode | null = null
  const walk = (node: FlameNode, i: number) => {
    for (const child of node.children ?? []) {
      if (child.data.name === labels[i]) {
        best = child
        if (i + 1 < labels.length) walk(child, i + 1)
        return
      }
    }
    // Thread stacks start with runtime frames: keep descending until the path starts.
    if (i === 0) for (const child of node.children ?? []) walk(child, 0)
  }
  walk(root, 0)
  return best
}

export function Flamegraph({ profile, blockerLabels, focus, colorFor, describe, emptyText }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const chart = useRef<FlameGraph | null>(null)
  const labels = useRef(blockerLabels)
  labels.current = blockerLabels
  // The chart is created once, so its callbacks read the latest props here.
  const custom = useRef({ colorFor, describe })
  custom.current = { colorFor, describe }
  const [hover, setHover] = useState<Hover | null>(null)
  const [term, setTerm] = useState('')
  const [found, setFound] = useState<SearchResult | null>(null)
  const searched = useRef(false)

  // Create the chart once; d3 owns everything inside `host`.
  useEffect(() => {
    const el = host.current
    if (!el) return
    const total = () => (select(el).datum() as FlameNode | undefined)?.value ?? 0
    const c = flamegraph()
      .width(el.clientWidth)
      .cellHeight(24)
      .minFrameSize(2)
      .selfValue(false)
      .sort(true)
      .transitionDuration(prefersReducedMotion() ? 0 : 600)
      .setColorMapper((d) =>
        d.highlight
          ? MATCH_COLOR
          : (custom.current.colorFor?.(d) ?? frameColor(d.data.name, labels.current.has(d.data.name))),
      )
      // The library's default match builds a RegExp from the typed text.
      .setSearchMatch((d, t) => matchesLabel(d.data.name, t))
      .setSearchHandler((results, samples, total) => setFound({ frames: results.length, samples, total }))
      .onHover((d) => {
        const kids = (d.children ?? []).reduce((sum, k) => sum + (k.value ?? 0), 0)
        const value = d.value ?? 0
        setHover({
          name: d.data.name,
          value,
          self: value - kids,
          share: total() ? (100 * value) / total() : 0,
          blocker: labels.current.has(d.data.name),
          extra: custom.current.describe?.(d) ?? null,
        })
      })
    chart.current = c
    select(el).datum(structuredClone(profile)).call(c)

    const ro = new ResizeObserver(() => {
      c.width(el.clientWidth)
      c.update()
    })
    ro.observe(el)
    return () => {
      ro.disconnect()
      c.destroy()
      chart.current = null
    }
    // Created once on purpose; later changes go through update() below.
  }, [])

  // New data (view switch or new capture).
  useEffect(() => {
    chart.current?.update(structuredClone(profile))
    setHover(null)
  }, [profile])

  // Search. Runs again after every new profile (declared after the update
  // effect above, so it runs second): update() rebuilds the nodes and drops
  // their highlight. This keeps a search alive across live snapshots.
  useEffect(() => {
    const c = chart.current
    if (!c) return
    const t = term.trim()
    if (t) {
      c.search(t)
      searched.current = true
    } else if (searched.current) {
      // Only after a search: clear() redraws, and a new profile has no highlights anyway.
      c.clear()
      setFound(null)
      searched.current = false
    }
  }, [term, profile])

  // Recolour when the findings or the colouring change.
  useEffect(() => {
    chart.current?.update()
  }, [blockerLabels, colorFor])

  // Zoom to a finding, or back out.
  useEffect(() => {
    const c = chart.current
    const el = host.current
    if (!c || !el) return
    if (!focus) {
      c.resetZoom()
      return
    }
    const root = select(el).datum() as FlameNode
    const node = findPath(root, focus)
    if (node) c.zoomTo(node.parent ?? node)
  }, [focus, profile])

  const empty = profile.value === 0

  return (
    <div className="flame">
      <div className="flame-actions">
        <label className="flame-search">
          <span className="sr-only">Search frames</span>
          <input
            className="input"
            type="search"
            placeholder="Highlight function or file"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
            onKeyDown={(e) => e.key === 'Escape' && setTerm('')}
          />
        </label>
        {found && (
          <span className="muted" aria-live="polite">
            {found.frames === 0 ? (
              'No matching frames'
            ) : (
              <>
                <b className="mono text-amber">{fmtInt(found.frames)}</b> {found.frames === 1 ? 'frame' : 'frames'} ·{' '}
                <b className="mono">{fmtInt(found.samples)}</b> samples (
                {found.total ? ((100 * found.samples) / found.total).toFixed(1) : '0.0'}% of view)
              </>
            )}
          </span>
        )}
        <span className="spacer" />
        <button className="pill" onClick={() => chart.current?.resetZoom()}>
          Reset zoom
        </button>
      </div>
      {empty && <p className="empty">{emptyText ?? 'Capture completed with 0 samples. Nothing to draw.'}</p>}
      <div ref={host} className="flame-host" onMouseLeave={() => setHover(null)} hidden={empty} />
      <div className="flame-details" aria-live="polite">
        {hover ? (
          <>
            <b className="mono">{hover.name}</b>
            <span>
              <b className="mono">{fmtInt(hover.value)}</b> samples · {hover.share.toFixed(1)}% of view
            </span>
            <span>
              self <b className="mono">{fmtInt(hover.self)}</b>
            </span>
            {hover.blocker && <span className="text-red">Suspected blocker</span>}
            {hover.extra}
          </>
        ) : (
          <span>Hover a frame for details · click to zoom · width is share of samples, not time order</span>
        )}
      </div>
    </div>
  )
}
