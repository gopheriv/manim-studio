import { useCallback, useState } from 'react';
import { Magnet, Rows3, Trash2 } from 'lucide-react';
import type { StudioTransportControls } from '../../hooks/useStudioTransport';
import type { Voice } from '../../live/useVoice';
import type {
  AccountStorage,
  AudioClip,
  Chapter,
  HealthStatus,
  MathFinding,
  ProjectAsset,
  ProjectDocument,
  RenderJob,
  SourceMapEntry,
  StoredRender,
  StudioEdge,
  StudioNode,
  TimelineEvent,
  TimeRange,
  ValidationIssue,
} from '../../types';
import { DOCK_TABS, type DockTab, type WorkspaceMessage } from '../../workspace/types';
import { ErrorBoundary } from '../ErrorBoundary';
import { TimelineEditor, TimelineTools } from '../timeline/TimelineEditor';
import { AssetsPanel } from './AssetsPanel';
import { AudioPanel } from './AudioPanel';
import { CodePanel } from './CodePanel';
import { RenderHistoryPanel, SceneRevisionHistory, StoragePanel, storedRenderLabel } from './HistoryPanels';
import { LogsPanel } from './LogsPanel';

const TAB_LABELS: Partial<Record<DockTab, string>> = { Code: 'Python', Logs: 'Log' };

export type WorkspaceDockProps = {
  dockTab: DockTab;
  onDockTabChange: (tab: DockTab) => void;
  openingExample: boolean;
  nodes: StudioNode[];
  edges: StudioEdge[];
  timeline: TimelineEvent[];
  chapters: Chapter[];
  audioTracks: AudioClip[];
  voice: Voice;
  tracks: boolean;
  magnet: boolean;
  onTracksChange: (tracks: boolean) => void;
  onMagnetChange: (magnet: boolean) => void;
  onSnapped: (text: string) => void;
  projectName: string;
  selectedNodeId: string | null;
  transport: StudioTransportControls;
  onTimelineChange: (timeline: TimelineEvent[], mergeKey?: string) => void;
  onAddAudioClip: (clip: AudioClip) => void;
  onUpdateAudioClip: (clipId: string, patch: Partial<AudioClip>) => void;
  onRemoveAudioClip: (clipId: string) => void;
  onAssetCreated: (asset: ProjectAsset) => void;
  onMessage: (message: WorkspaceMessage | null) => void;
  onSelectNode: (id: string | null) => void;
  onDeleteTimelineEvent: (id: string) => void;
  focusedIssue: ValidationIssue | undefined;
  currentProject: ProjectDocument | null;
  currentSceneId: string;
  health: HealthStatus | undefined;
  compiledCode: string;
  compiledStale: boolean;
  compileIssues: ValidationIssue[];
  sourceMap: SourceMapEntry[] | undefined;
  mathFindings: MathFinding[] | undefined;
  renderStale: boolean;
  renderBlocked: boolean;
  onRenderPart: (part: TimeRange) => void;
  job: RenderJob | null;
  logs: string;
  storage: AccountStorage | undefined;
  storageLoading: boolean;
  storageError: boolean;
  deletingRenderId: string | null;
  assets: ProjectAsset[];
  assetUploading: boolean;
  assistantRepairing: boolean;
  onRefreshHistory: () => void;
  onSelectHistoricalJob: (job: RenderJob) => void;
  onShowHistoricalLogs: (job: RenderJob) => void;
  onDeleteRender: (target: { id: string; label: string; sizeBytes?: number }) => void;
  onUploadAsset: (file: File) => void;
  onDeleteAsset: (assetId: string) => void;
  onCompile: () => void;
  onExportCode: () => void;
  onRepairGraph: () => void;
  onFocusIssue: (issue: ValidationIssue) => void;
  onFocusMathField: (nodeId: string, parameter: string) => void;
  onCancelRender: () => void;
};

export function WorkspaceDock({
  dockTab,
  onDockTabChange,
  openingExample,
  nodes,
  edges,
  timeline,
  chapters,
  audioTracks,
  voice,
  tracks,
  magnet,
  onTracksChange,
  onMagnetChange,
  onSnapped,
  projectName,
  selectedNodeId,
  transport,
  onTimelineChange,
  onAddAudioClip,
  onUpdateAudioClip,
  onRemoveAudioClip,
  onAssetCreated,
  onMessage,
  onSelectNode,
  onDeleteTimelineEvent,
  focusedIssue,
  currentProject,
  currentSceneId,
  health,
  compiledCode,
  compiledStale,
  compileIssues,
  sourceMap,
  mathFindings,
  renderStale,
  renderBlocked,
  onRenderPart,
  job,
  logs,
  storage,
  storageLoading,
  storageError,
  deletingRenderId,
  assets,
  assetUploading,
  assistantRepairing,
  onRefreshHistory,
  onSelectHistoricalJob,
  onShowHistoricalLogs,
  onDeleteRender,
  onUploadAsset,
  onDeleteAsset,
  onCompile,
  onExportCode,
  onRepairGraph,
  onFocusIssue,
  onFocusMathField,
  onCancelRender,
}: WorkspaceDockProps) {
  const [zoom, setZoom] = useState(1);
  const openAudio = useCallback(() => onDockTabChange('Audio'), [onDockTabChange]);
  const label = (tab: DockTab) => TAB_LABELS[tab] ?? tab;

  return (
    <section className="dock" aria-label={label(dockTab)} inert={openingExample} aria-busy={openingExample}>
      <div className="head">
        <div className="dock-tab-list">
          {DOCK_TABS.map((tab) => (
            <button
              key={tab}
              type="button"
              className={`tab dock-tab${dockTab === tab ? ' on' : ''}`}
              aria-pressed={dockTab === tab}
              onClick={() => onDockTabChange(tab)}
            >{label(tab)}</button>
          ))}
        </div>

        <div className="dock-actions">
          {dockTab === 'Timeline' && <>
            <TimelineTools transport={transport} zoom={zoom} renderBlocked={renderBlocked} onRenderPart={onRenderPart} onZoom={setZoom} />
            <button type="button" className="icon mini" onClick={() => onTimelineChange([])} disabled={!timeline.length} aria-label="Clear timeline" title="Clear timeline"><Trash2 size={14} /></button>
            <button type="button" className={`btn slim${magnet ? ' on' : ''}`} title="Snap to words" aria-pressed={magnet} onClick={() => onMagnetChange(!magnet)}><Magnet size={14} aria-hidden="true" /><span className="slim-label">Snap to words</span></button>
            <button type="button" className="btn slim" title={tracks ? 'Hide tracks' : 'Show tracks'} onClick={() => onTracksChange(!tracks)}>
              <Rows3 size={14} className="slim-only" aria-hidden="true" /><span className="slim-label">{tracks ? 'Hide tracks' : 'Show tracks'}</span></button>
          </>}
          {dockTab === 'Audio' && <span className="dim">{audioTracks.length} audio track{audioTracks.length === 1 ? '' : 's'}</span>}
          {dockTab === 'History' && <button type="button" className="btn slim" onClick={onRefreshHistory}>Refresh history</button>}
          {dockTab === 'Code' && <>
            {compiledCode && compiledStale && <span className="stale-output-label">STALE CODE</span>}
            {compiledCode && <button type="button" className="btn slim" onClick={onExportCode}>Export Python</button>}
            <button type="button" className="btn slim" onClick={onCompile}>Refresh code</button>
          </>}
          {dockTab === 'Logs' && job && <span className={`job-chip job-${job.status}`}>{job.status}</span>}
        </div>
      </div>

      <div className="dock-content">
        <ErrorBoundary key={dockTab} inline fallbackTitle={`${label(dockTab)} panel error`}>
          {dockTab === 'Timeline' && (
            <TimelineEditor
              nodes={nodes}
              edges={edges}
              events={timeline}
              chapters={chapters}
              audioTracks={audioTracks}
              voice={voice}
              zoom={zoom}
              tracks={tracks}
              magnet={magnet}
              onSnapped={onSnapped}
              issue={focusedIssue?.code.startsWith('timeline.') ? focusedIssue : undefined}
              selectedNodeId={selectedNodeId}
              transport={transport}
              onChange={onTimelineChange}
              onUpdateAudioClip={onUpdateAudioClip}
              onSelect={onSelectNode}
              onDelete={onDeleteTimelineEvent}
              onOpenAudio={openAudio}
            />
          )}

          {dockTab === 'Audio' && (
            <AudioPanel
              projectId={currentProject?.id ?? null}
              projectName={projectName}
              assets={assets}
              audioTracks={audioTracks}
              transport={transport.clock}
              onAddClip={onAddAudioClip}
              onUpdateClip={onUpdateAudioClip}
              onRemoveClip={onRemoveAudioClip}
              onAssetCreated={onAssetCreated}
              onMessage={onMessage}
            />
          )}

          {dockTab === 'History' && (
            <div className="history-tab">
              <StoragePanel
                storage={storage}
                loading={storageLoading}
                failed={storageError}
                deletingJobId={deletingRenderId}
                onDelete={(item: StoredRender) => onDeleteRender({
                  id: item.id,
                  label: storedRenderLabel(item),
                  sizeBytes: item.sizeBytes,
                })}
              />
              {currentProject && (
                <SceneRevisionHistory
                  projectId={currentProject.id}
                  sceneId={currentSceneId}
                  updatedAt={currentProject.updatedAt}
                />
              )}
              <RenderHistoryPanel
                projectId={currentProject?.id ?? null}
                selectedJobId={job?.id ?? null}
                deletingJobId={deletingRenderId}
                onSelect={onSelectHistoricalJob}
                onLogs={onShowHistoricalLogs}
                onDelete={(item) => onDeleteRender({
                  id: item.id,
                  label: new Date(item.createdAt).toLocaleString(),
                  sizeBytes: storage?.renders.find((stored) => stored.id === item.id)?.sizeBytes,
                })}
              />
            </div>
          )}

          {dockTab === 'Assets' && (
            <AssetsPanel
              projectId={currentProject?.id ?? null}
              assets={assets}
              uploading={assetUploading}
              onUpload={onUploadAsset}
              onDelete={onDeleteAsset}
            />
          )}

          {dockTab === 'Code' && (
            <CodePanel
              code={compiledCode}
              sourceLine={compiledStale ? undefined : sourceMap?.find((entry) => entry.nodeId === selectedNodeId)?.startLine}
              issues={compileIssues}
              findings={mathFindings}
              repairEnabled={Boolean(health?.llmConfigured)}
              repairing={assistantRepairing}
              onCompile={onCompile}
              onRepair={onRepairGraph}
              onIssue={compiledStale ? undefined : onFocusIssue}
              onMathField={onFocusMathField}
            />
          )}

          {dockTab === 'Logs' && (
            <LogsPanel
              text={logs}
              job={job}
              findings={renderStale ? undefined : mathFindings}
              onIssue={renderStale ? undefined : onFocusIssue}
              onMathField={onFocusMathField}
              onCancel={onCancelRender}
            />
          )}
        </ErrorBoundary>
      </div>
    </section>
  );
}
