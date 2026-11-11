import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { loadEnv } from 'vite';
import { fileURLToPath } from 'node:url';

const repositoryRoot = fileURLToPath(new URL('../..', import.meta.url));

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, repositoryRoot, '');
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: { '/api': process.env.MANIM_STUDIO_API_TARGET ?? env.MANIM_STUDIO_API_TARGET ?? 'http://127.0.0.1:8000' },
    },
  };
});
