// Typed HTTP client for /api/v1 (docs/design.md §6) and error normalization.
// Every failure becomes an ApiError so components only handle one shape.

import type {
  BlockerFinding,
  CaptureConfig,
  CaptureSummary,
  ComparisonRequest,
  ComparisonResult,
  ErrorDetail,
  ProfileNode,
  StackKind,
  StreamEvent,
} from './contracts'

// Callbacks for one stream connection. onClose fires once, when the
// connection ends for any reason other than the caller closing it.
export interface StreamHandlers {
  onOpen: () => void
  onEvent: (event: StreamEvent) => void
  onClose: (code?: number) => void // WebSocket close code, when there is one
}

// The server closes with this for a bad capture ID or view
// (docs/websocket-stream-contract.md): retrying cannot help.
export const CLOSE_POLICY_VIOLATION = 1008

export class ApiError extends Error {
  readonly code: string
  readonly retryable: boolean
  readonly status: number

  constructor(code: string, message: string, retryable: boolean, status: number) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.retryable = retryable
    this.status = status
  }
}

export function isAbort(e: unknown): boolean {
  return e instanceof DOMException && e.name === 'AbortError'
}

export function toApiError(e: unknown): ApiError {
  if (e instanceof ApiError) return e
  return new ApiError('INTERNAL_ERROR', 'Something went wrong in the dashboard.', false, 0)
}

export interface Api {
  startCapture(config: CaptureConfig): Promise<CaptureSummary>
  getCapture(id: string, signal?: AbortSignal): Promise<CaptureSummary>
  stopCapture(id: string): Promise<CaptureSummary>
  getProfile(id: string, view: StackKind, signal?: AbortSignal): Promise<ProfileNode>
  getFindings(id: string, signal?: AbortSignal): Promise<BlockerFinding[]>
  compare(req: ComparisonRequest, signal?: AbortSignal): Promise<ComparisonResult>
  foldedUrl(id: string, view: StackKind): string
  // Opens WS /captures/{id}/stream. Returns a function that closes it.
  openStream(id: string, view: StackKind, handlers: StreamHandlers): () => void
}

const BASE = '/api/v1'

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let res: Response
  try {
    res = await fetch(BASE + path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...init.headers },
    })
  } catch (e) {
    if (isAbort(e)) throw e
    throw new ApiError(
      'NETWORK_ERROR',
      'Cannot reach the TachyonPulse API. Is it running on 127.0.0.1?',
      true,
      0,
    )
  }
  if (!res.ok) {
    let detail: ErrorDetail | undefined
    try {
      const body = (await res.json()) as { error?: ErrorDetail }
      detail = body.error
    } catch {
      // Body was not the JSON error envelope; fall through to a generic error.
    }
    throw new ApiError(
      detail?.code ?? 'INTERNAL_ERROR',
      detail?.message ?? `Request failed (HTTP ${res.status})`,
      detail?.retryable ?? false,
      res.status,
    )
  }
  return (await res.json()) as T
}

const id = (captureId: string) => encodeURIComponent(captureId)

export const httpApi: Api = {
  startCapture: (config) =>
    request<CaptureSummary>('/captures', { method: 'POST', body: JSON.stringify(config) }),
  getCapture: (captureId, signal) =>
    request<CaptureSummary>(`/captures/${id(captureId)}`, { signal }),
  stopCapture: (captureId) =>
    request<CaptureSummary>(`/captures/${id(captureId)}/stop`, { method: 'POST' }),
  getProfile: (captureId, view, signal) =>
    request<ProfileNode>(`/captures/${id(captureId)}/profile?view=${view}`, { signal }),
  getFindings: async (captureId, signal) =>
    (await request<{ findings: BlockerFinding[] }>(`/captures/${id(captureId)}/findings`, { signal }))
      .findings,
  compare: (req, signal) =>
    request<ComparisonResult>('/comparisons', { method: 'POST', body: JSON.stringify(req), signal }),
  foldedUrl: (captureId, view) => `${BASE}/captures/${id(captureId)}/folded?view=${view}`,
  openStream: (captureId, view, handlers) => {
    // Same origin as the page: Vite proxies /api (ws too) to the API in dev.
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
    const ws = new WebSocket(`${scheme}://${location.host}${BASE}/captures/${id(captureId)}/stream?view=${view}`)
    ws.onopen = handlers.onOpen
    ws.onmessage = (msg) => {
      const event = parseStreamEvent(msg.data)
      if (event) handlers.onEvent(event)
      else console.warn('TachyonPulse: ignored a malformed stream message')
    }
    // onerror is always followed by onclose, so onClose fires once.
    ws.onclose = (e) => handlers.onClose(e.code)
    return () => {
      ws.onopen = ws.onmessage = ws.onclose = null
      ws.close()
    }
  },
}

const isProfileNode = (n: unknown): n is ProfileNode => {
  const p = n as ProfileNode
  return (
    typeof p === 'object' &&
    p !== null &&
    typeof p.name === 'string' &&
    typeof p.value === 'number' &&
    Array.isArray(p.children) &&
    p.children.every(isProfileNode)
  )
}

// The stream is untrusted input: drop anything that is not a StreamEvent
// rather than hand a half-shaped object to the flamegraph.
function parseStreamEvent(data: unknown): StreamEvent | null {
  if (typeof data !== 'string') return null
  let e: Record<string, unknown> | null
  try {
    e = JSON.parse(data)
  } catch {
    return null
  }
  if (typeof e !== 'object' || e === null) return null
  if (typeof e.sequence !== 'number' || typeof e.capture_id !== 'string') return null
  if (e.type === 'profile' && (e.view === 'thread' || e.view === 'task') && isProfileNode(e.profile))
    return e as StreamEvent
  if (e.type === 'summary' && typeof e.summary === 'object' && e.summary !== null) return e as StreamEvent
  return null
}
