import { useCallback, useEffect, useLayoutEffect, useState } from 'react';

export type LayoutMode = 'stage' | 'split' | 'graph';
export type Drawer = 'blocks' | 'ask' | null;
export type Theme = 'dark' | 'light';
export type Workbench = { mode: LayoutMode; drawer: Drawer; theme: Theme; tracks: boolean; magnet: boolean; minimap: boolean };

const KEY = 'manim-studio.workbench';
const DEFAULTS: Workbench = { mode: 'split', drawer: null, theme: 'dark', tracks: true, magnet: true, minimap: false };

export function parseWorkbench(value: string | null): Workbench {
  if (!value) return DEFAULTS;
  try {
    const saved = JSON.parse(value) as Partial<Record<keyof Workbench, unknown>> | null;
    return {
      mode: saved?.mode === 'stage' || saved?.mode === 'graph' ? saved.mode : 'split',
      drawer: saved?.drawer === 'blocks' || saved?.drawer === 'ask' ? saved.drawer : null,
      theme: saved?.theme === 'light' ? 'light' : 'dark',
      tracks: saved?.tracks !== false,
      magnet: saved?.magnet !== false,
      minimap: saved?.minimap === true,
    };
  } catch {
    return DEFAULTS;
  }
}

/** How this browser shows the editor: layout, open drawer, theme and timeline switches. Never part of a project. */
export function useWorkbench() {
  const [workbench, setWorkbench] = useState<Workbench>(() => {
    try { return parseWorkbench(localStorage.getItem(KEY)); } catch { return DEFAULTS; }
  });
  const change = useCallback((patch: Partial<Workbench>) => setWorkbench((current) => ({ ...current, ...patch })), []);
  useEffect(() => {
    try { localStorage.setItem(KEY, JSON.stringify(workbench)); } catch { /* storage is optional */ }
  }, [workbench]);
  useLayoutEffect(() => { document.documentElement.dataset.theme = workbench.theme; }, [workbench.theme]);
  return { workbench, change };
}
