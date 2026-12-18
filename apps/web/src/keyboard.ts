export type EditorShortcut = 'save' | 'compile' | 'undo' | 'redo' | 'copy' | 'paste' | 'duplicate';

export function getEditorShortcut(event: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'target'>): EditorShortcut | null {
  const command = event.ctrlKey || event.metaKey;
  if (!command) return null;
  const key = event.key.toLowerCase();
  if (key === 's') return 'save';
  if (event.key === 'Enter') return 'compile';

  const target = event.target as (EventTarget & { closest?: (selector: string) => unknown }) | null;
  if (target?.closest?.('input, textarea, [contenteditable="true"]')) return null;
  if (key === 'z' && event.shiftKey) return 'redo';
  if (key === 'z') return 'undo';
  if (key === 'y') return 'redo';
  if (key === 'c') return 'copy';
  if (key === 'v') return 'paste';
  if (key === 'd') return 'duplicate';
  return null;
}

export type TransportShortcut = 'toggle' | 'step-back' | 'step-forward' | 'step-back-10' | 'step-forward-10' | 'loop-in' | 'loop-out' | 'marker';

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
  const key = event.key.toLowerCase();
  if (key === 'i') return 'loop-in';
  if (key === 'o') return 'loop-out';
  if (key === 'm') return 'marker';
  return null;
}
