import { useEffect, useMemo, useRef, useState } from 'react';
import type { ComponentDefinition } from '../../types';
import { accentClass } from '../../blockVisuals';
import { useBlockActions } from '../../blockActions';
import { BlockIcon } from '../BlockIcon';
import { BlockBadges } from '../library/BlockBadges';
import { suggestBlocks, type BlockSuggestion, type PendingLink } from '../../connectionSuggestions';

/** Shown where a wire was dropped on empty canvas: pick a block to add there, already connected. */
export function ConnectMenu({ components, pending, left, top, onPick, onClose }: {
  components: ComponentDefinition[]; pending: PendingLink; left: number; top: number;
  onPick: (suggestion: BlockSuggestion) => void; onClose: () => void;
}) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const texMissing = useBlockActions()?.texMissing ?? false;
  const root = useRef<HTMLDivElement>(null);
  const suggestions = useMemo(() => suggestBlocks(components, pending, query), [components, pending, query]);
  useEffect(() => { setActive(0); }, [query]);
  useEffect(() => {
    const outside = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) onClose(); };
    // Registered after the drop's own pointer events have finished.
    const timer = window.setTimeout(() => window.addEventListener('pointerdown', outside), 0);
    return () => { window.clearTimeout(timer); window.removeEventListener('pointerdown', outside); };
  }, [onClose]);
  const direction = pending.handleType === 'source' ? `Connect ${pending.port.label} to a new block` : `Add a block for ${pending.port.label}`;
  return <div ref={root} className="connect-menu nodrag nopan" role="dialog" aria-label={direction} style={{ left, top }}
    onKeyDown={(event) => {
      if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
      if (event.key === 'ArrowDown') { event.preventDefault(); setActive((index) => Math.min(index + 1, suggestions.length - 1)); }
      if (event.key === 'ArrowUp') { event.preventDefault(); setActive((index) => Math.max(index - 1, 0)); }
      if (event.key === 'Enter' && suggestions[active]) { event.preventDefault(); onPick(suggestions[active]); }
    }}>
    <div className="connect-menu-title">{direction}</div>
    <input autoFocus type="search" aria-label="Filter blocks" placeholder="Filter…" value={query} onChange={(event) => setQuery(event.target.value)} />
    <div className="connect-menu-list" role="listbox" aria-label="Compatible blocks">
      {suggestions.map((suggestion, index) => (
        <button
          key={suggestion.component.id}
          type="button"
          role="option"
          aria-selected={index === active}
          className={index === active ? 'is-active' : undefined}
          onPointerEnter={() => setActive(index)}
          onClick={() => onPick(suggestion)}
        >
          <span className={`connect-menu-icon ${accentClass(suggestion.component.category)}`}>
            <BlockIcon token={suggestion.component.presentation?.icon} category={suggestion.component.category} size={12} />
          </span>
          <span className="connect-menu-name">{suggestion.component.name}</span>
          <BlockBadges component={suggestion.component} texMissing={texMissing} />
          <small>{suggestion.port.label}</small>
        </button>
      ))}
      {!suggestions.length && <div className="connect-menu-empty">No block has a matching port.</div>}
    </div>
  </div>;
}
