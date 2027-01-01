// Wire types for HTTP API v1. Mirrors src/tachyonpulse/contracts.py on main.
// Keys stay snake_case exactly as the API sends them. If contracts.py
// changes, change this file in the same PR.

export const SCHEMA_VERSION = 1

export type Mode = 'wall' | 'cpu'
export type StackKind = 'thread' | 'task'
export type TaskState = 'running' | 'suspended' | 'unknown'
export type CaptureStatus = 
    | 'queued'
    | 'running'
    | 'stopping'
    | 'completed'
    | 'cancelled'
    | 'failed'

export type Confidence = 'suspected' | 'confirmed'

export const TERMINAL_STATUSES: ReadonlySet<CaptureStatus> = new Set([
    'completed',
    'cancelled',
    'failed',
])

export interface CaptureConfig {
    pid: number
    sample_rate_hz: number
    duration_s: number
    mode: Mode
    include_async: boolean
    blocker_threshold_ms: number
}

export interface Frame{
    function_name: string
    file_path: string | null
    line_number: number | null
}

export interface Capabilities {
    thread_stacks: boolean
    async_stacks: boolean
    task_identity: boolean
    cpu_mode: boolean
}

export interface ErrorDetail {
    code: string
    message: string
    retryable: boolean
}

export interface BlockerFinding {
    finding_id: string
    thread_id: string
    task_id: string | null
    frames: Frame[]
    first_seen_ns: number
    last_seen_ns: number
    observed_span_ns: number
    confidence: Confidence
    evidence: string
}

export interface CaptureSummary {
    capture_id: string
    config: CaptureConfig
    status: CaptureStatus
    created_at: string // UTC ISO 8601
    started_at: string | null
    finished_at: string | null
    sample_count: number // stack records, not sampling ticks
    dropped_sample_count: number | null
    effective_sample_rate_hz: number | null
    capabilities: Capabilities | null
    warnings: string[]
    error: ErrorDetail | null
}

export interface ProfileNode {
    name: string
    value: number
    children: ProfileNode[]
}

// POST /api/v1/comparisons. Mirrors Comparison and StackDelta in
// src/tachyonpulse/contracts.py and docs/comparison-contract.md.
export interface ComparisonRequest {
    baseline_capture_id: string
    candidate_capture_id: string
    view: StackKind
}

// One stack counted in both captures. Shares are fractions of each
// capture's samples in the view (0..1), so delta_share * 100 is percentage
// points. Sample share, not CPU time.
export interface StackDelta {
    frames: Frame[] // root -> leaf, line_number always null
    baseline_count: number // 0: not seen in the baseline
    candidate_count: number
    baseline_share: number
    candidate_share: number
    delta_share: number // candidate_share - baseline_share; > 0 means grew
}

export interface Comparison {
    baseline_capture_id: string
    candidate_capture_id: string
    view: StackKind
    mode: Mode
    baseline_samples: number // samples in this view, not in the capture
    candidate_samples: number
    stacks: StackDelta[] // biggest |delta_share| first
    schema_version: number
}

// WS /api/v1/captures/{capture_id}/stream?view=: a full profile snapshot
// every 2 s, then one summary event when the capture reaches a terminal
// status. Not a draft: mirrors src/tachyonpulse/api/stream.py and
// docs/websocket-stream-contract.md on main. Sequence restarts at 1 on
// each connection.
export type StreamEvent =
    | { type: 'profile'; sequence: number; capture_id: string; view: StackKind; profile: ProfileNode }
    | { type: 'summary'; sequence: number; capture_id: string; summary: CaptureSummary }

export const DEFAULT_CONFIG: CaptureConfig = {
    pid : 0,
    sample_rate_hz: 100,
    duration_s: 10,
    mode: 'wall',
    include_async: true,
    blocker_threshold_ms: 20,
}

export type ConfigErrors = Partial<Record<keyof CaptureConfig, string>>

// Same limits as CaptureConfig.__post_init__. The server still validates;
// this only saves a round trip and shows the message next to the field.

export function validateConfig(c: CaptureConfig): ConfigErrors {
    const errors: ConfigErrors = {}
    const int = (n: number) => Number.isInteger(n)
    if(!int(c.pid) || c.pid <= 0) errors.pid = 'PID must be a positive integer'
    if (!int(c.sample_rate_hz) || c.sample_rate_hz < 1 || c.sample_rate_hz > 1000)
        errors.sample_rate_hz = 'Between 1 and 1000 Hz'
    if(!int(c.duration_s) || c.duration_s < 1 || c.duration_s > 60)
        errors.duration_s = 'Between 1 and 60 s'
    if(!int(c.blocker_threshold_ms) || c.blocker_threshold_ms < 1 || c.blocker_threshold_ms > 10000)
        errors.blocker_threshold_ms = 'Between 1 and 10000 ms'
    return errors
}