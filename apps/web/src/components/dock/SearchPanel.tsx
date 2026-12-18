import type { FormEvent } from 'react';
import { Activity, AlertCircle, Clapperboard, LoaderCircle, Plus, Search, Sparkles } from 'lucide-react';
import { accentClass } from '../../blockVisuals';
import type { SearchResult } from '../../types';
import { BlockIcon } from '../BlockIcon';

export type SearchPanelProps = {
  query: string;
  setQuery: (query: string) => void;
  results: SearchResult[];
  loading: boolean;
  generating: boolean;
  reindexing: boolean;
  generationEnabled: boolean;
  semanticConfigured: boolean;
  canManageIndex: boolean;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  onSuggest: () => void;
  onGenerate: () => void;
  onCreate: () => void;
  modelLabel: string | null;
  onReindex: () => void;
  onRefreshDocs: () => void;
  onAdd: (id: string) => void;
};

export function SearchPanel({
  query,
  setQuery,
  results,
  loading,
  generating,
  reindexing,
  generationEnabled,
  semanticConfigured,
  canManageIndex,
  onSubmit,
  onSuggest,
  onGenerate,
  onCreate,
  modelLabel,
  onReindex,
  onRefreshDocs,
  onAdd,
}: SearchPanelProps) {
  const retrievalMode = results.some((result) => result.retrievalMode === 'hybrid') ? 'HYBRID SEARCH' : 'BM25 + SYNONYMS';

  return (
    <div className="assistant-panel">
      <div className="assistant-intro">
        <div className="assistant-icon"><Sparkles size={16} /></div>
        <div>
          <strong>Create an animation, find blocks, or build a graph</strong>
          <span>
            Describe a mathematical idea and Create animation plans a storyboard, builds validated blocks, checks the layout, renders a preview and inspects it before you review it.
            {modelLabel ? ` Model: ${modelLabel}.` : ''}
          </span>
        </div>
        <span className="retrieval-badge">{retrievalMode}</span>
      </div>

      <form className="assistant-form" onSubmit={(event) => void onSubmit(event)}>
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="e.g. graph a parabola, move a dot, gravity…"
        />
        <button type="submit" disabled={loading || !query.trim()}>
          {loading ? <LoaderCircle className="spin" size={15} /> : <Search size={14} />} Search registry
        </button>
        <button
          type="button"
          className="button button-quiet compact"
          disabled={loading || !query.trim()}
          onClick={onSuggest}
        >
          <Sparkles size={14} /> Suggest animations
        </button>
        <button
          type="button"
          className="button button-render compact"
          disabled={!generationEnabled || generating || query.trim().length < 5}
          onClick={onCreate}
        >
          {generating ? <LoaderCircle className="spin" size={15} /> : <Clapperboard size={14} />} Create animation
        </button>
        <button
          type="button"
          className="button button-compile compact"
          disabled={!generationEnabled || generating || !query.trim()}
          onClick={onGenerate}
        >
          {generating ? <LoaderCircle className="spin" size={15} /> : <Sparkles size={14} />} Generate graph
        </button>
        {canManageIndex && semanticConfigured && (
          <button
            type="button"
            className="button button-quiet compact"
            disabled={reindexing}
            onClick={onReindex}
          >
            {reindexing ? <LoaderCircle className="spin" size={15} /> : <Activity size={14} />}
            {reindexing ? 'Indexing' : 'Build search index'}
          </button>
        )}
        {canManageIndex && (
          <button
            type="button"
            className="button button-quiet compact"
            disabled={reindexing}
            onClick={onRefreshDocs}
          >
            {reindexing ? <LoaderCircle className="spin" size={15} /> : <Activity size={14} />}
            {reindexing ? 'Fetching docs' : 'Refresh Manim docs'}
          </button>
        )}
      </form>

      <div className="assistant-note">
        <AlertCircle size={13} />{' '}
        {generationEnabled
          ? 'Generation sends your prompt, current graph parameters, timeline, and retrieved documentation evidence to the configured LLM provider. Create animation also sends sampled preview frames for vision review unless it is turned off on the server. Generated additions are validated before they reach the canvas.'
          : 'Graph generation is disabled. Configure OpenAI credentials and a model, sign in to the Codex CLI, or configure a local Ollama model on the API server; indexed search works locally.'}
      </div>

      {semanticConfigured && (
        <div className="assistant-note">
          <AlertCircle size={13} /> Semantic search sends each query to the embedding provider.
          {canManageIndex ? ' Building the index or refreshing Manim docs can send indexed text to that provider.' : ''}
        </div>
      )}

      {results.length > 0 && (
        <div className="search-results">
          {results.map((result) => (
            <button key={result.component.id} onClick={() => onAdd(result.component.id)}>
              <span className={`library-item-icon ${accentClass(result.component.category)}`}>
                <BlockIcon token={result.component.presentation?.icon} category={result.component.category} size={14} />
              </span>
              <span>
                <strong>{result.component.name}</strong>
                <small>{result.component.description}</small>
                {result.evidence[0] && (
                  <small
                    className="source-citation"
                    title={`${result.evidence[0].sourceUrl} · ${result.evidence[0].sourceVersion}`}
                  >
                    Source: {result.evidence[0].sourceTitle}
                  </small>
                )}
              </span>
              <em>
                {result.matchKind === 'dependency'
                  ? 'Input'
                  : result.matchKind === 'companion'
                    ? 'Companion'
                    : result.score.toFixed(2)}
              </em>
              <Plus size={13} />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
