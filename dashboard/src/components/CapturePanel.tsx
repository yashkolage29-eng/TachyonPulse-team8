import {useState, type ChangeEvent, type ChangeEventHandler, type Dispatch, type FormEvent, type SetStateAction} from 'react'
import { validateConfig, type CaptureConfig, type ConfigeErrors } from '../contracts'

inetface Props {
    active: boolean
    starting: boolean
    cpuModeSupported: boolean
    onStart: (config: CaptureConfig) => void
    onStop: () => void
    config: CaptureConfig
    onChange: Dispatch<SetStateAction<CaptureConfig>>
}

const DURATIONS = [5, 10, 30, 60]

export function CapturePanel({active, starting, cpuModeSupported, onStart, onStop, config, onChange}: Props) {
    const [errors, setErrors] = useState<ConfigError>({})
    const locked = active || starting

    
}