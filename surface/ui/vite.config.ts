import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// Local development only. A built dashboard is served by any static server that
// also forwards /api/team/* to the Team API (see the Caddyfile next to this file).
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', '');
  const teamApi = env.TEAM_API_URL || 'http://127.0.0.1:8799';
  return {
    plugins: [tailwindcss(), react()],
    server: {
      port: 3012,
      proxy: {
        '/api/team': { target: teamApi, changeOrigin: true },
      },
    },
  };
});
