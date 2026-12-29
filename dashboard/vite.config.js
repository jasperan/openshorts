import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const api = process.env.OPENSHORTS_API || 'http://127.0.0.1:5175'
const paths = ['/api', '/media', '/fonts', '/thumbnails', '/videos', '/gallery', '/video']

export default defineConfig({
  plugins: [react()],
  // The build goes into the Python package, which serves it.
  build: { outDir: '../openshorts/web', emptyOutDir: true },
  server: { port: 5173, proxy: Object.fromEntries(paths.map((path) => [path, api])) },
})
