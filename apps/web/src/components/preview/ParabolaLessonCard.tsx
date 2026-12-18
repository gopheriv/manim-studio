import { formatElapsed } from '../../renderStatus';
import type { ParabolaLesson } from '../../hooks/useParabolaLesson';
import type { RenderJob, SceneConfig } from '../../types';

export function ParabolaLessonCard({
  lesson,
  busy,
  renderActive,
  renderBlocked,
  renderUnavailable,
  previewFrameLoading,
  previewFrameElapsed,
  sceneExport,
  finalExport,
  canExportFinal,
  job,
  jobQuality,
  jobExport,
  onSelectShift,
  onPreviewAtFive,
  onRender,
  onRenderFinal,
}: {
  lesson: ParabolaLesson;
  busy: 'save' | 'compile' | 'render' | null;
  renderActive: boolean;
  renderBlocked: boolean;
  renderUnavailable: string | null;
  previewFrameLoading: boolean;
  previewFrameElapsed: number | null;
  sceneExport: { label: string; detail: string };
  finalExport: { label: string; detail: string };
  canExportFinal: boolean;
  job: RenderJob | null;
  jobQuality: SceneConfig['quality'] | undefined;
  jobExport: { label: string; detail: string } | null;
  onSelectShift: () => void;
  onPreviewAtFive: () => void;
  onRender: () => void;
  onRenderFinal: () => void;
}) {
  const stepNumber = lesson.step === 'select-shift' || lesson.step === 'change-shift'
    ? 1
    : lesson.step === 'preview'
      ? 2
      : 3;

  const finalExportButton = (
    <button
      className="button button-outline compact"
      onClick={onRenderFinal}
      disabled={renderBlocked}
      title={renderUnavailable ?? `Export once at ${finalExport.detail}. Render quality stays at ${sceneExport.label} for drafts.`}
    >
      Final MP4 · {finalExport.label}
    </button>
  );

  const lessonExportActions = (
    <div className="lesson-actions">
      <button className="button button-render compact" onClick={onRender} disabled={renderBlocked}>
        {busy === 'render' ? 'Starting render' : `Render MP4 · ${sceneExport.label}`}
      </button>
      {canExportFinal && finalExportButton}
    </div>
  );

  return (
    <section className="lesson-card" aria-label={`Lesson step ${stepNumber} of 3`}>
      <div className="lesson-eyebrow">FIRST LESSON · PARABOLA</div>
      {lesson.step === 'select-shift' && (
        <>
          <strong>1. Change the vertical shift</strong>
          <p>Select the Shift block to edit how far the curve moves up or down.</p>
          <button className="button button-outline compact" onClick={onSelectShift}>Select Shift block</button>
        </>
      )}
      {lesson.step === 'change-shift' && (
        <>
          <strong>1. Change the vertical shift</strong>
          <p>In Properties, change the Shift block’s <code>y</code> value. Positive values move the parabola up.</p>
        </>
      )}
      {lesson.step === 'preview' && (
        <>
          <strong>2. Preview your change</strong>
          <p>Capture a still frame at 5 seconds to see the shifted curve.</p>
          <button className="button button-compile compact" onClick={onPreviewAtFive} disabled={previewFrameLoading}>
            {previewFrameLoading ? `Rendering frame · ${formatElapsed(previewFrameElapsed ?? 0)}` : 'Preview at 5.00s'}
          </button>
        </>
      )}
      {lesson.step === 'export' && (
        <>
          <strong>3. Export an MP4</strong>
          <p>Render the edited scene, then download the verified MP4 from the preview panel.</p>
          <p>
            {canExportFinal
              ? `Draft ${sceneExport.label} (${sceneExport.detail}) is quick to check. Final ${finalExport.label} (${finalExport.detail}) takes longer.`
              : `Exports at ${sceneExport.label} (${sceneExport.detail}).`}
          </p>
          {lessonExportActions}
        </>
      )}
      {lesson.step === 'complete' && (
        <>
          <strong>MP4 ready</strong>
          <p>
            {renderActive
              ? `Rendering the ${jobExport ? `${jobExport.label} ` : ''}MP4. Progress shows above.`
              : job?.status === 'succeeded'
                ? `Your ${jobExport ? `${jobExport.label} ` : ''}video is ready. Use Download MP4 above to save it.`
                : 'The last render did not finish. Render the MP4 again to download it.'}
          </p>
          {!renderActive && job?.status !== 'succeeded' && lessonExportActions}
          {job?.status === 'succeeded' && jobQuality === 'preview' && canExportFinal && (
            <>
              <p>That is the quick {sceneExport.label} draft. Export the final {finalExport.label} video when you are happy with it.</p>
              {finalExportButton}
            </>
          )}
        </>
      )}
    </section>
  );
}
