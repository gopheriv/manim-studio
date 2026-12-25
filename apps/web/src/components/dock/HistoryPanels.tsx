import { AlertCircle, ArrowDownToLine, HardDrive, History as HistoryIcon, LoaderCircle, Terminal, Trash2 } from 'lucide-react';
import { partText } from '../../renderPart';
import { renderStageLabel } from '../../sceneOutputs';
import type { AccountStorage, RenderJob, StoredRender } from '../../types';
import { useStudioQueryRenderHistory, useStudioQuerySceneRevisions } from '../../workspace/queries';
import { formatBytes } from './AssetsPanel';

export function SceneRevisionHistory({ projectId, sceneId, updatedAt }: { projectId: string; sceneId: string; updatedAt: string }) {
  const query = useStudioQuerySceneRevisions(projectId, sceneId, updatedAt);
  if (query.isError) return <p className="revision-history" role="status">Could not load saved scene revisions.</p>;
  if (!query.data?.length) return null;
  return <details className="revision-history" open>
    <summary>Saved scene revisions</summary>
    <ul>{query.data.map((entry) => <li key={entry.id}>
      <strong>{entry.patch.reason}</strong> <time dateTime={entry.applied_at}>{new Date(entry.applied_at).toLocaleString()}</time>
    </li>)}</ul>
  </details>;
}

const renderInProgress = (job: RenderJob) => job.status === 'queued' || job.status === 'running';

export function RenderHistoryPanel({ projectId, selectedJobId, deletingJobId, onSelect, onLogs, onDelete }: { projectId: string | null; selectedJobId: string | null; deletingJobId: string | null; onSelect: (job: RenderJob) => void; onLogs: (job: RenderJob) => void; onDelete: (job: RenderJob) => void }) {
  // Observing this query here keeps the editor from loading render history before the dock opens.
  const query = useStudioQueryRenderHistory(projectId);
  const jobs = query.data?.pages.flatMap(page => page.jobs) ?? [];
  if (!projectId) return <div className="history-empty"><HistoryIcon size={18} /><strong>Save this project to keep render history</strong><span>Renders from saved projects remain available when you reopen them.</span></div>;
  if (query.isLoading && jobs.length === 0) return <div className="history-empty"><LoaderCircle className="spin" size={17} /><strong>Loading render history</strong></div>;
  if (query.isError && jobs.length === 0) return <div className="history-empty"><AlertCircle size={17} /><strong>Could not load render history</strong><span>Refresh history to try again.</span></div>;
  if (jobs.length === 0) return <div className="history-empty"><HistoryIcon size={18} /><strong>No renders for this project yet</strong><span>Render the active scene to create the first history entry.</span></div>;
  return <div className="render-history-list">{jobs.map((item) => <div className={`render-history-row ${selectedJobId === item.id ? 'history-row-selected' : ''}`} key={item.id}>
    <button className="render-history-main" onClick={() => onSelect(item)} aria-pressed={selectedJobId === item.id}>
      <span className={`job-chip job-${item.status}`}>{renderStageLabel(item)}</span>
      <span className="render-history-copy"><strong>{new Date(item.createdAt).toLocaleString()}{item.renderRange ? ` · only ${partText(item.renderRange)}` : ''}</strong><small>{item.message || (item.artifactUrl ? 'Verified MP4 is ready to preview.' : 'Open logs for render details.')}</small></span>
    </button>
    <div className="render-history-actions">{item.artifactUrl && <a className="text-button" href={item.artifactUrl} download={`manim-studio-${item.id}.mp4`}><ArrowDownToLine size={12} /> MP4</a>}{item.manifestUrl && <a className="text-button" href={item.manifestUrl} target="_blank" rel="noreferrer">Manifest</a>}<button className="text-button" onClick={() => onLogs(item)}><Terminal size={12} /> Logs</button>
      {!renderInProgress(item) && <button className="text-button danger-text" onClick={() => onDelete(item)} disabled={deletingJobId === item.id}
        aria-label={`Delete render from ${new Date(item.createdAt).toLocaleString()}`} title={item.artifactUrl ? 'Delete this MP4 and its logs to free storage' : 'Delete this render and its logs'}>
        {deletingJobId === item.id ? <LoaderCircle className="spin" size={12} /> : <Trash2 size={12} />} Delete</button>}
    </div>
  </div>)}
    {query.isFetchNextPageError && <p role="alert">Could not load older renders. Try again.</p>}
    {query.hasNextPage && <button type="button" className="text-button" disabled={query.isFetching}
      onClick={() => { void query.fetchNextPage({ cancelRefetch: false }); }}>Load older renders</button>}
  </div>;
}

export function storedRenderLabel(item: StoredRender) {
  const where = item.projectName ?? 'a deleted project or unsaved draft';
  // Single-scene projects name their scene after the project; don't repeat it.
  return item.sceneName && item.sceneName !== item.projectName ? `${where} · ${item.sceneName}` : where;
}

/** Account-wide storage, including MP4s whose project no longer exists, so people can always free space. */
export function StoragePanel({ storage, loading, failed, deletingJobId, onDelete }: { storage: AccountStorage | undefined; loading: boolean; failed: boolean; deletingJobId: string | null; onDelete: (item: StoredRender) => void }) {
  if (!storage) {
    return <section className="storage-panel" aria-label="Storage"><div className="storage-summary"><HardDrive size={14} />
      <strong>Storage</strong><span>{loading ? 'Checking storage use…' : failed ? 'Could not load storage use. Refresh history to try again.' : ''}</span></div></section>;
  }
  const { usedBytes, limitBytes, renderBytes, assetBytes, renders } = storage;
  const ratio = limitBytes ? Math.min(1, usedBytes / limitBytes) : 0;
  const level = ratio >= 1 ? 'full' : ratio >= 0.9 ? 'nearly-full' : 'ok';
  return <section className={`storage-panel storage-${level}`} aria-label="Storage">
    <div className="storage-summary">
      <HardDrive size={14} />
      <strong>Storage</strong>
      <span>{formatBytes(usedBytes)}{limitBytes ? ` of ${formatBytes(limitBytes)}` : ''} used</span>
      {limitBytes && <div className="storage-meter" role="meter" aria-label="Storage used" aria-valuemin={0} aria-valuemax={limitBytes} aria-valuenow={usedBytes}
        aria-valuetext={`${formatBytes(usedBytes)} of ${formatBytes(limitBytes)}`}><span style={{ width: `${Math.round(ratio * 100)}%` }} /></div>}
      <small>MP4s {formatBytes(renderBytes)} · uploads {formatBytes(assetBytes)}</small>
    </div>
    {level !== 'ok' && <p className="storage-warning" role="alert">{level === 'full'
      ? 'Storage is full. New renders and uploads are refused until you delete MP4s or uploaded files you no longer need.'
      : 'Storage is almost full. Delete MP4s you no longer need before your next export.'}</p>}
    {renders.length > 0 && <details className="storage-renders" open={level !== 'ok'}>
      <summary>Stored MP4s ({renders.length}) · largest first</summary>
      <ul>{[...renders].sort((a, b) => b.sizeBytes - a.sizeBytes).map((item) => <li key={item.id}>
        <span className="storage-render-copy"><strong>{storedRenderLabel(item)}</strong>
          <small>{new Date(item.createdAt).toLocaleString()} · {item.quality === 'production' ? '1080p' : '480p'} · {formatBytes(item.sizeBytes)}</small></span>
        <a className="text-button" href={item.artifactUrl} download={`manim-studio-${item.id}.mp4`}><ArrowDownToLine size={12} /> MP4</a>
        <button className="text-button danger-text" onClick={() => onDelete(item)} disabled={deletingJobId === item.id}
          aria-label={`Delete MP4 from ${storedRenderLabel(item)}, ${new Date(item.createdAt).toLocaleString()}`}>
          {deletingJobId === item.id ? <LoaderCircle className="spin" size={12} /> : <Trash2 size={12} />} Delete</button>
      </li>)}</ul>
    </details>}
  </section>;
}
