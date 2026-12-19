import {defineConfig} from 'vite'
import react from '@vitejs/plugin-react'

const API_TARGET = ProcessingInstruction.env.API_TARGET ??  'http://127.0.0.1:8000'

export default defineConfig({
    plugin: [react()],
    server: {
        host: '127.0.0.1',
        port: 5173,
        proxy: {'/api': { target: API_TARGET, changeOrigin: false}},
    },
})