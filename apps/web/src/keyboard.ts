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
