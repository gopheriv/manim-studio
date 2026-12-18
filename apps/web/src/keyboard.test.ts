import { describe, expect, it } from 'vitest';
import { getEditorShortcut, getTransportShortcut } from './keyboard';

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
    expect(transportKey('i')).toBe('loop-in');
    expect(transportKey('O')).toBe('loop-out');
    expect(transportKey('m')).toBe('marker');
    expect(transportKey('m', {}, ['textarea'])).toBeNull();
    expect(transportKey('m', { ctrlKey: true })).toBeNull();
  });
});
