import { useMemo, useState, type RefObject } from 'react';
import { CircleHelp, Plus, Save, Search, X } from 'lucide-react';
import type { ComponentDefinition, SavedGraphComponentSummary } from '../../types';
import { IS_MAC } from '../../workspace/projectDocuments';
import { LibraryItem } from './LibraryItem';

export function ComponentLibraryPanel({
  components,
  savedComponents,
  savedComponentsLoading,
  savedComponentsError,
  hasNodes,
  searchInputRef,
  onOpenSaveTemplate,
  onAddComponent,
  onInsertTemplate,
  onRemoveTemplate,
}: {
  components: ComponentDefinition[];
  savedComponents: SavedGraphComponentSummary[];
  savedComponentsLoading: boolean;
  savedComponentsError: boolean;
  hasNodes: boolean;
  searchInputRef: RefObject<HTMLInputElement | null>;
  onOpenSaveTemplate: () => void;
  onAddComponent: (id: string) => void;
  onInsertTemplate: (summary: SavedGraphComponentSummary) => void;
  onRemoveTemplate: (summary: SavedGraphComponentSummary) => void;
}) {
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('All');
  const [subcategory, setSubcategory] = useState('All');
  const [helpOpen, setHelpOpen] = useState(false);

  const categories = useMemo(
    () => ['All', ...Array.from(new Set(components.map((entry) => entry.category)))],
    [components],
  );
  const subcategories = useMemo(
    () => [
      'All',
      ...Array.from(new Set(
        components
          .filter((entry) => category === 'All' || entry.category === category)
          .map((entry) => entry.subcategory ?? entry.category),
      )),
    ],
    [category, components],
  );
  const filteredComponents = useMemo(() => {
    const query = search.toLowerCase();
    return components.filter((component) => {
      const matchesCategory = category === 'All' || component.category === category;
      const matchesSubcategory = subcategory === 'All' || (component.subcategory ?? component.category) === subcategory;
      const requiredInputs = component.inputs.filter((port) => port.required).map((port) => port.label).join(' ');
      const haystack = `${component.id} ${component.name} ${component.category} ${component.subcategory ?? ''} ${component.description} ${requiredInputs} ${component.tags.join(' ')}`.toLowerCase();
      return matchesCategory && matchesSubcategory && haystack.includes(query);
    });
  }, [category, components, search, subcategory]);

  return (
    <aside className="library-panel panel">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">BUILD</span>
          <h2>Components</h2>
        </div>
        <div className="library-heading-actions">
          <button
            className="icon-button"
            aria-label="Save graph as reusable component"
            title="Save selected nodes as a reusable graph, or save the whole scene when none are selected"
            disabled={!hasNodes}
            onClick={onOpenSaveTemplate}
          >
            <Save size={15} />
          </button>
          <button
            className="icon-button"
            aria-label="Component help"
            title="How to build a scene"
            aria-expanded={helpOpen}
            aria-controls="library-help"
            onClick={() => setHelpOpen((open) => !open)}
          >
            <CircleHelp size={16} />
          </button>
        </div>
      </div>

      {helpOpen && (
        <div id="library-help" className="library-help" role="note" aria-label="How to build a scene">
          <ul>
            <li><strong>Add</strong> a block by clicking it, or drag it onto the canvas.</li>
            <li><strong>Connect</strong> blocks by dragging from an output dot to an input. Drop a wire on empty canvas to pick a block that fits.</li>
            <li><strong>Show</strong> an object in the video with an animation such as Create, Write or Fade In; the Timeline sets when each one runs.</li>
            <li>Press <kbd>/</kbd> to search and <kbd>{IS_MAC ? '⌘' : 'Ctrl'}</kbd>+<kbd>↵</kbd> to compile.</li>
          </ul>
        </div>
      )}

      <label className="search-field">
        <Search size={15} />
        <input
          ref={searchInputRef}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              setSearch('');
              event.currentTarget.blur();
            }
          }}
          placeholder="Find a block or lesson…"
        />
        <kbd title="Press / to search">/</kbd>
      </label>

      <div className="category-filter" role="tablist" aria-label="Component categories">
        {categories.map((item) => (
          <button
            key={item}
            role="tab"
            aria-selected={category === item}
            className={category === item ? 'active' : ''}
            onClick={() => {
              setCategory(item);
              setSubcategory('All');
            }}
          >
            {item}
          </button>
        ))}
      </div>

      <div className="category-filter subcategory-filter" role="tablist" aria-label="Component subcategories">
        {subcategories.map((item) => (
          <button
            key={item}
            role="tab"
            aria-selected={subcategory === item}
            className={subcategory === item ? 'active' : ''}
            onClick={() => setSubcategory(item)}
          >
            {item}
          </button>
        ))}
      </div>

      <div className="library-list">
        {filteredComponents.map((component) => (
          <LibraryItem key={component.id} component={component} onAdd={() => onAddComponent(component.id)} />
        ))}
        {!filteredComponents.length && <div className="empty-list">No components match “{search}”.</div>}
      </div>

      <section className="saved-graphs-section" aria-label="Your saved graph components">
        <div className="saved-graphs-heading">
          <span>YOUR SAVED GRAPHS</span>
          <small>{savedComponents.length}</small>
        </div>
        <div className="saved-graphs-list">
          {savedComponentsLoading && <div className="saved-graphs-empty">Loading saved graphs…</div>}
          {savedComponentsError && <div className="saved-graphs-empty">Saved graphs unavailable.</div>}
          {savedComponents.map((item) => (
            <div className="saved-graph-row" key={item.id}>
              <button className="saved-graph-insert" title={`Insert ${item.name}`} onClick={() => onInsertTemplate(item)}>
                <span>
                  <strong>{item.name}</strong>
                  <small>{item.componentIds.length} block types · {item.tags.slice(0, 2).join(', ') || 'no tags'}</small>
                </span>
                <Plus size={13} />
              </button>
              <button
                className="saved-graph-delete"
                aria-label={`Delete ${item.name}`}
                title={`Delete ${item.name}`}
                onClick={() => onRemoveTemplate(item)}
              >
                <X size={12} />
              </button>
            </div>
          ))}
          {!savedComponentsLoading && !savedComponentsError && !savedComponents.length && (
            <div className="saved-graphs-empty">Save a graph to reuse it here and include it in retrieval.</div>
          )}
        </div>
      </section>

      <div className="library-footer">
        <span><span className="live-dot" /> {components.length} registered blocks</span>
      </div>
    </aside>
  );
}
