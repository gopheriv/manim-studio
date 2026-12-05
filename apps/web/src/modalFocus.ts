import { useEffect, type RefObject } from 'react';

const focusableSelector = [
  'a[href]', 'button:not([disabled])', 'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])', 'textarea:not([disabled])', '[tabindex]:not([tabindex="-1"])',
].join(', ');

/**
 * Where Tab should move focus inside a modal dialog with `count` focusable controls, when the control at
 * `current` has focus (-1 when focus is outside the dialog). Returns null when the browser's own move stays
 * inside; otherwise the index to focus, so Tab wraps from the last control to the first and Shift+Tab back.
 */
export function trappedFocusIndex(count: number, current: number, backwards: boolean): number | null {
  if (count === 0) return null;
  if (current < 0) return backwards ? count - 1 : 0;
  if (backwards && current === 0) return count - 1;
  if (!backwards && current === count - 1) return 0;
  return null;
}

function focusables(root: HTMLElement) {
  return [...root.querySelectorAll<HTMLElement>(focusableSelector)].filter((element) => element.getClientRects().length > 0);
}

/**
 * Keyboard behaviour of a modal dialog while `open`: focus moves to the element marked `data-autofocus` (or the
 * first control), Tab stays inside, Escape closes it when `closable`, and focus returns to whatever opened it.
 */
export function useModalFocus(open: boolean, dialog: RefObject<HTMLElement | null>, close: () => void, closable: boolean) {
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const root = dialog.current;
    if (root && !root.contains(document.activeElement)) {
      (root.querySelector<HTMLElement>('[data-autofocus]') ?? focusables(root)[0])?.focus();
    }
    return () => { if (opener?.isConnected) opener.focus(); };
  }, [dialog, open]);

  useEffect(() => {
    if (!open) return;
    function keyDown(event: KeyboardEvent) {
      const root = dialog.current;
      if (!root) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        if (closable) close();
        return;
      }
      if (event.key !== 'Tab') return;
      const items = focusables(root);
      const target = trappedFocusIndex(items.length, items.indexOf(document.activeElement as HTMLElement), event.shiftKey);
      if (target !== null) {
        event.preventDefault();
        items[target].focus();
      }
    }
    document.addEventListener('keydown', keyDown, true);
    return () => document.removeEventListener('keydown', keyDown, true);
  }, [close, closable, dialog, open]);
}
