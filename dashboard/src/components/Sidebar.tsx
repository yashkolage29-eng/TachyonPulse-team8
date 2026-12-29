import type { ReactNode } from 'react'

// The first four scroll within the capture page; live and compare are pages.
export type Section = 'overview' | 'flamegraph' | 'findings' | 'captures' | 'live' | 'compare'

interface Props {
  active: Section
  onNavigate: (s: Section) => void
  pid: number | null
}

const ITEMS: { id: Section; label: string; icon: ReactNode }[] = [
  {
    id: 'overview',
    label: 'Overview',
    icon: (
      <g fill="currentColor">
        <circle cx="5" cy="5" r="2.2" />
        <circle cx="13" cy="5" r="2.2" />
        <circle cx="5" cy="13" r="2.2" />
        <circle cx="13" cy="13" r="2.2" />
      </g>
    ),
  },
  { id: 'flamegraph', label: 'Flamegraph', icon: <path d="M2 15h14M3 11h12M5 7h8M7 3h4" /> },
  { id: 'findings', label: 'Findings', icon: <path d="M9 2l7 13H2zM9 7v4M9 13v.5" /> },
  { id: 'captures', label: 'Captures', icon: <path d="M9 2a7 7 0 1 0 0 14A7 7 0 0 0 9 2zM9 5v4l3 2" /> },
  { id: 'live', label: 'Live', icon: <path d="M1 9h4l2-5 4 10 2-5h4" /> },
  { id: 'compare', label: 'Compare', icon: <path d="M6 3v12M12 3v12M3 6l3-3 3 3M9 12l3 3 3-3" /> },
]

export function Sidebar({ active, onNavigate, pid }: Props) {
  return (
    <aside className="sidebar">
      <div className="brand">
        <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
          <circle cx="11" cy="11" r="4" fill="#4CC45A" />
          <circle cx="11" cy="11" r="9" fill="none" stroke="#4CC45A" strokeOpacity=".4" strokeWidth="1.5" />
        </svg>
        <b>TachyonPulse</b>
      </div>
      <nav aria-label="Sections">
        {ITEMS.map((item) => (
          <button
            key={item.id}
            className="nav"
            aria-current={active === item.id ? 'page' : undefined}
            onClick={() => onNavigate(item.id)}
          >
            <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6">
              {item.icon}
            </svg>
            {item.label}
          </button>
        ))}
      </nav>
      <div className="target">
        <span className="target-dot">
          <span className={pid ? 'live' : undefined} />
        </span>
        <span>
          <b>{pid ? 'Attached target' : 'No target'}</b>
          <span className="mono muted">{pid ? `PID ${pid} · 127.0.0.1` : 'Enter a PID to start'}</span>
        </span>
      </div>
    </aside>
  )
}
