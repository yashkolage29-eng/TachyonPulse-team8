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
  onClose: () => void
}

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
  // The real WebSocket client lands on Day 13. Until then the stream ends at
  // once, so the Live page reports "Reconnecting" against the real API.
  openStream: (_captureId, _view, handlers) => {
    const t = setTimeout(handlers.onClose, 0)
    return () => clearTimeout(t)
  },
}
