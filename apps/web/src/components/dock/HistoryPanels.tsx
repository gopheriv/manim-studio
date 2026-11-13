import { AlertCircle, ArrowDownToLine, History as HistoryIcon, LoaderCircle, Terminal } from 'lucide-react';
import { api } from '../../api';
import { renderStageLabel } from '../../sceneOutputs';
import type { RenderJob } from '../../types';
import { useQueryWrapper } from '../../workspace/queries';

export function SceneRevisionHistory({ projectId, sceneId, updatedAt }: { projectId: string; sceneId: string; updatedAt: string }) {
  const query = useQueryWrapper(['scene-revisions', projectId, sceneId, updatedAt], () => api.sceneRevisions(projectId, sceneId), 15_000, true);
  if (query.isError) return <p className="revision-history" role="status">Could not load saved scene revisions.</p>;
  if (!query.data?.length) return null;
  return <details className="revision-history" open>
    <summary>Saved scene revisions</summary>
    <ul>{query.data.map((entry) => <li key={entry.id}>
      <strong>{entry.patch.reason}</strong> <time dateTime={entry.applied_at}>{new Date(entry.applied_at).toLocaleString()}</time>
    </li>)}</ul>
  </details>;
}

export function RenderHistoryPanel({ projectId, jobs, loading, failed, selectedJobId, onSelect, onLogs }: { projectId: string | null; jobs: RenderJob[]; loading: boolean; failed: boolean; selectedJobId: string | null; onSelect: (job: RenderJob) => void; onLogs: (job: RenderJob) => void }) {
  if (!projectId) return <div className="history-empty"><HistoryIcon size={18} /><strong>Save this project to keep render history</strong><span>Renders from saved projects remain available when you reopen them.</span></div>;
  if (loading && jobs.length === 0) return <div className="history-empty"><LoaderCircle className="spin" size={17} /><strong>Loading render history</strong></div>;
  if (failed && jobs.length === 0) return <div className="history-empty"><AlertCircle size={17} /><strong>Could not load render history</strong><span>Refresh history to try again.</span></div>;
  if (jobs.length === 0) return <div className="history-empty"><HistoryIcon size={18} /><strong>No renders for this project yet</strong><span>Render the active scene to create the first history entry.</span></div>;
  return <div className="render-history-list">{jobs.map((item) => <div className={`render-history-row ${selectedJobId === item.id ? 'history-row-selected' : ''}`} key={item.id}>
    <button className="render-history-main" onClick={() => onSelect(item)} aria-pressed={selectedJobId === item.id}>
      <span className={`job-chip job-${item.status}`}>{renderStageLabel(item)}</span>
      <span className="render-history-copy"><strong>{new Date(item.createdAt).toLocaleString()}</strong><small>{item.message || (item.artifactUrl ? 'Verified MP4 is ready to preview.' : 'Open logs for render details.')}</small></span>
    </button>
    <div className="render-history-actions">{item.artifactUrl && <a className="text-button" href={item.artifactUrl} download={`manim-studio-${item.id}.mp4`}><ArrowDownToLine size={12} /> MP4</a>}{item.manifestUrl && <a className="text-button" href={item.manifestUrl} target="_blank" rel="noreferrer">Manifest</a>}<button className="text-button" onClick={() => onLogs(item)}><Terminal size={12} /> Logs</button></div>
  </div>)}</div>;
}
