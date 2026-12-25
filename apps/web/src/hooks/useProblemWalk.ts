import { useCallback, useState } from 'react';
import { problemFocus, type HealthItem } from '../sceneHealth';
import type { ValidationIssue } from '../types';

export type ProblemWalk = { index: number; step: (by: number) => void };

/** Where a step from the point at `index` leads. The first step forward shows the first point, and so does the step after a point was put right. */
export function walkTo(items: readonly HealthItem[], from: { key: string; index: number } | null, by: number): number {
  if (!items.length) return -1;
  const kept = from ? items.findIndex((item) => item.key === from.key) : -1;
  if (kept >= 0) return (kept + by + items.length) % items.length;
  // The next point moved into the place of the one that is gone.
  const place = Math.min(from?.index ?? 0, items.length - 1);
  return by > 0 ? place : (place - 1 + items.length) % items.length;
}

/** One way through every point of the scene check: each step also goes to the block or the moment it is about. */
export function useProblemWalk(items: HealthItem[], focus: (issue: ValidationIssue) => void): ProblemWalk {
  const [at, setAt] = useState<{ key: string; index: number } | null>(null);
  const kept = at ? items.findIndex((item) => item.key === at.key) : -1;
  const index = kept >= 0 ? kept : Math.min(at?.index ?? 0, Math.max(items.length - 1, 0));
  const step = useCallback((by: number) => {
    const next = walkTo(items, at, by);
    if (next < 0) return;
    setAt({ key: items[next].key, index: next });
    const issue = problemFocus(items[next]);
    if (issue) focus(issue);
  }, [at, focus, items]);
  return { index, step };
}
