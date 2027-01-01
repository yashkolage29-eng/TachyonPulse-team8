import type { BlockerFinding, CaptureSummary, Frame } from "./contracts";

export const nsToMs = (ns: number) => ns / 1_000_000
export const fmtMs = (ms: number) => `${ms.toFixed(1)} ms`
export const fmtInt = (n: number) => Math.round(n).toLocaleString('en-US')

// Assumed profile label format: "function_name(file_path: line_number)".
// Confirm with P1's profiles/aggregate.py; flamegraph colouring and
// "Show in flamegraph" match on this string.
export function frameLabel(f: Frame): string {
    if(!f.file_path) return f.function_name
    const line = f.line_number == null ? '' : `:${f.line_number}`
    return `${f.function_name} (${f.file_path}${line})`
}

// Plain, case-insensitive substring match on a frame label, so a term can
// name a function or a file. Not a regex: typed text like "run(" is literal.
export function matchesLabel(label: string, term: string): boolean {
    return term !== '' && label.toLowerCase().includes(term.toLowerCase())
}

export function frameLocation(f: Frame): string {
    if(!f.file_path) return 'built-in'
    return f.line_number == null ? f.file_path : `${f.file_path}:${f.line_number}`
}

export const leafFrame = (f: BlockerFinding): Frame => f.frames[f.frames.length - 1]

// Seconds the capture has run so far (or ran in total), from wallclock timestamps.
export function elapsedSeconds(s: CaptureSummary, nowMs: number): number | null {
    if (!s.started_at) return null
    const start = Date.parse(s.started_at)
    const end = s.finished_at ? Date.parse(s.finished_at) : nowMs
    return Math.max(0, (end - start) / 1000)
}

export function timeAgo(iso: string, nowMs: number): string {
    const s = Math.max(0, Math.round((nowMs - Date.parse(iso)) / 1000))
    if (s < 60) return `${s}s ago`
    const m = Math.floor(s / 60)
    if(m < 60) return `${m}m ${s % 60}s ago`
    return `${Math.floor(m / 60)}h ${m % 60}m ago`
}