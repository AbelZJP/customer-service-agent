import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({ plugins: [vue()], server: { host: '0.0.0.0', port: 6173, strictPort: true, proxy: { '/api': 'http://0.0.0.0:8001', '/health': 'http://0.0.0.0:8001', '/ws': { target: 'ws://0.0.0.0:8001', ws: true } } } })
