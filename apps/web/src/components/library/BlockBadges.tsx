import type { ComponentDefinition } from '../../types';

/** Small marks for what a block asks of the renderer: LaTeX that is not there, or a 3D scene. */
export function BlockBadges({ component, texMissing }: { component: ComponentDefinition; texMissing: boolean }) {
  const known = component.capabilities;
  const tex = texMissing && known?.requiresTex;
  if (!known || (!tex && known.dimension !== '3d')) return null;
  return <span className="badges">
    {tex && <span className="badge warn" title="Needs LaTeX, which this renderer does not have. Choose built-in formulas to render it.">Needs LaTeX</span>}
    {known.dimension === '3d' && <span className="badge" title={known.costHint === 'heavy' ? 'Makes the scene 3D. Slow to draw without the graphics card.' : 'Makes the scene 3D'}>3D</span>}
  </span>;
}
