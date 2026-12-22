import {defineConfig, loadEnv} from 'vite'
import tailwind from '@tailwindcss/vite'

export default defineConfig(({command, mode}) => {
  if (command === 'build' && process.env.VERCEL === '1') {
    const api = loadEnv(mode, process.cwd(), 'VITE_').VITE_API_URL
    const url = api ? URL.parse(api) : null
    if (!url || url.protocol !== 'https:' || !/^\/api\/?$/.test(url.pathname)
        || url.username || url.password || url.search || url.hash
        || ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
      throw new Error('Configure VITE_API_URL as the public HTTPS endpoint ending in /api')
    }
  }
  return {plugins:[tailwind()],server:{port:5185,strictPort:true}}
})
