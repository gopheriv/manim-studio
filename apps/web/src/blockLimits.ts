import type { ComponentDefinition } from './types';

export type BlockLimits = {
  text: string;
  /** Only a rendered picture shows this block, so offer one. */
  needsFrame: boolean;
};

/** How the selected block can be seen and what it asks of the renderer, in one or two short sentences. */
export function blockLimits(component: ComponentDefinition | undefined, { texMissing, movable }: { texMissing: boolean; movable: boolean }): BlockLimits | null {
  const known = component?.capabilities;
  if (!known?.previewSupport) return null;
  const seen = component?.executionBehavior === 'object';
  const native = known.previewSupport === 'native';
  const parts: string[] = [];
  if (seen) {
    parts.push(native ? 'Fast geometry cannot show this block.'
      : known.previewSupport === 'approximate' ? 'Fast geometry shows a rough version. Preview frame shows the final look.'
        : 'Fast geometry shows this as Manim draws it.');
    if (!native && (movable || known.stageEditable)) parts.push('Drag it on the stage to change it.');
  } else if (native) {
    parts.push('Fast geometry cannot show this animation.');
  }
  if (known.requiresTex && texMissing) parts.push('It needs LaTeX, which is missing here: choose built-in formulas to render it.');
  if (known.costHint === 'heavy') parts.push(known.opengl ? 'It is slow to draw without the graphics card.' : 'It is slow to draw.');
  if (!known.opengl) parts.push('Only Cairo can draw it, not the graphics card.');
  return parts.length ? { text: parts.join(' '), needsFrame: native } : null;
}
