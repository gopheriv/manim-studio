import type { ComponentDefinition, Placement2D } from './types';

/** Where a block is held when it is placed, sized or turned (services/api/app/placement.py has the same names). */
export const PIVOTS = ['center', 'left', 'right', 'top', 'bottom', 'top_left', 'top_right', 'bottom_left', 'bottom_right'] as const;

/** Whether an author can put the block anywhere. A graph on axes belongs to the axes; one without them does not. */
export function canPlace(component: ComponentDefinition | undefined, connected: ReadonlySet<string>): boolean {
  return component?.capabilities?.placement === 'free'
    && !component.inputs.some((port) => (port.type === 'mobject' || port.type === 'axes') && connected.has(port.id));
}

/** Without what changes nothing; undefined when that is everything, so an untouched block is saved as before. */
export function cleanPlacement(value: Placement2D | null | undefined): Placement2D | undefined {
  if (!value) return undefined;
  const clean: Placement2D = {
    ...(value.position ? { position: [value.position[0], value.position[1]] } : {}),
    ...(value.rotation ? { rotation: value.rotation } : {}),
    ...(value.scale !== undefined && value.scale !== 1 ? { scale: value.scale } : {}),
  };
  if (!Object.keys(clean).length) return undefined;
  return value.pivot && value.pivot !== 'center' ? { ...clean, pivot: value.pivot } : clean;
}
