import { describe, expect, it } from 'vitest';
import { getEditorShortcut } from './keyboard';

function shortcut(key: string, options: Partial<Pick<KeyboardEvent, 'ctrlKey' | 'metaKey' | 'shiftKey'>> = {}, target?: EventTarget) {
  return getEditorShortcut({ key, ctrlKey: false, metaKey: false, shiftKey: false, target: target ?? null, ...options });
}

describe('editor keyboard shortcuts', () => {
  it('maps undo, redo, duplicate, copy, paste, save, and compile shortcuts', () => {
    expect(shortcut('z', { ctrlKey: true })).toBe('undo');
    expect(shortcut('z', { metaKey: true, shiftKey: true })).toBe('redo');
    expect(shortcut('y', { ctrlKey: true })).toBe('redo');
    expect(shortcut('d', { ctrlKey: true })).toBe('duplicate');
    expect(shortcut('c', { ctrlKey: true })).toBe('copy');
    expect(shortcut('v', { metaKey: true })).toBe('paste');
    expect(shortcut('s', { ctrlKey: true })).toBe('save');
    expect(shortcut('Enter', { metaKey: true })).toBe('compile');
  });

  it('leaves text editing shortcuts to the focused field', () => {
    const input = { closest: () => ({}) } as unknown as EventTarget;
    expect(shortcut('z', { ctrlKey: true }, input)).toBeNull();
    expect(shortcut('c', { ctrlKey: true }, input)).toBeNull();
    expect(shortcut('v', { ctrlKey: true }, input)).toBeNull();
    expect(shortcut('s', { ctrlKey: true }, input)).toBe('save');
  });
});
