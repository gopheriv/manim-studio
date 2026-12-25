import { useEffect, useMemo, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { rankBlocks, type RankedBlock } from '../../authoring';
import { useBlockLibrary } from '../../blockLibrary';
import { accentClass } from '../../blockVisuals';
import { useStudio } from '../../store';
import type { ComponentDefinition } from '../../types';
import { BlockIcon } from '../BlockIcon';
import { BlockBadges } from '../library/BlockBadges';

/** Type a few letters and press Enter: the block is added, wired to the selected blocks and put on the timeline. */
export function QuickAdd({ components, texMissing, onPick, onClose }: {
  components: ComponentDefinition[]; texMissing: boolean;
  onPick: (component: ComponentDefinition) => void; onClose: () => void;
}) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const library = useBlockLibrary();
  const nodes = useStudio((state) => state.nodes);
  const edges = useStudio((state) => state.edges);
  const focused = useStudio((state) => state.selectedNodeId);
  const selected = useMemo(() => {
    const chosen = nodes.filter((node) => node.selected);
    return chosen.length ? chosen : nodes.filter((node) => node.id === focused);
  }, [focused, nodes]);
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const found = useMemo(() => rankBlocks(components, query, selected, { nodes, edges }, library), [components, edges, library, nodes, query, selected]);
  const at = Math.min(active, found.length - 1);
  const names = new Map(selected.map((node) => [node.id, node.data.name]));
  const wiredTo = (item: RankedBlock) => item.links.length > 1 ? `to ${item.links.length} blocks` : item.links.length ? `to ${names.get(item.links[0].nodeId)}` : item.component.category;
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const outside = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) onClose(); };
    window.addEventListener('pointerdown', outside, true);
    return () => { window.removeEventListener('pointerdown', outside, true); if (before?.isConnected) before.focus({ preventScroll: true }); };
  }, [onClose]);
  useEffect(() => { list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' }); }, [at]);
  const pick = (item: RankedBlock | undefined) => { if (item) { onClose(); onPick(item.component); } };
  return (
    <div ref={root} className="quick-add" role="dialog" aria-label="Add a block" onKeyDown={(event) => {
      if (event.key === 'Escape' || event.key === 'Tab') { event.preventDefault(); event.stopPropagation(); onClose(); }
      if (event.key === 'ArrowDown') { event.preventDefault(); setActive(Math.min(at + 1, found.length - 1)); }
      if (event.key === 'ArrowUp') { event.preventDefault(); setActive(Math.max(at - 1, 0)); }
      if (event.key === 'Enter') { event.preventDefault(); pick(found[at]); }
    }}>
      <span className="box"><Search size={14} aria-hidden="true" />
        <input autoFocus role="combobox" aria-expanded="true" aria-controls="quick-add-list" aria-activedescendant={found[at] ? `quick-add-${at}` : undefined} aria-label="Find a block"
          placeholder={selected.length === 1 ? `Add to ${selected[0].data.name}` : selected.length ? `Add to ${selected.length} blocks` : 'Add a block'}
          value={query} onChange={(event) => { setQuery(event.target.value); setActive(0); }} />
      </span>
      <div ref={list} id="quick-add-list" className="quick-add-list" role="listbox" aria-label="Blocks">
        {found.map((item, index) => <button key={item.component.id} id={`quick-add-${index}`} type="button" role="option" tabIndex={-1} aria-selected={index === at} className={`quick-row${index === at ? ' on' : ''}`}
          title={item.component.description} onPointerMove={() => { if (index !== at) setActive(index); }} onClick={() => pick(item)}>
          <span className={`connect-menu-icon ${accentClass(item.component.category)}`}><BlockIcon token={item.component.presentation?.icon} category={item.component.category} size={14} /></span>
          <span className="grow cut">{item.component.name}</span>
          <BlockBadges component={item.component} texMissing={texMissing} />
          <span className="dim cut quick-note">{wiredTo(item)}</span>
        </button>)}
        {!found.length && <p className="cap">No blocks match “{query.trim()}”.</p>}
      </div>
    </div>
  );
}
