import { useEffect, useState } from 'react';
import type { SceneConfig } from './types';

/** Seconds as m:ss, the way a render's running time is shown. */
export function formatElapsed(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** Whole seconds since `startedAt` (a Date.now() value), updated every second; null when nothing is running. */
export function useElapsedSeconds(startedAt: number | null): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (startedAt == null) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [startedAt]);
  // Until the first tick `now` can predate the start; the clock then reads 0:00.
  return startedAt == null ? null : Math.max(0, Math.floor((now - startedAt) / 1000));
}

const PRESET_SIZES: Record<SceneConfig['quality'], [number, number]> = { preview: [854, 480], production: [1920, 1080] };

/** What an MP4 export of this scene will be: "480p" and "854×480 · 30 fps". Custom pixel sizes replace the preset. */
export function exportFormat(scene: Pick<SceneConfig, 'quality' | 'frameRate' | 'pixelWidth' | 'pixelHeight'>) {
  const [width, height] = scene.pixelWidth && scene.pixelHeight ? [scene.pixelWidth, scene.pixelHeight] : PRESET_SIZES[scene.quality];
  return { label: `${height}p`, detail: `${width}×${height} · ${scene.frameRate} fps` };
}
