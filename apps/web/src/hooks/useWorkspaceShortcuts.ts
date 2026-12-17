import { useEffect, type RefObject } from 'react';
import { getEditorShortcut } from '../keyboard';
import { useStudio } from '../store';

export function useWorkspaceShortcuts({
  openingExample,
  librarySearchRef,
  onSave,
  onCompile,
}: {
  openingExample: boolean;
  librarySearchRef: RefObject<HTMLInputElement | null>;
  onSave: () => Promise<boolean>;
  onCompile: () => Promise<void>;
}) {
  useEffect(() => {
    const listener = (event: KeyboardEvent) => {
      if (event.target instanceof Element && event.target.closest('dialog[open], [role="dialog"]')) return;
      // While an example opens, the project being replaced must not be edited, saved or compiled.
      if (openingExample) return;
      if (
        event.key === '/'
        && !event.ctrlKey
        && !event.metaKey
        && !event.altKey
        && !(event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable="true"]'))
      ) {
        event.preventDefault();
        librarySearchRef.current?.focus();
        return;
      }
      const action = getEditorShortcut(event);
      if (action === 'undo') {
        event.preventDefault();
        useStudio.getState().undo();
      } else if (action === 'redo') {
        event.preventDefault();
        useStudio.getState().redo();
      } else if (action === 'copy') {
        const state = useStudio.getState();
        const selected = state.nodes.filter((node) => node.selected).map((node) => node.id);
        const ids = selected.length ? selected : state.selectedNodeId ? [state.selectedNodeId] : [];
        if (ids.length) {
          event.preventDefault();
          state.copyNodes(ids);
        }
      } else if (action === 'paste' && useStudio.getState().clipboard?.nodes.length) {
        event.preventDefault();
        useStudio.getState().pasteNodes();
      } else if (action === 'duplicate') {
        const state = useStudio.getState();
        const selected = state.nodes.filter((node) => node.selected).map((node) => node.id);
        const ids = selected.length ? selected : state.selectedNodeId ? [state.selectedNodeId] : [];
        if (ids.length) {
          event.preventDefault();
          state.duplicateNodes(ids);
        }
      } else if (action === 'save') {
        event.preventDefault();
        void onSave();
      } else if (action === 'compile') {
        event.preventDefault();
        void onCompile();
      }
    };
    window.addEventListener('keydown', listener);
    return () => window.removeEventListener('keydown', listener);
  }, [librarySearchRef, onCompile, onSave, openingExample]);
}
