import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

const repositoryRoot = fileURLToPath(new URL('../..', import.meta.url));

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, repositoryRoot, '');
  return {
    plugins: [react()],
    build: {
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              {
                name: 'react-vendor',
                test: /[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/,
                priority: 30,
              },
              {
                name: 'xyflow',
                test: /[\\/]node_modules[\\/](@xyflow|d3-|internmap)[\\/]/,
                priority: 25,
              },
              {
                name: 'tanstack-query',
                test: /[\\/]node_modules[\\/]@tanstack[\\/]react-query[\\/]/,
                priority: 20,
              },
              {
                name: 'lucide-icons',
                test: /[\\/]node_modules[\\/]lucide-react[\\/]/,
                priority: 15,
              },
            ],
          },
        },
      },
    },
    server: {
      port: 5173,
      proxy: { '/api': process.env.MANIM_STUDIO_API_TARGET ?? env.MANIM_STUDIO_API_TARGET ?? 'http://127.0.0.1:8000' },
    },
  };
});
