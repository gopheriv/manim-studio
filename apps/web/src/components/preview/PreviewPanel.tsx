import { lazy, Suspense, useCallback, useMemo, type RefObject } from 'react';
import { ArrowDownToLine, Captions, Gauge, LoaderCircle, Shapes, Video, Volume2 } from 'lucide-react';
import { api } from '../../api';
import { formatElapsed } from '../../renderStatus';
import { renderStageLabel } from '../../sceneOutputs';
import { sameSceneRevision, type SceneRevisionIdentity } from '../../sceneRevision';
import { usePlayheadAtTime } from '../../hooks/usePlayheadTime';
import type { StudioTransport } from '../../transport/studioTransport';
import type { ParabolaLesson } from '../../hooks/useParabolaLesson';
import type {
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
import { ErrorBoundary } from '../ErrorBoundary';
import TwinSummary from '../pipeline/TwinSummary';
import { ParabolaLessonCard } from './ParabolaLessonCard';

const ApproximatePreview = lazy(() => import('./ApproximatePreview'));
const VisualChecks = lazy(() => import('./VisualChecks'));

const WARM_UP_NOTE = 'The first render warms up ManimCE and can take a minute or two. Later renders are faster.';

export type PreviewPanelProps = {
  previewMode: 'manim' | 'approximate';
  onPreviewModeChange: (mode: 'manim' | 'approximate') => void;
  scene: SceneConfig;
  onSceneQualityChange: (quality: SceneConfig['quality']) => void;
  currentGraph: ProjectGraph;
  timeline: TimelineEvent[];
  nodes: StudioNode[];
  selectedNodeId: string | null;
  currentIdentity: SceneRevisionIdentity;
  transport: StudioTransport;
  playing?: boolean;
  onStageSelect?: (nodeId: string | null) => void;
  onCommitParameters?: (nodeId: string, patch: Record<string, unknown>) => void;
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
  renderUnavailable: string | null;
  renderBlocked: boolean;
  rendererBackend: RenderBackend;
  remoteRenderer: RendererStatus | null;
  busy: BusyAction;
  sceneExport: { label: string; detail: string };
  finalExport: { label: string; detail: string };
  canExportFinal: boolean;
  twinCheck: { identity: SceneRevisionIdentity; report: TwinReport } | null;
  twinChecking: boolean;
  assistantRepairing: boolean;
  activeParabolaLesson: ParabolaLesson | null;
  onPreviewFrame: (time?: number) => void;
  onCheckLayout: () => void;
  onDismissTwinCheck: () => void;
  onCancelRender: () => void;
  onOpenLogs: () => void;
  onFocusIssue: (issue: ValidationIssue) => void;
  onJumpToVisualFinding: (finding: Pick<VisualFinding, 'time' | 'nodeId' | 'message'> & { code: string }) => void;
  canRepairVisualFinding: (finding: VisualFinding) => boolean;
  onRepairVisualFinding: (index: number) => void;
  onRender: () => void;
  onRenderFinal: () => void;
  onOpenRendererSettings: () => void;
};

export function PreviewPanel({
  previewMode,
  onPreviewModeChange,
  scene,
  onSceneQualityChange,
  currentGraph,
  timeline,
  nodes,
  selectedNodeId,
  currentIdentity,
  transport,
  playing = false,
  onStageSelect,
  onCommitParameters,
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
  renderUnavailable,
  renderBlocked,
  rendererBackend,
  remoteRenderer,
  busy,
  sceneExport,
  finalExport,
  canExportFinal,
  twinCheck,
  twinChecking,
  assistantRepairing,
  activeParabolaLesson,
  onPreviewFrame,
  onCheckLayout,
  onDismissTwinCheck,
  onCancelRender,
  onOpenLogs,
  onFocusIssue,
  onJumpToVisualFinding,
  canRepairVisualFinding,
  onRepairVisualFinding,
  onRender,
  onRenderFinal,
  onOpenRendererSettings,
}: PreviewPanelProps) {
  const hasVideo = job?.status === 'succeeded' && Boolean(job.artifactUrl);
  // A still can be inspected when paused, but must never replace a playing MP4 as its clock crosses that time.
  const stillTime = previewFrameMatchesScene && !(hasVideo && playing) ? previewFrame?.time ?? null : null;
  const previewFrameCurrent = usePlayheadAtTime(transport, stillTime);
  const attachVideo = useCallback((video: HTMLVideoElement | null) => {
    previewVideoRef.current = video;
    // React can replay attach → detach → attach for one mounted video in development. Apply only
    // the final ref in this commit, so a throwaway detach cannot cancel the live-to-media play intent.
    queueMicrotask(() => {
      if (previewVideoRef.current === video) transport.attachMedia(video);
    });
  }, [previewVideoRef, transport]);
  const nodeNames = useMemo(() => new Map(nodes.map((node) => [node.id, node.data.name])), [nodes]);
  const previewFrameNote = !manimWarm
    ? WARM_UP_NOTE
    : (previewFrameElapsed ?? 0) >= 20
      ? 'Still rendering. Longer scenes take more time.'
      : null;

  return (
    <section className={`preview-panel panel ${activeParabolaLesson ? 'with-lesson' : ''}`}>
      <div className="panel-heading compact-heading">
        <div>
          <span className="eyebrow">OUTPUT</span>
          <h2>Scene preview</h2>
        </div>
        <span className="preview-quality">
          <span className="live-dot" />
          {previewMode === 'approximate' ? 'Approximate' : scene.quality === 'preview' ? '480p preview' : '1080p export'}
        </span>
      </div>

      <ErrorBoundary inline fallbackTitle="Preview error">
        <div className={`preview-stage ${previewFrameCurrent || job?.status === 'succeeded' ? 'has-video' : ''}`}>
          {previewMode === 'approximate' ? (
            <Suspense fallback={<div className="preview-empty" role="status">Loading approximate preview…</div>}>
              <ApproximatePreview
                graph={currentGraph}
                timeline={timeline}
                scene={scene}
                transport={transport}
                duration={transport.getSnapshot().duration}
                revision={currentIdentity.revision}
                selectedNodeId={selectedNodeId}
                nodes={nodes}
                nodeNames={nodeNames}
                playing={playing}
                onSelect={(nodeId) => onFocusIssue({ code: 'preview.framing', message: '', nodeId })}
                onStageSelect={onStageSelect}
                onCommitParameters={onCommitParameters}
              />
            </Suspense>
          ) : previewFrameCurrent && previewFrameUrl ? (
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
              src={job.artifactUrl}
              onLoadedMetadata={(event) => {
                event.currentTarget.currentTime = Math.min(transport.getTime(), event.currentTarget.duration);
              }}
            >
              {job.subtitlesUrl && (
                <track kind="subtitles" src={job.subtitlesUrl} srcLang="en" label="Captions" default />
              )}
            </video>
          ) : (
            <div className="preview-empty">
              <div className="preview-graphic">
                <div className="orbit orbit-a" />
                <div className="orbit orbit-b" />
                <div className="preview-circle" />
                <span className="preview-cross">+</span>
              </div>
              {!renderActive && (
                <>
                  <strong>{job ? renderStageLabel(job) : 'Your scene, in motion'}</strong>
                  <span>{job?.message ?? 'Compile or render to see the real ManimCE output.'}</span>
                </>
              )}
              {job?.status === 'failed' && (
                <button className="button button-quiet compact" onClick={onOpenLogs}>View render logs</button>
              )}
            </div>
          )}
        </div>
      </ErrorBoundary>

      {job && renderActive && (
        <div className="preview-progress" role="status" aria-label="Render progress">
          <LoaderCircle size={13} className="spin" aria-hidden="true" />
          <span>{renderStageLabel(job)}{jobExport ? ` · ${jobExport.label}` : ''}</span>
          {renderElapsed != null && <span className="progress-elapsed" role="timer">{formatElapsed(renderElapsed)}</span>}
          {job.status === 'queued' && job.message && <small>{job.message}</small>}
          {(job.attempt ?? 0) > 1 && <small>Attempt {job.attempt}</small>}
          {!manimWarm && <small className="progress-note">{WARM_UP_NOTE}</small>}
        </div>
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
          {previewMode === 'approximate'
            ? 'Approximate'
            : `ManimCE · ${rendererBackend === 'opengl' ? 'OpenGL GPU' : 'Cairo'}${remoteRenderer ? ' · Remote' : ''}`}
          {previewMode === 'manim' && previewFrameCurrent && previewFrame
            ? ` · ${previewFrame.time.toFixed(2)}s · ${(previewFrame.durationMs / 1000).toFixed(2)}s`
            : ''}
        </button>

        <div>
          <button
            className="text-button"
            onClick={() => onPreviewFrame()}
            disabled={previewFrameLoading || renderUnavailable !== null}
            title={renderUnavailable ?? 'Render a ManimCE still frame at the playhead'}
          >
            {previewFrameLoading ? <LoaderCircle size={13} className="spin" /> : <Gauge size={13} />}
            {previewFrameLoading ? 'Rendering frame' : 'Preview frame'}
          </button>

          <button
            className="text-button"
            onClick={onCheckLayout}
            disabled={twinChecking}
            title="Simulate the scene without Manim and check framing, overlaps and empty frames"
          >
            {twinChecking ? <LoaderCircle size={13} className="spin" /> : <Shapes size={13} />}
            {twinChecking ? 'Checking' : 'Check layout'}
          </button>

          {job && renderStale && <span className="stale-output-label">STALE OUTPUT</span>}

          {job?.status === 'succeeded' && job.hasAudio && (
            <span className="audio-muxed-badge" title="AAC audio track muxed into this MP4">
              <Volume2 size={11} /> Audio muxed
            </span>
          )}

          {job?.status === 'succeeded' && job.artifactUrl && (
            <a className="text-button" href={job.artifactUrl} download={`manim-studio-${job.id}.mp4`}>
              <ArrowDownToLine size={13} /> Download MP4{jobExport ? ` · ${jobExport.label}` : ''}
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

          <select
            aria-label="Render quality"
            value={scene.quality}
            onChange={(event) => onSceneQualityChange(event.target.value as SceneConfig['quality'])}
          >
            <option value="preview">Preview · 480p</option>
            <option value="production">Production · 1080p</option>
          </select>

          {renderActive && (
            <button className="text-button danger-text" onClick={onCancelRender}>Cancel</button>
          )}
        </div>

        {previewFrameError && <span className="preview-frame-error" role="alert">{previewFrameError}</span>}
      </div>

      {twinCheck && sameSceneRevision(twinCheck.identity, currentIdentity) && (
        <TwinSummary
          report={twinCheck.report}
          onDismiss={onDismissTwinCheck}
          onFocusNode={(nodeId, text) => onFocusIssue({ code: 'twin.focus', message: text, nodeId })}
        />
      )}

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
          job={job}
          jobQuality={jobQuality}
          jobExport={jobExport}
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
