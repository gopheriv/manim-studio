import { lazy, Suspense, type FormEvent } from 'react';
import {
  ArrowDownToLine,
  Clock3,
  Code2,
  FilePlus2,
  History as HistoryIcon,
  Sparkles,
  Terminal,
  Trash2,
  Volume2,
} from 'lucide-react';
import { browserWorkspace } from '../../api';
import type { StudioTransportControls } from '../../hooks/useStudioTransport';
import { sameSceneRevision, type SceneRevisionIdentity } from '../../sceneRevision';
import type {
  AccountStorage,
  AudioClip,
  ComponentDefinition,
  GraphProposalReview,
  HealthStatus,
  MathFinding,
  PipelineRun,
  ProjectAsset,
  ProjectDocument,
  ProjectGraph,
  RenderJob,
  SearchResult,
  SourceMapEntry,
  StoredRender,
  StudioEdge,
  StudioNode,
  TimelineEvent,
  ValidationIssue,
} from '../../types';
import { DOCK_TABS, type BusyAction, type DockTab, type WorkspaceMessage } from '../../workspace/types';
import { ErrorBoundary } from '../ErrorBoundary';
import { TimelineEditor } from '../timeline/TimelineEditor';
import { AssetsPanel } from './AssetsPanel';
import { AudioPanel } from './AudioPanel';
import { CodePanel } from './CodePanel';
import { RenderHistoryPanel, SceneRevisionHistory, StoragePanel, storedRenderLabel } from './HistoryPanels';
import { LogsPanel } from './LogsPanel';
import { SearchPanel } from './SearchPanel';

const PipelineRunPanel = lazy(() => import('../pipeline/PipelineRunPanel'));
const ProposalReview = lazy(() => import('../proposals/ProposalReview'));

export type WorkspaceDockProps = {
  dockTab: DockTab;
  onDockTabChange: (tab: DockTab) => void;
  openingExample: boolean;
  nodes: StudioNode[];
  edges: StudioEdge[];
  timeline: TimelineEvent[];
  audioTracks: AudioClip[];
  projectName: string;
  selectedNodeId: string | null;
  playheadTime: number;
  transport?: StudioTransportControls;
  onPlayheadChange: (time: number) => void;
  onTimelineChange: (timeline: TimelineEvent[]) => void;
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
  currentGraph: ProjectGraph;
  currentIdentity: SceneRevisionIdentity;
  dirty: boolean;
  components: ComponentDefinition[];
  health: HealthStatus | undefined;
  compiledCode: string;
  compiledStale: boolean;
  compileIssues: ValidationIssue[];
  sourceMap: SourceMapEntry[] | undefined;
  mathFindings: MathFinding[] | undefined;
  renderStale: boolean;
  job: RenderJob | null;
  renderActive: boolean;
  busy: BusyAction;
  logs: string;
  storage: AccountStorage | undefined;
  storageLoading: boolean;
  storageError: boolean;
  renderHistory: RenderJob[];
  renderHistoryLoading: boolean;
  renderHistoryError: boolean;
  deletingRenderId: string | null;
  assets: ProjectAsset[];
  assetUploading: boolean;
  pipelineRun: PipelineRun | null;
  hasApprovedPipeline: boolean;
  proposal: { review: GraphProposalReview; identity: SceneRevisionIdentity } | null;
  proposalDecision: 'apply' | 'reject' | null;
  canCancelDirectProposal: boolean;
  assistantQuery: string;
  onAssistantQueryChange: (query: string) => void;
  assistantResults: SearchResult[];
  assistantLoading: boolean;
  assistantGenerating: boolean;
  assistantRepairing: boolean;
  assistantReindexing: boolean;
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
  onCancelPipeline: () => void;
  onRenderApprovedFinal: () => void;
  onApplyProposal: (commit: boolean, candidateJobId?: string) => void;
  onRejectProposal: () => void;
  onRepairProposalCandidate: (index: number) => void;
  onCancelDirectProposal: () => void;
  onSearchSubmit: (event: FormEvent<HTMLFormElement>) => void;
  onSuggestAnimations: () => void;
  onGenerateGraph: () => void;
  onCreateAnimation: () => void;
  onReindexKnowledge: (includeUpstream?: boolean) => void;
  onAddComponent: (id: string) => void;
};

function tabIcon(tab: DockTab) {
  switch (tab) {
    case 'Timeline': return <Clock3 size={14} />;
    case 'Audio': return <Volume2 size={14} />;
    case 'History': return <HistoryIcon size={14} />;
    case 'Assets': return <FilePlus2 size={14} />;
    case 'Code': return <Code2 size={14} />;
    case 'AI Search': return <Sparkles size={14} />;
    case 'Logs': return <Terminal size={14} />;
  }
}

export function WorkspaceDock({
  dockTab,
  onDockTabChange,
  openingExample,
  nodes,
  edges,
  timeline,
  audioTracks,
  projectName,
  selectedNodeId,
  playheadTime,
  transport,
  onPlayheadChange,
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
  currentGraph,
  currentIdentity,
  dirty,
  components,
  health,
  compiledCode,
  compiledStale,
  compileIssues,
  sourceMap,
  mathFindings,
  renderStale,
  job,
  renderActive,
  busy,
  logs,
  storage,
  storageLoading,
  storageError,
  renderHistory,
  renderHistoryLoading,
  renderHistoryError,
  deletingRenderId,
  assets,
  assetUploading,
  pipelineRun,
  hasApprovedPipeline,
  proposal,
  proposalDecision,
  canCancelDirectProposal,
  assistantQuery,
  onAssistantQueryChange,
  assistantResults,
  assistantLoading,
  assistantGenerating,
  assistantRepairing,
  assistantReindexing,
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
  onCancelPipeline,
  onRenderApprovedFinal,
  onApplyProposal,
  onRejectProposal,
  onRepairProposalCandidate,
  onCancelDirectProposal,
  onSearchSubmit,
  onSuggestAnimations,
  onGenerateGraph,
  onCreateAnimation,
  onReindexKnowledge,
  onAddComponent,
}: WorkspaceDockProps) {
  const modelLabel = health?.llmModel
    ? `${health.llmModel}${health.reasoningEffort ? ` · ${health.reasoningEffort} reasoning` : ''}${health.llmModelVerified === false ? ' · unverified' : ''}`
    : null;

  return (
    <section className="dock-panel panel" inert={openingExample} aria-busy={openingExample}>
      <div className="dock-tabs">
        <div className="dock-tab-list">
          {DOCK_TABS.map((tab) => (
            <button
              key={tab}
              className={`dock-tab ${dockTab === tab ? 'active' : ''}`}
              onClick={() => onDockTabChange(tab)}
            >
              {tabIcon(tab)}
              {tab}
              {tab === 'Audio' && audioTracks.length > 0 && <span className="tab-state-dot" />}
              {tab === 'Code' && compiledCode && <span className="tab-state-dot" />}
            </button>
          ))}
        </div>

        <div className="dock-actions">
          {dockTab === 'Timeline' && (
            <button className="icon-button" onClick={() => onTimelineChange([])} title="Clear timeline">
              <Trash2 size={14} />
            </button>
          )}
          {dockTab === 'Audio' && (
            <span className="retrieval-badge">
              {audioTracks.length} AUDIO TRACK{audioTracks.length === 1 ? '' : 'S'}
            </span>
          )}
          {dockTab === 'History' && (
            <button className="text-button" onClick={onRefreshHistory}>
              <HistoryIcon size={13} /> Refresh history
            </button>
          )}
          {dockTab === 'Assets' && <span className="retrieval-badge">PROJECT MEDIA</span>}
          {dockTab === 'Code' && (
            <>
              {compiledCode && (
                <>
                  {compiledStale && <span className="stale-output-label">STALE CODE</span>}
                  <button className="text-button" onClick={onExportCode}>
                    <ArrowDownToLine size={13} /> Export Python
                  </button>
                </>
              )}
              <button className="text-button" onClick={onCompile}>
                <Code2 size={13} /> Refresh code
              </button>
            </>
          )}
          {dockTab === 'AI Search' && <span className="retrieval-badge">REGISTRY RETRIEVAL</span>}
          {dockTab === 'Logs' && job && <span className={`job-chip job-${job.status}`}>{job.status}</span>}
        </div>
      </div>

      <div className="dock-content">
        <ErrorBoundary key={dockTab} inline fallbackTitle={`${dockTab} panel error`}>
          {dockTab === 'Timeline' && (
            <TimelineEditor
              nodes={nodes}
              edges={edges}
              events={timeline}
              audioTracks={audioTracks}
              issue={focusedIssue?.code.startsWith('timeline.') ? focusedIssue : undefined}
              selectedNodeId={selectedNodeId}
              playheadTime={playheadTime}
              transport={transport}
              onPlayheadChange={onPlayheadChange}
              onChange={onTimelineChange}
              onUpdateAudioClip={onUpdateAudioClip}
              onSelect={onSelectNode}
              onDelete={onDeleteTimelineEvent}
              onOpenAudio={() => onDockTabChange('Audio')}
            />
          )}

          {dockTab === 'Audio' && (
            <AudioPanel
              projectId={currentProject?.id ?? null}
              projectName={projectName}
              assets={assets}
              audioTracks={audioTracks}
              playheadTime={playheadTime}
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
                jobs={renderHistory}
                loading={renderHistoryLoading}
                failed={renderHistoryError}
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

          {dockTab === 'AI Search' && (
            <>
              {pipelineRun && (
                <Suspense fallback={<div className="pipeline-run" role="status">Loading AI animation pipeline…</div>}>
                  <PipelineRunPanel
                    run={pipelineRun}
                    onCancel={onCancelPipeline}
                    onFocusNode={(nodeId, text) => onFocusIssue({ code: 'pipeline.focus', message: text, nodeId })}
                    onRenderFinal={hasApprovedPipeline ? onRenderApprovedFinal : undefined}
                    canRenderFinal={busy !== 'render' && !renderActive}
                  />
                </Suspense>
              )}

              {proposal && (
                <Suspense fallback={<div className="proposal-review" role="status">Loading proposal review…</div>}>
                  <ProposalReview
                    key={proposal.review.runId ?? proposal.review.ir_digest}
                    proposal={proposal.review}
                    baseGraph={currentGraph}
                    baseTimeline={timeline}
                    components={components}
                    stale={!sameSceneRevision(proposal.identity, currentIdentity)}
                    applying={proposalDecision === 'apply'}
                    rejecting={proposalDecision === 'reject'}
                    repairing={assistantRepairing}
                    onApply={(candidateJobId) => onApplyProposal(false, candidateJobId)}
                    onCommit={currentProject && !dirty ? (candidateJobId) => onApplyProposal(true, candidateJobId) : undefined}
                    onReject={onRejectProposal}
                    onRepair={onRepairProposalCandidate}
                  />
                </Suspense>
              )}

              {canCancelDirectProposal && (
                <button className="button button-quiet compact" onClick={onCancelDirectProposal}>
                  Cancel proposal
                </button>
              )}

              <SearchPanel
                query={assistantQuery}
                setQuery={onAssistantQueryChange}
                results={assistantResults}
                loading={assistantLoading}
                generating={assistantGenerating || assistantRepairing || Boolean(proposalDecision)}
                reindexing={assistantReindexing}
                generationEnabled={Boolean(health?.llmConfigured)}
                semanticConfigured={Boolean(health?.semanticRetrievalConfigured)}
                canManageIndex={!browserWorkspace().hosted}
                onSubmit={onSearchSubmit}
                onSuggest={onSuggestAnimations}
                onGenerate={onGenerateGraph}
                onCreate={onCreateAnimation}
                modelLabel={modelLabel}
                onReindex={() => onReindexKnowledge(false)}
                onRefreshDocs={() => onReindexKnowledge(true)}
                onAdd={onAddComponent}
              />
            </>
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
