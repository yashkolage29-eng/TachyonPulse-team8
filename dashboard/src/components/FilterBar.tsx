// Thread and function filters above the capture flamegraph (Day 17, P3).
// The filtering itself is in ../filter.ts; this only edits a ProfileFilter.

import { useMemo } from 'react'
import type { ProfileNode, StackKind } from '../contracts'
import { entryFrames, isFiltered, NO_FILTER, type ProfileFilter } from '../filter'
import { fmtInt } from '../format'

interface Props {
  profile: ProfileNode // unfiltered: the entry frames come from here
  shownSamples: number // samples left after the filter
  view: StackKind
  filter: ProfileFilter
  onChange: (f: ProfileFilter) => void
}

// 'work (app.py:9)' -> 'work'. The full label is in the chip's title.
const shortName = (label: string) => label.replace(/ \(.*\)$/, '')

export function FilterBar({ profile, shownSamples, view, filter, onChange }: Props) {
  const entries = useMemo(() => entryFrames(profile), [profile])
  const total = profile.value

  const toggleRoot = (name: string) => {
    const next = new Set(filter.roots ?? [])
    if (next.has(name)) next.delete(name)
    else next.add(name)
    onChange({ ...filter, roots: next.size ? next : null })
  }

  const group = view === 'thread' ? 'Threads' : 'Tasks'
  const groupHint =
    view === 'thread'
      ? 'Grouped by each stack’s first frame. The API does not split profiles by thread ID yet.'
      : 'Grouped by each task’s outermost coroutine.'

  return (
    <div className="filter-bar">
      <div role="group" aria-label={`${group} by entry frame`} className="filter-row">
        <span className="filter-label" title={groupHint}>
          {group}
        </span>
        <div className="pills">
          <button className="pill" aria-pressed={filter.roots === null} onClick={() => onChange({ ...filter, roots: null })}>
            All
          </button>
          {entries.map((e) => (
            <button
              key={e.name}
              className="pill"
              aria-pressed={filter.roots?.has(e.name) ?? false}
              title={e.name}
              onClick={() => toggleRoot(e.name)}
            >
              <span className="mono">{shortName(e.name)}</span>
              <span className="muted">{total ? ((100 * e.value) / total).toFixed(0) : 0}%</span>
            </button>
          ))}
        </div>
      </div>

      <div className="filter-row">
        <label className="filter-label" htmlFor="function-filter">
          Function
        </label>
        <input
          id="function-filter"
          className="input filter-input"
          type="search"
          placeholder="Function or file, e.g. hidden_blocker"
          value={filter.term}
          onChange={(e) => onChange({ ...filter, term: e.target.value })}
        />
        <div role="group" aria-label="Function filter mode" className="pills">
          <button
            className="pill"
            aria-pressed={filter.mode === 'only'}
            title="Keep only stacks that pass through a matching frame"
            onClick={() => onChange({ ...filter, mode: 'only' })}
          >
            Only
          </button>
          <button
            className="pill"
            aria-pressed={filter.mode === 'hide'}
            title="Drop stacks that pass through a matching frame"
            onClick={() => onChange({ ...filter, mode: 'hide' })}
          >
            Hide
          </button>
        </div>
        <span className="spacer" />
        {isFiltered(filter) && (
          <>
            <span className="muted" aria-live="polite">
              Showing <b className="mono">{fmtInt(shownSamples)}</b> of {fmtInt(total)} samples
            </span>
            <button className="pill" onClick={() => onChange(NO_FILTER)}>
              Clear filters
            </button>
          </>
        )}
      </div>
    </div>
  )
}
