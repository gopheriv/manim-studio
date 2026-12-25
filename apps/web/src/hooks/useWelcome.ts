import { useCallback, useEffect, useState } from 'react';

const KEY = 'manim-studio.welcomed';

/** Whether someone who has made nothing yet should see the way in: until they edit, open or save something, or hide it. */
export function useWelcome({ ready, started }: { ready: boolean; started: boolean }) {
  const [welcomed, setWelcomed] = useState(() => {
    try { return localStorage.getItem(KEY) !== null; } catch { return false; }
  });
  const remember = useCallback(() => {
    try { localStorage.setItem(KEY, '1'); } catch { /* storage is optional */ }
  }, []);
  useEffect(() => { if (ready && started) remember(); }, [ready, remember, started]);
  return {
    show: ready && !welcomed && !started,
    hide: useCallback(() => { remember(); setWelcomed(true); }, [remember]),
  };
}
