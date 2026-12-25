export type EditorShortcut = 'save' | 'compile' | 'undo' | 'redo' | 'copy' | 'paste' | 'duplicate' | 'select-all';

export function getEditorShortcut(event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'target'>): EditorShortcut | null {
  const command = event.ctrlKey || event.metaKey;
  if (!command) return null;
  const key = event.key.toLowerCase();
  if (key === 's') return 'save';
  if (event.key === 'Enter') return 'compile';

  const target = event.target as (EventTarget & { closest?: (selector: string) => unknown }) | null;
  // A slider or a checkbox has no text of its own to undo or copy, and keeps the focus after a drag.
  if (target?.closest?.('input:not([type=range]):not([type=checkbox]), textarea, [contenteditable="true"]')) return null;
  if (key === 'z' && event.shiftKey) return 'redo';
  if (key === 'z') return 'undo';
  if (key === 'y') return 'redo';
  if (key === 'c') return 'copy';
  if (key === 'v') return 'paste';
  if (key === 'd') return 'duplicate';
  if (key === 'a' && !event.shiftKey) return 'select-all';
  return null;
}

export type TransportShortcut = 'toggle' | 'start' | 'end' | 'step-back' | 'step-forward' | 'step-back-10' | 'step-forward-10' | 'loop-in' | 'loop-out' | 'marker';

export type WorkspaceShortcut = 'stage' | 'split' | 'graph' | 'search' | 'delete' | 'escape' | 'quick-add' | 'tidy' | 'mute' | 'solo' | 'next-problem' | 'previous-problem';
const SHIFTED: Partial<Record<string, WorkspaceShortcut>> = { a: 'quick-add', t: 'tidy', m: 'mute', s: 'solo', n: 'previous-problem' };

/** Unmodified keys that change the layout or act on the selection. The graph handles Delete itself. */
export function getWorkspaceShortcut(event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey' | 'target'>): WorkspaceShortcut | null {
  const target = event.target as (EventTarget & { closest?: (selector: string) => unknown }) | null;
  if (target?.closest?.('input:not([type=range]):not([type=checkbox]), textarea, select, [contenteditable="true"], [role="menu"], [role="listbox"]')) return null;
  if (event.altKey) return null;
  if (event.ctrlKey || event.metaKey) return event.key.toLowerCase() === 'k' && !event.shiftKey ? 'quick-add' : null;
  if (event.key === '/') return 'search';
  if (event.key === 'Escape') return 'escape';
  if (event.shiftKey) return SHIFTED[event.key.toLowerCase()] ?? null;
  if (event.key.toLowerCase() === 'n') return 'next-problem';
  if (event.key === '1') return 'stage';
  if (event.key === '2') return 'split';
  if (event.key === '3') return 'graph';
  if (event.key === 'Delete' && !target?.closest?.('.react-flow')) return 'delete';
  return null;
}

const EDITABLE_OR_RANGE = 'input, textarea, select, [contenteditable="true"], [role="separator"], [role="slider"], [role="listbox"], [role="menu"]';
const SPACE_RESERVED = `${EDITABLE_OR_RANGE}, button, a[href], [role="button"], video, audio, .react-flow`;

/**
 * Unmodified playback shortcuts: Space to play/pause (when not typing, on a button, or panning the graph),
 * Left/Right to step 1 or 10 frames, I/O for loop bounds, and M to drop a narration marker.
 */
export function getTransportShortcut(
  event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey' | 'repeat' | 'target'>,
): TransportShortcut | null {
  if (event.ctrlKey || event.metaKey || event.altKey) return null;
  const target = event.target as (EventTarget & { closest?: (selector: string) => unknown }) | null;
  if (event.key === ' ') {
    if (event.repeat || event.shiftKey) return null;
    if (target?.closest?.(SPACE_RESERVED)) return null;
    return 'toggle';
  }
  if (target?.closest?.(EDITABLE_OR_RANGE)) return null;
  if (event.key === 'ArrowLeft') return event.shiftKey ? 'step-back-10' : 'step-back';
  if (event.key === 'ArrowRight') return event.shiftKey ? 'step-forward-10' : 'step-forward';
  if (event.key === 'Home') return 'start';
  if (event.key === 'End') return 'end';
  const key = event.key.toLowerCase();
  if (key === 'i') return 'loop-in';
  if (key === 'o') return 'loop-out';
  if (key === 'm') return 'marker';
  return null;
}
