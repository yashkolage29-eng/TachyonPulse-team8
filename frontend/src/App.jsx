import { useState } from 'react'
import './App.css'

const flameData = [
  { name: 'main', width: 100, color: '#ff9f43', time: '2.4s' },
  { name: 'handle_request', width: 82, color: '#feca57', time: '1.9s' },
  { name: 'json.loads (BLOCKER)', width: 64, color: '#ff6b6b', time: '1.5s' },
  { name: 'db_query', width: 45, color: '#48dbfb', time: '0.9s' },
  { name: 'render_template', width: 30, color: '#1dd1a1', time: '0.6s' },
]

const blockers = [
  { fn: 'json.loads', file: 'app.py:42', time: '1.5s', percent: '62%' },
  { fn: 'time.sleep', file: 'utils.py:18', time: '0.8s', percent: '33%' },
  { fn: 'db_query', file: 'db.py:90', time: '0.4s', percent: '18%' },
]

const logs = [
  { time: '14:22:10', msg: 'Sampler connected to PID 12345' },
  { time: '14:22:12', msg: '120 samples collected' },
  { time: '14:22:14', msg: 'Blocker detected: json.loads (1.5s)' },
  { time: '14:22:16', msg: 'Flamegraph updated' },
]

function App() {
  const [pid, setPid] = useState('12345')
  const [connected, setConnected] = useState(true)

  return (
    <div className="dashboard">
      {/* TOP BAR */}
      <header className="topbar">
        <div>
          <h1>⚡ TachyonPulse</h1>
          <p>Live Python Profiler - Team 8</p>
        </div>
        <div className="top-controls">
          <input
            value={pid}
            onChange={(e) => setPid(e.target.value)}
            placeholder="Enter PID"
          />
          <button onClick={() => setConnected(!connected)}>
            {connected ? 'Disconnect' : 'Connect'}
          </button>
          <span className={connected ? 'dot green' : 'dot red'}></span>
          <span>{connected ? 'LIVE' : 'OFFLINE'}</span>
        </div>
      </header>

      {/* STATS */}
      <div className="stats">
        <div className="card"><span>CPU Usage</span><h2>68%</h2></div>
        <div className="card"><span>Total Samples</span><h2>1,240</h2></div>
        <div className="card"><span>Blockers Found</span><h2>3</h2></div>
        <div className="card"><span>Avg Latency</span><h2>2.4s</h2></div>
      </div>

      <div className="main-grid">
        {/* FLAMEGRAPH */}
        <div className="panel flame-panel">
          <h3>🔥 Live Flamegraph</h3>
          <p className="sub">Width = Time spent | Red = Blocker</p>
          <div className="flame">
            {flameData.map((f) => (
              <div key={f.name} className="flame-bar" style={{ width: `${f.width}%`, background: f.color }}>
                <span>{f.name}</span>
                <b>{f.time}</b>
              </div>
            ))}
          </div>
          <div className="legend">
            <span>🟥 Blocker</span><span>🟧 High Time</span><span>🟦 Normal</span>
          </div>
        </div>

        {/* RIGHT SIDE */}
        <div className="right-col">
          <div className="panel">
            <h3>🚨 Top Blockers</h3>
            <table>
              <thead><tr><th>Function</th><th>Time</th><th>%</th></tr></thead>
              <tbody>
                {blockers.map((b) => (
                  <tr key={b.fn}><td>{b.fn}<br /><small>{b.file}</small></td><td>{b.time}</td><td>{b.percent}</td></tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="panel">
            <h3>📡 Live Feed</h3>
            {logs.map((l, i) => (
              <p key={i} className="log"><span>{l.time}</span> {l.msg}</p>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

export default App