import { createContext, useContext } from 'react';
import { ANIMATE_WITH, TRANSFORM } from './authoring';
import type { MenuItem, MenuPoint } from './components/layout/MenuBar';
import { isTimelineAnimation } from './connectionValidation';
import type { StudioNode } from './types';

export type BlockActions = {
  /** Adds an animation of this block, after what already animates it. `target` is what it turns into. */
  animate: (nodeId: string, componentId: string, target?: string) => void;
  openMenu: (nodeId: string, at: MenuPoint, only?: 'animate') => void;
  /** Opens the choice of what a reusable block shows, for these blocks or for a chapter's. */
  makeMacro: (nodeIds: string[], chapterId?: string) => void;
  /** The renderer has no LaTeX and the built-in formulas are not chosen. */
  texMissing: boolean;
};
export const BlockActionsContext = createContext<BlockActions | null>(null);
export const useBlockActions = () => useContext(BlockActionsContext);

const TRANSFORM_LIMIT = 8;
/** Whether animations can act on what a block makes. */
export const canAnimate = (data: StudioNode['data']) => !isTimelineAnimation(data) && data.outputs.some((port) => port.type === 'mobject');

/** The rows of an "Animate" menu for one object. */
export function animateItems(node: StudioNode, nodes: readonly StudioNode[], animate: BlockActions['animate']): MenuItem[] {
  const others = nodes.filter((other) => other.id !== node.id && canAnimate(other.data)).slice(0, TRANSFORM_LIMIT);
  return [
    ...ANIMATE_WITH.map(({ id, label }): MenuItem => ({ label, run: () => animate(node.id, id) })),
    ...(others.length ? [{ rule: true } as const, { heading: 'Transform into' } as const,
      ...others.map((other): MenuItem => ({ label: other.data.name, run: () => animate(node.id, TRANSFORM, other.id) }))] : []),
  ];
}
