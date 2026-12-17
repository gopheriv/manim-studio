import { defineConfig, loadEnv, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

const repositoryRoot = fileURLToPath(new URL('../..', import.meta.url));

/**
 * monaco-editor ships its own DOMPurify copy (vs/base/browser/dompurify) and imports it by a relative
 * path, so the root `overrides.dompurify` pin never reached the browser. Send Monaco's only import of
 * that copy to the `dompurify` package Monaco declares as a dependency, which the override pins.
 * Registered for both the build and the dev dependency optimizer, which resolves package-internal
 * relative imports itself and ignores `resolve.alias` for them. A production build fails if the
 * redirect never happened (for example, a Monaco upgrade moved the file), instead of silently
 * shipping the vendored copy again.
 */
function monacoUsesPinnedDomPurify({ requireInBuild = false } = {}): Plugin {
  const vendoredImporter = /[\\/]monaco-editor[\\/]esm[\\/]vs[\\/]base[\\/]browser[\\/]domSanitize\.js$/;
  let isBuild = false;
  let redirected = false;
  return {
    name: 'manim-studio:monaco-pinned-dompurify',
    enforce: 'pre',
    configResolved(config) {
      isBuild = config.command === 'build';
    },
    async resolveId(source, importer) {
      // Vite can append a version query (`?v=…`) to the importer id; match on the file path alone.
      if (source !== './dompurify/dompurify.js' || !importer || !vendoredImporter.test(importer.split('?')[0])) return null;
      const pinned = await this.resolve('dompurify', importer, { skipSelf: true });
      if (pinned) redirected = true;
      return pinned;
    },
    buildEnd(error) {
      if (requireInBuild && isBuild && !error && !redirected) {
        this.error("Monaco's vendored DOMPurify import was not redirected to the pinned `dompurify` package; update vite.config.ts.");
      }
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, repositoryRoot, '');
  return {
    plugins: [monacoUsesPinnedDomPurify({ requireInBuild: true }), react()],
    optimizeDeps: {
      rolldownOptions: { plugins: [monacoUsesPinnedDomPurify()] },
    },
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
