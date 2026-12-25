import { useEffect, useMemo, useState, type DragEvent, type RefObject } from 'react';
import { ChevronRight, CircleHelp, Pin, Plus, Save, Search, X } from 'lucide-react';
import { BLOCK_FILTERS, matchesSaved, matchesWords, passesFilters, searchAdvice, togglePin, useBlockLibrary, type BlockFilter } from '../../blockLibrary';
import { accentClass } from '../../blockVisuals';
import { hintProps, useStatusHint } from '../../statusHint';
import type { ComponentDefinition, SavedGraphComponentSummary } from '../../types';
import { IS_MAC } from '../../workspace/projectDocuments';
import { BlockIcon } from '../BlockIcon';
import { BlockBadges } from './BlockBadges';

const SAVED = 'Your blocks';

function Leaf({ component, flat, pinned, texMissing, onAdd }: { component: ComponentDefinition; flat?: boolean; pinned: boolean; texMissing: boolean; onAdd: (id: string) => void }) {
  const needs = component.inputs.filter((port) => port.required).map((port) => port.label);
  const about = `${component.description}${needs.length ? ` Needs ${needs.join(', ')}.` : ''}`;
  return (
    <div className={`leaf-row${pinned ? ' is-pinned' : ''}`}>
    <button type="button" className={`leaf${flat ? ' flat' : ''}`} draggable title={about} onClick={() => onAdd(component.id)} {...hintProps(`${component.name}: ${about}`)}
      onDragStart={(event: DragEvent<HTMLButtonElement>) => {
        event.dataTransfer.setData('application/manim-component', component.id);
        event.dataTransfer.effectAllowed = 'copy';
      }}>
      <span className="grow">{component.name}</span><BlockBadges component={component} texMissing={texMissing} /><span className="plus"><Plus size={14} aria-hidden="true" /></span>
    </button>
    <button type="button" className="icon mini leaf-pin" aria-pressed={pinned} aria-label={`Pin ${component.name}`} title={pinned ? 'Unpin' : 'Pin'} onClick={() => togglePin(component.id)}><Pin size={12} /></button>
    </div>
  );
}

/** Every block, by category or by search, and the graphs saved for reuse. */
export function BlocksDrawer({ components, savedComponents, savedComponentsLoading, savedComponentsError, hasNodes, texMissing, searchInputRef, onOpenSaveTemplate, onAddComponent, onOpenAudio, onInsertTemplate, onRemoveTemplate }: {
  components: ComponentDefinition[];
  savedComponents: SavedGraphComponentSummary[];
  savedComponentsLoading: boolean;
  savedComponentsError: boolean;
  hasNodes: boolean;
  texMissing: boolean;
  searchInputRef: RefObject<HTMLInputElement | null>;
  onOpenSaveTemplate: () => void;
  onAddComponent: (id: string) => void;
  onOpenAudio: () => void;
  onInsertTemplate: (summary: SavedGraphComponentSummary) => void;
  onRemoveTemplate: (summary: SavedGraphComponentSummary) => void;
}) {
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set());
  const [helpOpen, setHelpOpen] = useState(false);
  const [filters, setFilters] = useState<ReadonlySet<BlockFilter>>(() => new Set());
  const library = useBlockLibrary();
  useEffect(() => () => useStatusHint.setState({ hint: '' }), []);

  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const categories = useMemo(() => {
    const index = new Map<string, Map<string, ComponentDefinition[]>>();
    for (const component of components) {
      const groups = index.get(component.category) ?? new Map<string, ComponentDefinition[]>();
      const name = component.subcategory ?? component.category;
      groups.set(name, [...(groups.get(name) ?? []), component]);
      index.set(component.category, groups);
    }
    return [...index].map(([name, groups]) => ({ name, groups: [...groups], count: [...groups.values()].reduce((sum, items) => sum + items.length, 0) }));
  }, [components]);
  // Blocks whose own name matches come before those that only mention the words.
  const listing = words.length > 0 || filters.size > 0;
  const lately = (component: ComponentDefinition) => filters.has('recent') ? library.recent.indexOf(component.id) : 0;
  const found = listing ? components.filter((component) => matchesWords(component, words) && passesFilters(component, filters, library))
    .map((component) => ({ component, named: words.every((word) => component.name.toLowerCase().includes(word)) }))
    .sort((left, right) => Number(right.named) - Number(left.named) || lately(left.component) - lately(right.component)).map((item) => item.component) : [];
  // The filters are about what one block needs, which says little about a graph of several.
  const foundSaved = words.length && !filters.size ? savedComponents.filter((item) => matchesSaved(item, words)) : [];
  const results = found.length + foundSaved.length;
  const advice = searchAdvice(query);
  const nothing = words.length ? `No blocks match “${query.trim()}”${filters.size ? ' with these filters' : ''}.`
    : filters.has('pinned') && !library.pinned.length ? 'Nothing pinned yet. Use the pin beside a block.'
      : filters.has('recent') && !library.recent.length ? 'No blocks added yet.' : 'No blocks pass these filters.';
  const leaf = (component: ComponentDefinition, flat?: boolean) => <Leaf key={component.id} component={component} flat={flat} pinned={library.pinned.includes(component.id)} texMissing={texMissing} onAdd={onAddComponent} />;
  const savedRow = (item: SavedGraphComponentSummary, flat?: boolean) => <div className="saved-graph-row" key={item.id}>
    <button type="button" className={`leaf saved-graph-insert${flat ? ' flat' : ''}`} title={`Insert ${item.name}${item.macro ? ' as one block' : ''}: ${item.componentIds.length} block types${item.tags.length ? `, ${item.tags.join(', ')}` : ''}`} onClick={() => onInsertTemplate(item)}>
      <span className="grow cut">{item.name}</span>{!item.macro && <span className="dim">Graph</span>}</button>
    <button type="button" className="icon mini saved-graph-delete" aria-label={`Delete ${item.name}`} title={`Delete ${item.name}`} onClick={() => onRemoveTemplate(item)}><X size={12} /></button>
  </div>;
  const flipFilter = (id: BlockFilter) => setFilters((current) => {
    const next = new Set(current);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  const flip = (name: string) => setOpen((current) => {
    const next = new Set(current);
    if (!next.delete(name)) next.add(name);
    return next;
  });
  const category = (name: string, count: number, icon: React.ReactNode, items: React.ReactNode) => (
    <div key={name}>
      <button type="button" className={`cat${open.has(name) ? ' open' : ''}`} aria-expanded={open.has(name)} onClick={() => flip(name)}>
        <span className="turn"><ChevronRight size={14} aria-hidden="true" /></span>{icon}<span className="grow cut">{name}</span><span className="count">{count}</span>
      </button>
      {open.has(name) && <div className="leafs" role="group" aria-label={name}>{items}</div>}
    </div>
  );

  return <>
    <div className="find">
      <span className="box"><Search size={14} aria-hidden="true" />
        <input ref={searchInputRef} value={query} aria-label="Search blocks" placeholder={`Search ${components.length} blocks`} title="Search blocks (/)" onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => { if (event.key === 'Escape') { event.stopPropagation(); setQuery(''); event.currentTarget.blur(); } }} />
        {query && <button type="button" className="icon mini" aria-label="Clear search" onClick={() => setQuery('')}><X size={14} /></button>}
      </span>
      <div className="chips" role="group" aria-label="Filter blocks">
        {BLOCK_FILTERS.map(({ id, label, title }) => <button key={id} type="button" className={`chip${filters.has(id) ? ' on' : ''}`} aria-pressed={filters.has(id)} title={title} onClick={() => flipFilter(id)}>{label}</button>)}
      </div>
    </div>
    {helpOpen && <div id="library-help" className="library-help" role="note" aria-label="How to build a scene">
      <ul>
        <li>Click a block to add it, or drag it onto the graph. With a block selected, the new one is wired to it.</li>
        <li><kbd>Shift</kbd>+<kbd>A</kbd> adds a block by name. <kbd>Shift</kbd>+<kbd>T</kbd> tidies the graph.</li>
        <li>Drag from an output dot to an input to connect blocks. Drop the wire on empty space to pick a block that fits.</li>
        <li>Create, Write or Fade In puts an object in the video. The timeline sets when.</li>
        <li><kbd>/</kbd> searches. <kbd>{IS_MAC ? '⌘' : 'Ctrl'}</kbd>+<kbd>Enter</kbd> compiles.</li>
      </ul>
    </div>}
    <div className="tree">
      {listing ? <>
        <p className="cap" role="status">{results ? `${results} result${results === 1 ? '' : 's'}` : nothing}</p>
        {advice === 'sound' && <p className="cap">Sound is not a block. <button type="button" className="link" onClick={onOpenAudio}>Add it in the Audio tab</button></p>}
        {advice === 'picture' && <p className="cap">Pictures and video clips cannot be placed in a scene yet.</p>}
        {foundSaved.map((item) => savedRow(item, true))}
        {found.map((component) => leaf(component, true))}
      </> : <>
        {categories.map(({ name, count, groups }) => category(name, count,
          <span className={accentClass(name)}><BlockIcon token={undefined} category={name} size={14} /></span>,
          groups.map(([group, items]) => <div key={group} role="group" aria-label={group}>
            {groups.length > 1 && <p className="leaf-cap">{group}</p>}
            {items.map((component) => leaf(component))}
          </div>)))}
        {category(SAVED, savedComponents.length, <Save size={14} aria-hidden="true" />, <>
          {savedComponentsLoading && <p className="leaf-cap">Loading</p>}
          {savedComponentsError && <p className="leaf-cap">Your blocks could not be loaded.</p>}
          {savedComponents.map((item) => savedRow(item))}
          {!savedComponentsLoading && !savedComponentsError && !savedComponents.length && <p className="leaf-cap">None yet. Select blocks in the graph and choose Make a reusable block.</p>}
        </>)}
      </>}
    </div>
    <div className="drawer-foot">
      <button type="button" className="btn slim" aria-label="Save graph as reusable component" title="Saves the selected blocks, or the whole scene when none are selected" disabled={!hasNodes} onClick={onOpenSaveTemplate}>Save graph for reuse</button>
      <button type="button" className={`icon mini${helpOpen ? ' on' : ''}`} aria-label="Component help" title="How to build a scene" aria-expanded={helpOpen} aria-controls="library-help" onClick={() => setHelpOpen((current) => !current)}><CircleHelp size={14} /></button>
    </div>
  </>;
}
