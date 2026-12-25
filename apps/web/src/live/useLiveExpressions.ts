import { useCallback, useState } from 'react';
import type { LiveScene } from './scene';

export type LiveExpression = { id: string; source: string };
const LIMIT = 8;
const keyOf = (projectId: string, sceneId: string) => `manim-studio.live:${projectId}:${sceneId}`;

export function defaultExpressions(scene: LiveScene): LiveExpression[] {
  if (!scene.curve || !scene.trackers.length) return [];
  const symbol = scene.trackers.find((tracker) => tracker.id === scene.secant?.trackerId)?.symbol ?? scene.trackers[0].symbol;
  return [
    { id: 'value', source: `f(${symbol})` },
    ...(scene.secant ? [{ id: 'slope', source: `slope = (f(${symbol}+h)-f(${symbol}))/h` }] : []),
  ];
}

function read(key: string): LiveExpression[] | null {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(key) ?? 'null');
    if (!Array.isArray(saved)) return null;
    return saved.filter((item): item is string => typeof item === 'string').slice(0, LIMIT).map((source, index) => ({ id: `saved-${index}`, source }));
  } catch {
    return null;
  }
}

/** The expressions shown under the stage. They belong to this browser, not to the project. */
export function useLiveExpressions(projectId: string, sceneId: string, scene: LiveScene) {
  const key = keyOf(projectId, sceneId);
  const [own, setOwn] = useState<{ key: string; items: LiveExpression[] | null }>(() => ({ key, items: read(key) }));
  const items = own.key === key ? own.items : read(key);
  if (own.key !== key) setOwn({ key, items });
  const expressions = items ?? defaultExpressions(scene);
  const change = useCallback((next: LiveExpression[]) => {
    const kept = next.slice(0, LIMIT);
    setOwn({ key, items: kept });
    try { localStorage.setItem(key, JSON.stringify(kept.map((item) => item.source))); } catch { /* storage is optional */ }
  }, [key]);
  return { expressions, change, full: expressions.length >= LIMIT };
}
