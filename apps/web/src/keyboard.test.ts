import { describe, expect, it } from 'vitest';
import { getEditorShortcut, getTransportShortcut, getWorkspaceShortcut } from './keyboard';

function shortcut(key: string, options: Partial<Pick<KeyboardEvent, 'ctrlKey' | 'metaKey' | 'shiftKey'>> = {}, target?: EventTarget) {
  return getEditorShortcut({ key, ctrlKey: false, metaKey: false, shiftKey: false, target: target ?? null, ...options });
}

function transportKey(
  key: string,
  options: Partial<Pick<KeyboardEvent, 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey' | 'repeat'>> = {},
  selectorMatches: string[] = [],
) {
  const target = {
    closest: (selector: string) => selectorMatches.some((match) => selector.includes(match)) ? {} : null,
  } as unknown as EventTarget;
  return getTransportShortcut({
    key,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    shiftKey: false,
    repeat: false,
    target,
    ...options,
  });
}

describe('editor keyboard shortcuts', () => {
  it('maps undo, redo, duplicate, copy, paste, save, and compile shortcuts', () => {
    expect(shortcut('z', { ctrlKey: true })).toBe('undo');
    expect(shortcut('z', { metaKey: true, shiftKey: true })).toBe('redo');
    expect(shortcut('y', { ctrlKey: true })).toBe('redo');
    expect(shortcut('d', { ctrlKey: true })).toBe('duplicate');
    expect(shortcut('c', { ctrlKey: true })).toBe('copy');
    expect(shortcut('v', { ctrlKey: true })).toBe('paste');
    expect(shortcut('s', { ctrlKey: true })).toBe('save');
    expect(shortcut('Enter', { metaKey: true })).toBe('compile');
  });

  it('undoes and redoes while a slider or a checkbox has the focus', () => {
    for (const kind of ['range', 'checkbox']) {
      const field = { closest: (selector: string) => selector.includes(`input:not([type=range]):not([type=checkbox])`) ? null : { kind } } as unknown as EventTarget;
      expect(shortcut('z', { ctrlKey: true }, field)).toBe('undo');
      expect(shortcut('y', { ctrlKey: true }, field)).toBe('redo');
    }
  });

  it('leaves text editing shortcuts to the focused field', () => {
    const input = { closest: () => ({}) } as unknown as EventTarget;
    expect(shortcut('z', { ctrlKey: true }, input)).toBeNull();
    expect(shortcut('c', { ctrlKey: true }, input)).toBeNull();
    expect(shortcut('v', { ctrlKey: true }, input)).toBeNull();
    expect(shortcut('s', { ctrlKey: true }, input)).toBe('save');
  });

  it('maps transport shortcuts and leaves inputs, separators and React Flow pan alone', () => {
    expect(transportKey(' ')).toBe('toggle');
    expect(transportKey(' ', { repeat: true })).toBeNull();
    expect(transportKey(' ', {}, ['.react-flow'])).toBeNull();
    expect(transportKey(' ', {}, ['button'])).toBeNull();
    expect(transportKey('ArrowLeft')).toBe('step-back');
    expect(transportKey('ArrowRight')).toBe('step-forward');
    expect(transportKey('ArrowLeft', { shiftKey: true })).toBe('step-back-10');
    expect(transportKey('ArrowRight', { shiftKey: true })).toBe('step-forward-10');
    expect(transportKey('ArrowLeft', {}, ['[role="separator"]'])).toBeNull();
    expect(transportKey('ArrowRight', {}, ['input'])).toBeNull();
    expect(transportKey('Home')).toBe('start');
    expect(transportKey('End')).toBe('end');
    expect(transportKey('Home', {}, ['input'])).toBeNull();
    expect(transportKey('i')).toBe('loop-in');
    expect(transportKey('O')).toBe('loop-out');
    expect(transportKey('m')).toBe('marker');
    expect(transportKey('m', {}, ['textarea'])).toBeNull();
    expect(transportKey('m', { ctrlKey: true })).toBeNull();
  });

  it('switches layouts, opens the search and acts on the selection', () => {
    const press = (key: string, modifiers: Partial<Pick<KeyboardEvent, 'ctrlKey' | 'shiftKey'>> = {}, inside: string[] = []) => getWorkspaceShortcut({
      key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...modifiers,
      target: { closest: (selector: string) => inside.some((match) => selector.includes(match)) ? {} : null } as unknown as EventTarget,
    });
    expect(['1', '2', '3', '/', 'Delete', 'Escape'].map((key) => press(key))).toEqual(['stage', 'split', 'graph', 'search', 'delete', 'escape']);
    expect(press('1', {}, ['textarea'])).toBeNull();
    expect(press('1', { ctrlKey: true })).toBeNull();
    expect(press('Delete', { shiftKey: true })).toBeNull();
    // The graph deletes its own selection.
    expect(press('Delete', {}, ['.react-flow'])).toBeNull();
  });

  it('adds, tidies, mutes and solos blocks with Shift, and never while typing', () => {
    const press = (key: string, modifiers: Partial<Pick<KeyboardEvent, 'ctrlKey' | 'metaKey' | 'altKey' | 'shiftKey'>>, inside: string[] = []) => getWorkspaceShortcut({
      key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...modifiers,
      target: { closest: (selector: string) => inside.some((match) => selector.includes(match)) ? {} : null } as unknown as EventTarget,
    });
    expect(['A', 'T', 'M', 'S'].map((key) => press(key, { shiftKey: true }))).toEqual(['quick-add', 'tidy', 'mute', 'solo']);
    expect(['a', 't', 'm', 's'].map((key) => press(key, {}))).toEqual([null, null, null, null]);
    expect(press('k', { ctrlKey: true })).toBe('quick-add');
    expect([press('n', {}), press('N', { shiftKey: true }), press('n', {}, ['textarea']), press('n', { ctrlKey: true })]).toEqual(['next-problem', 'previous-problem', null, null]);
    expect(press('k', { metaKey: true })).toBe('quick-add');
    expect(press('A', { shiftKey: true, altKey: true })).toBeNull();
    expect(press('A', { shiftKey: true }, ['textarea'])).toBeNull();
    expect(press('k', { ctrlKey: true }, ['textarea'])).toBeNull();
  });
});
