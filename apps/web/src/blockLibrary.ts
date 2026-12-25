import { useSyncExternalStore } from 'react';
import type { ComponentDefinition, SavedGraphComponentSummary } from './types';

export const BLOCK_FILTERS = [
  { id: '2d', label: '2D', title: 'Blocks that draw in a flat scene' },
  { id: '3d', label: '3D', title: 'Blocks that make the scene 3D' },
  { id: 'no-tex', label: 'No LaTeX', title: 'Blocks that never use LaTeX. The others use it only when it is installed.' },
  { id: 'interactive', label: 'Interactive', title: 'Blocks you can move on the stage, and values you can drag' },
  { id: 'recent', label: 'Recent', title: 'Blocks you added last' },
  { id: 'pinned', label: 'Pinned', title: 'Blocks you pinned' },
] as const;
export type BlockFilter = (typeof BLOCK_FILTERS)[number]['id'];
export type Library = { recent: readonly string[]; pinned: readonly string[] };

const RECENT_LIMIT = 16;
const PINNED_LIMIT = 200;
const KEY = 'manim-studio-block-library';
const EMPTY: Library = { recent: [], pinned: [] };

export function parseLibrary(text: string | null): Library {
  try {
    const value = JSON.parse(text ?? 'null') as Partial<Record<keyof Library, unknown>> | null;
    const list = (items: unknown, limit: number) => Array.isArray(items) ? [...new Set(items.filter((item): item is string => typeof item === 'string'))].slice(0, limit) : [];
    return { recent: list(value?.recent, RECENT_LIMIT), pinned: list(value?.pinned, PINNED_LIMIT) };
  } catch { return EMPTY; }
}

export const withRecent = (library: Library, id: string): Library => ({ ...library, recent: [id, ...library.recent.filter((item) => item !== id)].slice(0, RECENT_LIMIT) });
export const withPin = (library: Library, id: string): Library => ({
  ...library, pinned: library.pinned.includes(id) ? library.pinned.filter((item) => item !== id) : [...library.pinned, id].slice(-PINNED_LIMIT),
});

/** What people look for that is not a block, and where it is. */
export function searchAdvice(query: string): 'sound' | 'picture' | null {
  if (/\b(sounds?|music|audio|voices?|voice ?over|narration|speech|song)\b/i.test(query)) return 'sound';
  return /\b(pictures?|photos?|images?|logos?|videos?|clips?|gifs?)\b/i.test(query) ? 'picture' : null;
}

/** Whether every word is somewhere in what the block is called, does or needs. */
export function matchesWords(component: ComponentDefinition, words: readonly string[]): boolean {
  if (!words.length) return true;
  const needs = component.inputs.filter((port) => port.required).map((port) => port.label).join(' ');
  const text = `${component.id} ${component.name} ${component.category} ${component.subcategory ?? ''} ${component.description} ${needs} ${component.tags.join(' ')} ${component.presentation?.searchWords?.join(' ') ?? ''}`.toLowerCase();
  return words.every((word) => text.includes(word));
}

/** The same for a block or graph that the user saved. */
export function matchesSaved(item: Pick<SavedGraphComponentSummary, 'name' | 'description' | 'tags'>, words: readonly string[]): boolean {
  const text = `${item.name} ${item.description} ${item.tags.join(' ')}`.toLowerCase();
  return words.every((word) => text.includes(word));
}

const isTracker = (component: ComponentDefinition) => component.outputs.some((port) => port.type === 'tracker');

/** Whether a block passes every chosen filter. Blocks of an older API without capabilities pass none of theirs. */
export function passesFilters(component: ComponentDefinition, filters: ReadonlySet<BlockFilter>, library: Library): boolean {
  const known = component.capabilities;
  // An animation or a value works in both, so choosing 2D or 3D keeps it only when both are chosen or neither is.
  if (filters.has('2d') !== filters.has('3d') && known?.dimension !== (filters.has('2d') ? '2d' : '3d')) return false;
  if (filters.has('no-tex') && known?.requiresTex !== false) return false;
  if (filters.has('interactive') && !known?.stageEditable && !isTracker(component)) return false;
  if (filters.has('recent') && !library.recent.includes(component.id)) return false;
  return !filters.has('pinned') || library.pinned.includes(component.id);
}

let current: Library | null = null;
const listeners = new Set<() => void>();
const read = (): Library => {
  if (!current) { try { current = parseLibrary(localStorage.getItem(KEY)); } catch { current = EMPTY; } }
  return current;
};
function write(next: Library) {
  current = next;
  try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* storage is optional */ }
  for (const listener of listeners) listener();
}
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };

export const useBlockLibrary = (): Library => useSyncExternalStore(subscribe, read);
export const noteBlockUse = (id: string) => write(withRecent(read(), id));
export const togglePin = (id: string) => write(withPin(read(), id));
