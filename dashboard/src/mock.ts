// In-browser stand-in for P1's API, used with `npm run dev:mock` until the
// real /api/v1 exists. Same Api interface, so nothing else changes.
// Demo PIDs: 1 -> ATTACH_DENIED, 99999 -> TARGET_NOT_FOUND, anything else works.

import { ApiError, type Api } from './api'
import type { BlockerFinding, CaptureConfig, CaptureSummary, ProfileNode, StackKind } from './contracts'

const THREAD_FOLDED: [string, number][] = [
  ['BaseEventLoop.run_forever (asyncio/base_events.py:683);blocked (simulator/app.py:63);blocked_request (simulator/workloads.py:63);load_report (simulator/workloads.py:68);hidden_blocker (simulator/workloads.py:72);time.sleep', 522],
  ['BaseEventLoop.run_forever (asyncio/base_events.py:683);cpu (simulator/app.py:54);cpu_request (simulator/workloads.py:49);sum_of_squares (simulator/workloads.py:56)', 200],
  ['BaseEventLoop.run_forever (asyncio/base_events.py:683);BaseEventLoop._run_once (asyncio/base_events.py:1949);EpollSelector.select (selectors.py:451)', 178],
  ['Thread._bootstrap (threading.py:1012);thread_worker (simulator/workloads.py:86)', 104],
]

const TASK_FOLDED: [string, number][] = [
  ['blocked (simulator/app.py:63);blocked_request (simulator/workloads.py:63);load_report (simulator/workloads.py:68);hidden_blocker (simulator/workloads.py:72);time.sleep', 522],
  ['normal (simulator/app.py:49);normal_request (simulator/workloads.py:35);load_data (simulator/workloads.py:40);asyncio.sleep (asyncio/tasks.py:702)', 330],
  ['normal (simulator/app.py:49);normal_request (simulator/workloads.py:35);query_backend (simulator/workloads.py:44);asyncio.sleep (asyncio/tasks.py:702)', 310],
  ['cpu (simulator/app.py:54);cpu_request (simulator/workloads.py:49);sum_of_squares (simulator/workloads.py:56)', 200],
  ['threaded (simulator/app.py:19);threaded_request (simulator/workloads.py:76);run_in_executor (asyncio/base_events.py:869)', 248],
]

function fromFolded(lines: [string, number][]): ProfileNode {
  const root: ProfileNode = { name: 'all', value: 0, children: [] }
  for (const [stack, count] of lines) {
    root.value += count
    let node = root
    for (const name of stack.split(';')) {
      let child = node.children.find((c) => c.name === name)
      if (!child) {
        child = { name, value: 0, children: [] }
        node.children.push(child)
      }
      child.value += count
      node = child
    }
  }
  return root
}

const frame = (function_name: string, file_path: string | null, line_number: number | null) => ({
  function_name,
  file_path,
  line_number,
})

const FINDINGS: BlockerFinding[] = [
  {
    finding_id: 'f-1',
    thread_id: '140213',
    task_id: 'task-17',
    frames: [
      frame('blocked', 'simulator/app.py', 63),
      frame('blocked_request', 'simulator/workloads.py', 63),
      frame('load_report', 'simulator/workloads.py', 68),
      frame('hidden_blocker', 'simulator/workloads.py', 72),
    ],
    first_seen_ns: 4_211_000_000,
    last_seen_ns: 4_261_400_000,
    observed_span_ns: 50_400_000,
    confidence: 'suspected',
    evidence: '6 consecutive running samples with a matching stack; no gap above 2x the sample interval.',
  },
  {
    finding_id: 'f-2',
    thread_id: '140213',
    task_id: 'task-22',
    frames: [
      frame('cpu', 'simulator/app.py', 54),
      frame('cpu_request', 'simulator/workloads.py', 49),
      frame('sum_of_squares', 'simulator/workloads.py', 56),
    ],
    first_seen_ns: 7_902_000_000,
    last_seen_ns: 7_933_000_000,
    observed_span_ns: 31_000_000,
    confidence: 'suspected',
    evidence: 'CPU-bound loop held the event loop across 4 samples; above the threshold.',
  },
]

interface MockCapture {
  summary: CaptureSummary
  startedMs: number
  stoppedMs: number | null
}

const captures = new Map<string, MockCapture>()
const delay = (ms: number) => new Promise((r) => setTimeout(r, ms))

function current(c: MockCapture): CaptureSummary {
  const s = c.summary
  if (s.status === 'failed' || s.status === 'cancelled' || s.status === 'completed') return s
  const now = Date.now()
  const elapsedS = (now - c.startedMs) / 1000
  const done = elapsedS >= s.config.duration_s
  const ticks = Math.min(elapsedS, s.config.duration_s) * s.config.sample_rate_hz * 0.987
  c.summary = {
    ...s,
    status: done ? 'completed' : 'running',
    started_at: s.started_at ?? new Date(c.startedMs).toISOString(),
    finished_at: done ? new Date(c.startedMs + s.config.duration_s * 1000).toISOString() : null,
    sample_count: Math.round(ticks),
    effective_sample_rate_hz: done ? 98.7 : null,
    dropped_sample_count: done ? 0 : null,
  }
  return c.summary
}

function find(id: string): MockCapture {
  const c = captures.get(id)
  if (!c) throw new ApiError('CAPTURE_NOT_FOUND', 'No capture with that ID', false, 404)
  return c
}

export const mockApi: Api = {
  async startCapture(config: CaptureConfig) {
    await delay(250)
    if (config.pid === 1) throw new ApiError('ATTACH_DENIED', 'Target cannot be read', false, 403)
    if (config.pid === 99999)
      throw new ApiError('TARGET_NOT_FOUND', 'No process with that PID', true, 404)
    const capture_id = crypto.randomUUID()
    const summary: CaptureSummary = {
      capture_id,
      config,
      status: 'queued',
      created_at: new Date().toISOString(),
      started_at: null,
      finished_at: null,
      sample_count: 0,
      dropped_sample_count: null,
      effective_sample_rate_hz: null,
      capabilities: { thread_stacks: true, async_stacks: true, task_identity: true, cpu_mode: false },
      warnings: ['Sample rate is requested, not guaranteed.'],
      error: null,
    }
    captures.set(capture_id, { summary, startedMs: Date.now(), stoppedMs: null })
    return summary
  },
  async getCapture(id) {
    await delay(80)
    return current(find(id))
  },
  async stopCapture(id) {
    await delay(120)
    const c = find(id)
    const s = current(c)
    if (s.status === 'running' || s.status === 'queued') {
      c.stoppedMs = Date.now()
      c.summary = { ...s, status: 'cancelled', finished_at: new Date().toISOString(), dropped_sample_count: 0 }
    }
    return c.summary
  },
  async getProfile(id, view: StackKind) {
    await delay(200)
    const s = current(find(id))
    if (s.status !== 'completed' && s.status !== 'cancelled')
      throw new ApiError('PROFILE_NOT_READY', 'Profile is available after the capture ends', true, 409)
    return fromFolded(view === 'thread' ? THREAD_FOLDED : TASK_FOLDED)
  },
  async getFindings(id) {
    await delay(150)
    find(id)
    return FINDINGS
  },
  foldedUrl: () => '#',
}
