import { animateItems, canAnimate, type BlockActions } from '../../blockActions';
import { useStudio } from '../../store';
import { MenuAt, type MenuItem, type MenuPoint } from '../layout/MenuBar';

export type OpenBlockMenu = { nodeId: string; at: MenuPoint; only?: 'animate' };

/** What can be done with a block, or with every selected block when it is one of them. */
export function BlockMenu({ open, animate, onMacro, onBypass, onDelete, onClose }: {
  open: OpenBlockMenu; animate: BlockActions['animate']; onMacro: BlockActions['makeMacro']; onBypass: (ids: string[], mark: 'mute' | 'solo') => void; onDelete: (ids: string[]) => void; onClose: () => void;
}) {
  const nodes = useStudio((state) => state.nodes);
  const duplicateNodes = useStudio((state) => state.duplicateNodes);
  const node = nodes.find((item) => item.id === open.nodeId);
  if (!node) return null;
  const selected = nodes.filter((item) => item.selected);
  const chosen = selected.includes(node) ? selected : [node];
  const ids = chosen.map((item) => item.id);
  const count = ids.length > 1 ? ` ${ids.length} blocks` : '';
  const animations = animateItems(node, nodes, animate);
  const items: MenuItem[] = open.only ? animations : [
    ...(canAnimate(node.data) ? [{ heading: 'Animate' }, ...animations, { rule: true }] as MenuItem[] : []),
    { label: `Mute${count}`, keys: 'Shift+M', checked: chosen.every((item) => item.data.bypass === 'mute'), run: () => onBypass(ids, 'mute') },
    { label: `Solo${count}`, keys: 'Shift+S', checked: chosen.every((item) => item.data.bypass === 'solo'), run: () => onBypass(ids, 'solo') },
    { rule: true },
    { label: 'Make a reusable block', run: () => onMacro(ids) },
    { label: `Duplicate${count}`, run: () => duplicateNodes(ids) },
    { label: `Delete${count}`, run: () => onDelete(ids), danger: true },
  ];
  return <MenuAt key={`${open.nodeId}/${open.at.x}/${open.at.y}`} at={open.at} items={items} label={open.only ? `Animate ${node.data.name}` : node.data.name} onClose={onClose} />;
}
