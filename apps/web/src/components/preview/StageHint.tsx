import type { SceneStart } from '../../sceneHealth';

/** Why the stage is still empty, and the one step that changes it. Gone as soon as something is on the timeline. */
export function StageHint({ start, onAddBlock, onStep }: { start: SceneStart; onAddBlock: () => void; onStep: (start: SceneStart) => void }) {
  return (
    <section className="lesson-card" aria-label="Next step">
      <div className="lesson-eyebrow">Next step</div>
      <strong>{start.title}</strong>
      <p>{start.text}</p>
      <button type="button" className="button button-outline compact" onClick={() => start.fix ? onStep(start) : onAddBlock()}>{start.label}</button>
    </section>
  );
}
