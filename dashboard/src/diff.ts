// Turns a Comparison (POST /api/v1/comparisons) into what the Compare page
// draws: a flamegraph tree that knows both captures' counts, per-function
// changes, and the colour for a change. Pure functions, no React.
//
// Every number here is a share of samples in percentage points (pp), never
// raw counts: the two captures can differ in length and sample rate.

import type { Comparison, ProfileNode, StackDelta } from './contracts'
import { frameLabel } from './format'

// Below this many pp a change is noise: drawn grey, never a regression.
export const NOISE_PP = 0.5

// Which capture sets frame widths. B by default; A shows stacks that
// disappeared in B, which have no width in B's graph.
export type WidthSide = 'candidate' | 'baseline'

export interface DiffNode extends ProfileNode {
  base: number // samples in A through this frame (inclusive)
  cand: number // samples in B through this frame (inclusive)
  delta: number // B share - A share of this frame's subtree, in pp
  children: DiffNode[]
}

export interface FunctionDelta {
  name: string // frame label without line number
  baseline: number // % of A's samples where this function is the leaf
  candidate: number
  delta: number // pp
}

const node = (name: string): DiffNode => ({ name, value: 0, base: 0, cand: 0, delta: 0, children: [] })

export function buildDiffTree(cmp: Comparison, side: WidthSide): DiffNode {
  const root = node('all')
  for (const s of cmp.stacks) {
    root.base += s.baseline_count
    root.cand += s.candidate_count
    let at = root
    for (const f of s.frames) {
      const name = frameLabel(f)
      let child = at.children.find((c) => c.name === name)
      if (!child) {
        child = node(name)
        at.children.push(child)
      }
      child.base += s.baseline_count
      child.cand += s.candidate_count
      at = child
    }
  }
  const finish = (n: DiffNode) => {
    n.value = side === 'candidate' ? n.cand : n.base
    n.delta = 100 * (n.cand / (cmp.candidate_samples || 1) - n.base / (cmp.baseline_samples || 1))
    // Frames with no width on this side would only add empty d3 nodes.
    n.children = n.children.filter((c) => (side === 'candidate' ? c.cand : c.base) > 0)
    n.children.forEach(finish)
  }
  finish(root)
  return root
}

// Self time per function: a stack's share goes to its leaf frame. The same
// function under different callers adds up, so a regression shows once.
export function byFunction(stacks: StackDelta[]): FunctionDelta[] {
  const rows = new Map<string, FunctionDelta>()
  for (const s of stacks) {
    const leaf = s.frames[s.frames.length - 1]
    const name = leaf ? frameLabel(leaf) : '(empty stack)'
    const row = rows.get(name) ?? { name, baseline: 0, candidate: 0, delta: 0 }
    row.baseline += 100 * s.baseline_share
    row.candidate += 100 * s.candidate_share
    row.delta += 100 * s.delta_share
    rows.set(name, row)
  }
  return [...rows.values()].sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta) || a.name.localeCompare(b.name))
}

// Functions whose self share grew by NOISE_PP or more. Client-side rule until
// P1's function-level regression detection is on the API.
export function regressions(rows: FunctionDelta[]): FunctionDelta[] {
  return rows.filter((r) => r.delta >= NOISE_PP)
}

// Root -> leaf frames of the biggest stack ending in `name`, for zooming.
export function pathTo(stacks: StackDelta[], name: string): StackDelta['frames'] | null {
  let best: StackDelta | null = null
  for (const s of stacks) {
    const leaf = s.frames[s.frames.length - 1]
    if (leaf && frameLabel(leaf) === name && (!best || Math.abs(s.delta_share) > Math.abs(best.delta_share))) best = s
  }
  return best ? best.frames : null
}

// Red for growth, blue for shrinkage (safe for red-green colour blindness),
// grey inside the noise band. Strength scales with |delta| against the
// biggest change on screen, with a floor so small real changes still show.
const GREY = '#4A4A4A'
const RED: [number, number, number] = [240, 82, 79]
const BLUE: [number, number, number] = [106, 168, 255]
const BG: [number, number, number] = [58, 58, 58]

export function diffColor(delta: number, maxAbs: number): string {
  if (Math.abs(delta) < NOISE_PP) return GREY
  const t = 0.35 + 0.65 * Math.min(Math.abs(delta) / Math.max(maxAbs, NOISE_PP), 1)
  const to = delta > 0 ? RED : BLUE
  const mix = BG.map((c, i) => Math.round(c + (to[i] - c) * t))
  return `rgb(${mix.join(',')})`
}

export function maxAbsDelta(root: DiffNode): number {
  let max = 0
  // The root's delta is always ~0; only real frames count.
  const walk = (n: DiffNode) => n.children.forEach((c) => ((max = Math.max(max, Math.abs(c.delta))), walk(c)))
  walk(root)
  return max
}

export const fmtPp = (pp: number) => `${pp > 0 ? '+' : ''}${pp.toFixed(1)} pp`
