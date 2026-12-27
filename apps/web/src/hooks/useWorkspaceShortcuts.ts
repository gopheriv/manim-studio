import { useEffect } from 'react';
import { getEditorShortcut, getTransportShortcut, getWorkspaceShortcut, type WorkspaceShortcut } from '../keyboard';
import { useStudio } from '../store';
import type { StudioTransportControls } from './useStudioTransport';

export function useWorkspaceShortcuts({
  openingExample,
  onSave,
  onCompile,
  onWorkspace,
  transport,
  sceneEnd = 0,
}: {
  openingExample: boolean;
  onSave: () => Promise<boolean>;
  onCompile: () => Promise<void>;
  /** Returns false when there was nothing to do, so the key keeps its usual meaning. */
  onWorkspace: (action: WorkspaceShortcut) => boolean;
  transport?: Pick<StudioTransportControls, 'seek' | 'state' | 'toggle' | 'stepFrames' | 'setLoopIn' | 'setLoopOut' | 'addMarker'>;
  sceneEnd?: number;
}) {
  const toggleTransport = transport?.toggle;
  const seek = transport?.seek;
  // The timeline can show more than the scene has.
  const end = sceneEnd || (transport?.state.duration ?? 0);
  const stepFrames = transport?.stepFrames;
  const setLoopIn = transport?.setLoopIn;
  const setLoopOut = transport?.setLoopOut;
  const addMarker = transport?.addMarker;

  useEffect(() => {
    const listener = (event: KeyboardEvent) => {
      if (event.target instanceof Element && event.target.closest('dialog[open], [role="dialog"]')) return;
      // While an example opens, the project being replaced must not be edited, saved or compiled.
      if (openingExample) return;
      if (event.defaultPrevented) return;
      const workspace = getWorkspaceShortcut(event);
      if (workspace) {
        if (onWorkspace(workspace)) event.preventDefault();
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
      } else if (action === 'select-all') {
        // In the Python view and other text that can be focused, it selects the text.
        if (event.target instanceof Element && event.target.closest('.python-viewer')) return;
        event.preventDefault();
        useStudio.getState().selectAll();
      } else if (action === 'save') {
        event.preventDefault();
        void onSave();
      } else if (action === 'compile') {
        event.preventDefault();
        void onCompile();
      } else if (toggleTransport && seek && stepFrames && setLoopIn && setLoopOut && addMarker) {
        const playback = getTransportShortcut(event);
        if (playback === 'toggle') {
          event.preventDefault();
          toggleTransport();
        } else if (playback === 'start' || playback === 'end') {
          event.preventDefault();
          seek(playback === 'start' ? 0 : end);
        } else if (playback === 'step-back') {
          event.preventDefault();
          stepFrames(-1);
        } else if (playback === 'step-forward') {
          event.preventDefault();
          stepFrames(1);
        } else if (playback === 'step-back-10') {
          event.preventDefault();
          stepFrames(-10);
        } else if (playback === 'step-forward-10') {
          event.preventDefault();
          stepFrames(10);
        } else if (playback === 'loop-in') {
          event.preventDefault();
          setLoopIn();
        } else if (playback === 'loop-out') {
          event.preventDefault();
          setLoopOut();
        } else if (playback === 'marker') {
          event.preventDefault();
          addMarker();
        }
      }
    };
    // On a focused block the graph takes Ctrl+Enter as well, and would deselect it.
    const compileFromBlock = (event: KeyboardEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest('.react-flow__node') || getEditorShortcut(event) !== 'compile') return;
      event.stopPropagation();
      listener(event);
    };
    window.addEventListener('keydown', compileFromBlock, true);
    window.addEventListener('keydown', listener);
    return () => {
      window.removeEventListener('keydown', compileFromBlock, true);
      window.removeEventListener('keydown', listener);
    };
  }, [addMarker, end, onCompile, onSave, onWorkspace, openingExample, seek, setLoopIn, setLoopOut, stepFrames, toggleTransport]);
}
