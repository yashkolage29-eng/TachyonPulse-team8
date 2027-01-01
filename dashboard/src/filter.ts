// Thread and function filters for a profile tree (Day 17, P3).
//
// Pure functions over ProfileNode: the input is never changed, and values
// stay inclusive (a node's value is every sample that survives at or below
// it). No filter returns the same object, so the flamegraph does not redraw.
//
// Thread filter: ProfileNode carries no thread IDs (docs/design.md §6), so
// threads are told apart by each stack's first frame, its entry point (the
// event loop, a worker's Thread._bootstrap; in the task view, the task's
// coroutine). Threads that share an entry frame stay together. Splitting by
// real thread ID needs a thread_id query on the profile API (P1).

import type { ProfileNode } from './contracts'
import { matchesLabel } from './format'

export type FunctionMode = 'only' | 'hide'

export interface ProfileFilter {
  roots: ReadonlySet<string> | null // entry frames to keep; null keeps all
  term: string // frame label text (function or file); blank = off
  mode: FunctionMode // only: keep stacks through a match; hide: drop them
}

export const NO_FILTER: ProfileFilter = { roots: null, term: '', mode: 'only' }

export const isFiltered = (f: ProfileFilter) => f.roots !== null || f.term.trim() !== ''

export interface EntryFrame {
  name: string
  value: number
}

// The root's children: one per entry frame, biggest first.
export function entryFrames(root: ProfileNode): EntryFrame[] {
  return root.children.map(({ name, value }) => ({ name, value })).sort((a, b) => b.value - a.value)
}

const sum = (nodes: ProfileNode[]) => nodes.reduce((n, c) => n + c.value, 0)

// Keep only stacks that pass through a matching frame. A match keeps its
// whole subtree; a node above it keeps only the samples of kept children.
function keepMatching(node: ProfileNode, term: string): ProfileNode | null {
  if (matchesLabel(node.name, term)) return node
  const children = node.children.flatMap((c) => keepMatching(c, term) ?? [])
  return children.length ? { name: node.name, value: sum(children), children } : null
}

// Drop stacks that pass through a matching frame. A node keeps its own
// (self) samples, since those stacks end above any match.
function dropMatching(node: ProfileNode, term: string): ProfileNode | null {
  if (matchesLabel(node.name, term)) return null
  let removed = 0
  const children: ProfileNode[] = []
  for (const child of node.children) {
    const kept = dropMatching(child, term)
    removed += child.value - (kept?.value ?? 0)
    if (kept) children.push(kept)
  }
  if (removed === 0) return node
  const value = node.value - removed
  return value > 0 ? { name: node.name, value, children } : null
}

export function filterProfile(root: ProfileNode, f: ProfileFilter): ProfileNode {
  if (!isFiltered(f)) return root
  const term = f.term.trim()
  let children = f.roots ? root.children.filter((c) => f.roots!.has(c.name)) : root.children
  if (term) {
    const apply = f.mode === 'only' ? keepMatching : dropMatching
    children = children.flatMap((c) => apply(c, term) ?? [])
  }
  // Samples that end at the root belong to no entry frame and match nothing:
  // keep them only when neither filter narrows to a subset.
  const rootSelf = root.value - sum(root.children)
  const keepSelf = f.roots === null && !(term && f.mode === 'only')
  return { name: root.name, value: sum(children) + (keepSelf ? rootSelf : 0), children }
}
