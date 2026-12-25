import { lazy, type ComponentType } from 'react';

const PAUSES_MS = [250, 1000];

/** Loads a part of the app, and tries again when the connection fails for a moment. */
export async function loadAgain<T>(load: () => Promise<T>, pauses: readonly number[] = PAUSES_MS): Promise<T> {
  for (const pause of pauses) {
    try { return await load(); } catch { await new Promise((done) => setTimeout(done, pause)); }
  }
  return load();
}

/** `React.lazy` remembers a failed load for good, so one lost request would cost the panel until the page is reloaded. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- the same bound as React.lazy
export const lazyPanel = <T extends ComponentType<any>>(load: () => Promise<{ default: T }>) => lazy(() => loadAgain(load));
