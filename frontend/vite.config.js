import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // The dashboard imports benchmark results straight from ../results.
  server: { fs: { allow: ['..'] } },
})
