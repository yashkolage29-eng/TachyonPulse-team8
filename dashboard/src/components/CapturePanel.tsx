import { useState, type ChangeEvent, type ChangeEventHandler, type Dispatch, type FormEvent, type SetStateAction } from 'react'
import { validateConfig, type CaptureConfig, type ConfigErrors } from '../contracts'

interface Props {
  active: boolean // a capture is queued/running/stopping
  starting: boolean
  cpuModeSupported: boolean
  onStart: (config: CaptureConfig) => void
  onStop: () => void
  config: CaptureConfig
  onChange: Dispatch<SetStateAction<CaptureConfig>>
}

const DURATIONS = [5, 10, 30, 60]

export function CapturePanel({ active, starting, cpuModeSupported, onStart, onStop, config, onChange }: Props) {
  const [errors, setErrors] = useState<ConfigErrors>({})
  const locked = active || starting

  const set = <K extends keyof CaptureConfig>(key: K, value: CaptureConfig[K]) =>
    onChange((c) => ({ ...c, [key]: value }))
  const num = (key: 'pid' | 'sample_rate_hz' | 'duration_s' | 'blocker_threshold_ms') =>
    (e: ChangeEvent<HTMLInputElement>) => set(key, Number(e.target.value.replace(/\D/g, '')))

  const submit = (e: FormEvent) => {
    e.preventDefault()
    const found = validateConfig(config)
    setErrors(found)
    if (Object.keys(found).length === 0) onStart(config)
  }

  const field = (key: keyof ConfigErrors, label: string, width: number, onInput: ChangeEventHandler<HTMLInputElement>) => (
    <label className="field">
      <span>{label}</span>
      <input
        className="input mono"
        style={{ width }}
        inputMode="numeric"
        value={config[key] === 0 ? '' : String(config[key])}
        onChange={onInput}
        disabled={locked}
        aria-invalid={errors[key] ? true : undefined}
        aria-describedby={errors[key] ? `${key}-error` : undefined}
      />
      {errors[key] && (
        <span id={`${key}-error`} className="field-error">
          {errors[key]}
        </span>
      )}
    </label>
  )

  return (
    <form className="capture-bar" onSubmit={submit} aria-label="Capture configuration">
      <div role="group" aria-label="Duration" className="pills">
        {DURATIONS.map((d) => (
          <button
            type="button"
            key={d}
            className="pill"
            aria-pressed={config.duration_s === d}
            disabled={locked}
            onClick={() => set('duration_s', d)}
          >
            {d}s
          </button>
        ))}
      </div>
      {field('pid', 'Target PID', 110, num('pid'))}
      {field('sample_rate_hz', 'Rate · Hz', 90, num('sample_rate_hz'))}
      {field('duration_s', 'Duration · s', 80, num('duration_s'))}
      {field('blocker_threshold_ms', 'Threshold · ms', 90, num('blocker_threshold_ms'))}
      <div className="field">
        <span>Mode</span>
        <div role="group" aria-label="Mode" className="pills">
          <button type="button" className="pill" aria-pressed={config.mode === 'wall'} disabled={locked} onClick={() => set('mode', 'wall')}>
            Wall
          </button>
          <button
            type="button"
            className="pill"
            aria-pressed={config.mode === 'cpu'}
            disabled={locked || !cpuModeSupported}
            title={cpuModeSupported ? undefined : 'CPU mode is not supported by this backend'}
            onClick={() => set('mode', 'cpu')}
          >
            CPU
          </button>
        </div>
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={config.include_async}
          disabled={locked}
          onChange={(e) => set('include_async', e.target.checked)}
        />
        Include async tasks
      </label>
      <span className="spacer" />
      {active ? (
        <button type="button" className="btn btn-stop" onClick={onStop}>
          Stop
        </button>
      ) : (
        <button type="submit" className="btn btn-primary" disabled={starting}>
          {starting ? 'Starting…' : 'New capture'}
        </button>
      )}
    </form>
  )
}
