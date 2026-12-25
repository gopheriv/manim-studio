import { Suspense, useCallback, useMemo, useState, type ReactNode, type RefObject, type SyntheticEvent } from 'react';
import { ArrowDownToLine, Captions, Gauge, LoaderCircle, Shapes, Video, Volume2, X } from 'lucide-react';
import { lazyPanel } from '../../lazyPanel';
import { partText } from '../../renderPart';
import { backendName, reuseText, type Recovery } from '../../renderRecovery';
import { api } from '../../api';
import { formatElapsed } from '../../renderStatus';
import { renderStageLabel } from '../../sceneOutputs';
import { sameSceneRevision, type SceneRevisionIdentity } from '../../sceneRevision';
import { usePlayheadAtTime, usePlayheadInPart } from '../../hooks/usePlayheadTime';
import type { StageChange } from '../../stage/gizmos';
import type { StudioTransport } from '../../transport/studioTransport';
import type { ParabolaLesson } from '../../hooks/useParabolaLesson';
import type {
  FormulaEngine,
  ProjectGraph,
  RenderBackend,
  RendererStatus,
  RenderJob,
  SceneConfig,
  StudioNode,
  TimelineEvent,
  TwinReport,
  ValidationIssue,
  VisualFinding,
} from '../../types';
import type { BusyAction } from '../../workspace/types';
import { SCENE_SCALE } from '../../live/axes';
import { blockNames } from '../../macros';
import { useStudio } from '../../store';
import { ErrorBoundary } from '../ErrorBoundary';
import TwinSummary from '../pipeline/TwinSummary';
import { StageRig } from '../stage/StageRig';
import { ParabolaLessonCard } from './ParabolaLessonCard';
import { RenderFailure, RenderProgressRow, RenderReady } from './RenderState';

const ApproximatePreview = lazyPanel(() => import('./ApproximatePreview'));
const VisualChecks = lazyPanel(() => import('./VisualChecks'));

const WARM_UP_NOTE = 'The first render warms up ManimCE and can take a minute or two. Later renders are faster.';

export type PreviewPanelProps = {
  previewMode: 'manim' | 'approximate';
  onPreviewModeChange: (mode: 'manim' | 'approximate') => void;
  scene: SceneConfig;
  /** The graph to show: the saved one, with values that are held or being dragged. */
  stageGraph: ProjectGraph;
  stageVariant: string;
  stageContent: string;
  /** Actions for the selected object, over the stage. */
  toolbar: ReactNode;
  /** Transport and live values, under the stage. */
  children: ReactNode;
  timeline: TimelineEvent[];
  nodes: StudioNode[];
  selectedNodeId: string | null;
  currentIdentity: SceneRevisionIdentity;
  transport: StudioTransport;
  playing?: boolean;
  onStageSelect?: (nodeId: string | null) => void;
  onCommitChanges?: (changes: ReadonlyMap<string, StageChange>) => void;
  previewVideoRef: RefObject<HTMLVideoElement | null>;
  previewFrame: { time: number; durationMs: number } | null;
  previewFrameUrl: string | null;
  previewFrameMatchesScene: boolean;
  previewFrameRequest: { time: number; startedAt: number } | null;
  previewFrameLoading: boolean;
  previewFrameElapsed: number | null;
  previewFrameError: string | null;
  manimWarm: boolean;
  job: RenderJob | null;
  jobQuality: SceneConfig['quality'] | undefined;
  jobExport: { label: string; detail: string } | null;
  renderActive: boolean;
  renderElapsed: number | null;
  renderStale: boolean;
  /** The graphics card would draw this render much faster. */
  renderSlowBackend: boolean;
  renderUnavailable: string | null;
  renderBlocked: boolean;
  rendererBackend: RenderBackend;
  formulas: FormulaEngine;
  renderReady: boolean;
  renderFailure: { title: string; issues: ValidationIssue[]; actions: Recovery[]; hasLog: boolean; warning?: boolean } | null;
  remoteRenderer: RendererStatus | null;
  busy: BusyAction;
  sceneExport: { label: string; detail: string };
  finalExport: { label: string; detail: string };
  canExportFinal: boolean;
  twinCheck: { identity: SceneRevisionIdentity; report: TwinReport } | null;
  twinChecking: boolean;
  assistantRepairing: boolean;
  activeParabolaLesson: ParabolaLesson | null;
  /** Shown in place of the lesson: the way in for a new user, or the next step of an empty scene. */
  hint?: ReactNode;
  onPreviewFrame: (time?: number) => void;
  onCheckLayout: () => void;
  onDismissTwinCheck: () => void;
  onOpenLogs: () => void;
  onFocusIssue: (issue: ValidationIssue) => void;
  onJumpToVisualFinding: (finding: Pick<VisualFinding, 'time' | 'nodeId' | 'message'> & { code: string }) => void;
  canRepairVisualFinding: (finding: VisualFinding) => boolean;
  onRepairVisualFinding: (index: number) => void;
  onRender: () => void;
  onRenderFinal: () => void;
  onOpenRendererSettings: () => void;
  onCancelRender: () => void;
  onUseGraphicsCard: () => void;
  onShowWholeScene: () => void;
  onRecoverRender: (action: Recovery) => void;
  onDismissRenderReady: () => void;
  onDismissRenderFailure: () => void;
  onStageUse: () => void;
};

export function PreviewPanel({
  previewMode,
  onPreviewModeChange,
  scene,
  stageGraph,
  stageVariant,
  stageContent,
  toolbar,
  children,
  timeline,
  nodes,
  selectedNodeId,
  currentIdentity,
  transport,
  playing = false,
  onStageSelect,
  onCommitChanges,
  previewVideoRef,
  previewFrame,
  previewFrameUrl,
  previewFrameMatchesScene,
  previewFrameRequest,
  previewFrameLoading,
  previewFrameElapsed,
  previewFrameError,
  manimWarm,
  job,
  jobQuality,
  jobExport,
  renderActive,
  renderElapsed,
  renderStale,
  renderSlowBackend,
  renderUnavailable,
  renderBlocked,
  rendererBackend,
  formulas,
  renderReady,
  renderFailure,
  remoteRenderer,
  busy,
  sceneExport,
  finalExport,
  canExportFinal,
  twinCheck,
  twinChecking,
  assistantRepairing,
  activeParabolaLesson,
  hint,
  onPreviewFrame,
  onCheckLayout,
  onDismissTwinCheck,
  onOpenLogs,
  onFocusIssue,
  onJumpToVisualFinding,
  canRepairVisualFinding,
  onRepairVisualFinding,
  onRender,
  onRenderFinal,
  onOpenRendererSettings,
  onCancelRender,
  onUseGraphicsCard,
  onShowWholeScene,
  onRecoverRender,
  onDismissRenderReady,
  onDismissRenderFailure,
  onStageUse,
}: PreviewPanelProps) {
  // A video of only a part of the scene is shown inside that part; Fast geometry fills in the rest.
  const part = job?.renderRange ?? null;
  const partStart = part?.start;
  const partEnd = part?.end;
  const insidePart = usePlayheadInPart(transport, part);
  const videoReady = job?.status === 'succeeded' && Boolean(job.artifactUrl);
  const hasVideo = videoReady && insidePart;
  // A still can be inspected when paused, but must never replace a playing MP4 as its clock crosses that time.
  const stillTime = previewFrameMatchesScene && !(hasVideo && playing) ? previewFrame?.time ?? null : null;
  const previewFrameCurrent = usePlayheadAtTime(transport, stillTime);
  const attachVideo = useCallback((video: HTMLVideoElement | null) => {
    previewVideoRef.current = video;
    // React can replay attach → detach → attach for one mounted video in development. Apply only
    // the final ref in this commit, so a throwaway detach cannot cancel the live-to-media play intent.
    queueMicrotask(() => {
      if (previewVideoRef.current === video) {
        transport.attachMedia(video, partStart === undefined || partEnd === undefined ? null : { start: partStart, end: partEnd });
      }
    });
  }, [partEnd, partStart, previewVideoRef, transport]);
  const chapters = useStudio((state) => state.chapters);
  const nodeNames = useMemo(() => blockNames(nodes, chapters), [chapters, nodes]);
  const previewFrameNote = !manimWarm
    ? WARM_UP_NOTE
    : (previewFrameElapsed ?? 0) >= 20
      ? 'Still rendering. Longer scenes take more time.'
      : null;

  // Fast geometry stays in place until the video has its picture at the time cursor, so the stage never goes dark.
  const [drawnJobId, setDrawnJobId] = useState<string | null>(null);
  const [videoFrom, setVideoFrom] = useState(previewMode);
  if (previewMode === 'approximate' && videoFrom !== 'approximate') setVideoFrom('approximate');
  const videoWaiting = previewMode === 'manim' && hasVideo && !previewFrameCurrent && drawnJobId !== job?.id;
  const outsidePart = previewMode === 'manim' && videoReady && !insidePart && !previewFrameCurrent;
  const showGeometry = previewMode === 'approximate' || outsidePart || (videoWaiting && (part !== null || videoFrom === 'approximate'));
  const noteDrawn = (event: SyntheticEvent<HTMLVideoElement>) => {
    const video = event.currentTarget;
    if (job && !video.seeking && video.readyState >= 2) { setDrawnJobId(job.id); setVideoFrom('manim'); }
  };
  const reused = job?.status === 'succeeded' ? reuseText(job) : null;

  const rig = { frameWidth: scene.frameWidth, frameHeight: scene.frameHeight, scale: SCENE_SCALE, background: scene.background };

  return (
    <section className="stagecol" aria-label="Stage">
      <ErrorBoundary inline fallbackTitle="Preview error">
        <div className="fit preview-stage" onPointerDownCapture={onStageUse}>
          {showGeometry && (
            <Suspense fallback={<StageRig {...rig}><div className="preview-empty is-late" role="status">Loading approximate preview…</div></StageRig>}>
              <ApproximatePreview
                graph={stageGraph}
                timeline={timeline}
                scene={scene}
                transport={transport}
                duration={transport.getSnapshot().duration}
                revision={currentIdentity.revision}
                variant={stageVariant}
                content={stageContent}
                selectedNodeId={selectedNodeId}
                nodes={nodes}
                nodeNames={nodeNames}
                playing={playing}
                onSelect={(nodeId) => onFocusIssue({ code: 'preview.framing', message: '', nodeId })}
                onStageSelect={onStageSelect}
                onCommitChanges={onCommitChanges}
              />
            </Suspense>
          )}
          {previewMode === 'manim' && !outsidePart && <div className={`stage-layer${showGeometry ? ' is-waiting' : ''}`}><StageRig {...rig}>{previewFrameCurrent && previewFrameUrl ? (
            <img
              className="preview-still"
              src={previewFrameUrl}
              alt={`Manim still frame at ${previewFrame?.time.toFixed(2)} seconds`}
            />
          ) : job?.status === 'succeeded' && job.artifactUrl ? (
            <video
              key={job.id}
              ref={attachVideo}
              controls
              playsInline
              preload="auto"
              src={job.artifactUrl}
              onLoadedMetadata={(event) => {
                event.currentTarget.currentTime = Math.min(Math.max(0, transport.getTime() - (partStart ?? 0)), event.currentTarget.duration);
              }}
              onLoadedData={noteDrawn}
              onCanPlay={noteDrawn}
              onSeeked={noteDrawn}
              onError={() => { if (job) setDrawnJobId(job.id); }}
            >
              {job.subtitlesUrl && (
                <track kind="subtitles" src={job.subtitlesUrl} srcLang="en" label="Captions" default />
              )}
            </video>
          ) : (
            <div className="preview-empty">
              {!renderActive && (
                <>
                  <strong>{job ? renderStageLabel(job) : 'No render yet'}</strong>
                  <span>{job?.message ?? 'Render the scene, or use Preview frame for one still.'}</span>
                </>
              )}
            </div>
          )}</StageRig></div>}
          {toolbar}
        </div>
      </ErrorBoundary>
      {children}

      {job && renderActive && (
        <RenderProgressRow
          job={job}
          label={[jobExport?.label, part && partText(part)].filter(Boolean).join(' · ') || null}
          backend={rendererBackend}
          elapsed={renderElapsed}
          note={manimWarm || (job.progress?.percent ?? 0) > 0 ? null : WARM_UP_NOTE}
          onCancel={onCancelRender}
          onUseGraphicsCard={renderSlowBackend ? onUseGraphicsCard : undefined}
          onShowBlock={(nodeId) => onFocusIssue({ code: 'render.progress', message: '', nodeId })}
        />
      )}

      {renderReady && <RenderReady stale={renderStale} onShow={() => onPreviewModeChange('manim')} onDismiss={onDismissRenderReady} />}

      {renderFailure && !renderActive && !previewFrameLoading && (
        <RenderFailure
          title={renderFailure.title}
          warning={renderFailure.warning}
          issues={renderFailure.issues}
          actions={renderFailure.actions}
          nodeName={(nodeId) => nodeNames.get(nodeId)}
          busy={renderBlocked}
          onShowBlock={onFocusIssue}
          onRecover={onRecoverRender}
          onOpenLog={renderFailure.hasLog ? onOpenLogs : undefined}
          onDismiss={onDismissRenderFailure}
        />
      )}

      {renderUnavailable && !renderActive && (
        <div className="renderer-unavailable" role="status" aria-label="Rendering unavailable">
          <strong>Rendering is unavailable</strong>
          <span>{renderUnavailable}</span>
          {previewMode !== 'approximate' && (
            <button className="text-button" onClick={() => onPreviewModeChange('approximate')}>
              <Shapes size={13} /> Use Fast geometry
            </button>
          )}
        </div>
      )}

      {previewFrameRequest && (
        <div className="preview-progress" role="status" aria-label="Frame preview progress">
          <LoaderCircle size={13} className="spin" aria-hidden="true" />
          <span>Rendering frame at {previewFrameRequest.time.toFixed(2)}s</span>
          <span className="progress-elapsed" role="timer">{formatElapsed(previewFrameElapsed ?? 0)}</span>
          {previewFrameNote && <small className="progress-note">{previewFrameNote}</small>}
        </div>
      )}

      <div className="preview-controls">
        <select
          aria-label="Preview mode"
          value={previewMode}
          onChange={(event) => onPreviewModeChange(event.target.value as 'manim' | 'approximate')}
        >
          <option value="manim">Manim output</option>
          <option value="approximate">Fast geometry</option>
        </select>

        <button
          type="button"
          className="text-button renderer-pill-button"
          onClick={onOpenRendererSettings}
          title="Open Renderer & GPU Settings"
        >
          <Video size={13} />
          <span className="slim-label">{previewMode === 'approximate'
            ? 'Renderer'
            : `ManimCE · ${backendName(rendererBackend)}${formulas === 'builtin' ? ' · Built-in formulas' : ''}${remoteRenderer ? ' · Remote' : ''}`}
          {previewMode === 'manim' && previewFrameCurrent && previewFrame
            ? ` · ${previewFrame.time.toFixed(2)}s · ${(previewFrame.durationMs / 1000).toFixed(2)}s`
            : ''}</span>
        </button>

        <div>
          <button
            className="text-button"
            onClick={() => onPreviewFrame()}
            disabled={previewFrameLoading || renderUnavailable !== null}
            title={renderUnavailable ?? 'Render a ManimCE still frame at the playhead'}
          >
            {previewFrameLoading ? <LoaderCircle size={13} className="spin" /> : <Gauge size={13} />}
            <span className="slim-label">{previewFrameLoading ? 'Rendering frame' : 'Preview frame'}</span>
          </button>

          <button
            className="text-button"
            onClick={onCheckLayout}
            disabled={twinChecking}
            title="Simulate the scene without Manim and check framing, overlaps and empty frames"
          >
            {twinChecking ? <LoaderCircle size={13} className="spin" /> : <Shapes size={13} />}
            <span className="slim-label">{twinChecking ? 'Checking' : 'Check layout'}</span>
          </button>

          {part && videoReady && <span className="part-label">
            <button type="button" className="link" title="Go to the start of this video" onClick={() => transport.seek(part.start)}>Only {partText(part)}</button>
            <button type="button" className="icon tiny" aria-label="Back to the whole scene" title="Back to the whole scene" onClick={onShowWholeScene}><X size={12} /></button>
          </span>}
          {job && renderStale && <span className="stale-output-label">STALE OUTPUT</span>}
          {reused && <span title={reused}>{job?.reused ? 'Reused picture' : 'Reused animations'}</span>}

          {job?.status === 'succeeded' && job.hasAudio && (
            <span className="audio-muxed-badge" title="AAC audio track muxed into this MP4">
              <Volume2 size={11} /> Audio muxed
            </span>
          )}

          {job?.status === 'succeeded' && job.artifactUrl && (
            <a className="text-button" href={job.artifactUrl} download={`manim-studio-${job.id}.mp4`}>
              <ArrowDownToLine size={13} /> Download MP4{jobExport ? ` · ${jobExport.label}` : ''}{part ? ' · part' : ''}
            </a>
          )}

          {job?.status === 'succeeded' && job.subtitlesUrl && (
            <a className="text-button" href={api.subtitlesUrl(job.id, 'srt')} download={`manim-studio-${job.id}.srt`}>
              <Captions size={13} /> Download SRT
            </a>
          )}

          {job?.manifestUrl && (
            <a className="text-button" href={job.manifestUrl} target="_blank" rel="noreferrer">Manifest</a>
          )}

          {job?.manifestUrl && job.visualStatus && (
            <Suspense fallback={<span className="text-button">Visual checks…</span>}>
              <VisualChecks
                key={job.id}
                job={job}
                onJump={onJumpToVisualFinding}
                canRepair={canRepairVisualFinding}
                onRepair={onRepairVisualFinding}
                repairing={assistantRepairing}
              />
            </Suspense>
          )}

        </div>

        {previewFrameError && <span className="preview-frame-error" role="alert">{previewFrameError}</span>}
      </div>

      {twinCheck && sameSceneRevision(twinCheck.identity, currentIdentity) && (
        <TwinSummary
          report={twinCheck.report}
          onDismiss={onDismissTwinCheck}
          onFocusNode={(nodeId, text, code) => onFocusIssue({ code, message: text, nodeId })}
        />
      )}

      {!activeParabolaLesson && hint}
      {activeParabolaLesson && (
        <ParabolaLessonCard
          lesson={activeParabolaLesson}
          busy={busy}
          renderActive={renderActive}
          renderBlocked={renderBlocked}
          renderUnavailable={renderUnavailable}
          previewFrameLoading={previewFrameLoading}
          previewFrameElapsed={previewFrameElapsed}
          sceneExport={sceneExport}
          finalExport={finalExport}
          canExportFinal={canExportFinal}
          job={part ? null : job}
          jobQuality={part ? undefined : jobQuality}
          jobExport={part ? null : jobExport}
          onSelectShift={() => onFocusIssue({
            code: 'lesson.focus',
            message: 'Select the vertical shift block.',
            nodeId: activeParabolaLesson.shiftNodeId,
            edgeId: null,
          })}
          onPreviewAtFive={() => onPreviewFrame(5)}
          onRender={onRender}
          onRenderFinal={onRenderFinal}
        />
      )}
    </section>
  );
}
