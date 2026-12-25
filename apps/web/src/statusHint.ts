import { create } from 'zustand';

/** What the pointer is over, told in the status bar when nothing more important is there. */
export const useStatusHint = create<{ hint: string }>(() => ({ hint: '' }));

export function hintProps(hint: string) {
  const show = () => useStatusHint.setState({ hint });
  const hide = () => useStatusHint.setState((state) => state.hint === hint ? { hint: '' } : state);
  // Over, not enter: React misses the enter when a new element appears under a still pointer.
  return { onPointerOver: show, onPointerLeave: hide, onFocus: show, onBlur: hide };
}
