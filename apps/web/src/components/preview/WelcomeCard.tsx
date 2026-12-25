import { X } from 'lucide-react';

/** The first thing a new user reads: what is on the stage, and where to start. */
export function WelcomeCard({ opening, onStartLesson, onHide }: { opening: boolean; onStartLesson: () => void; onHide: () => void }) {
  return (
    <section className="lesson-card" aria-label="Getting started">
      <div className="lesson-eyebrow">New here?</div>
      <strong>Press Play to watch this scene</strong>
      <p>The first lesson then takes you to a finished video in three steps.</p>
      <div className="lesson-actions">
        <button type="button" className="button button-outline compact" onClick={onStartLesson} disabled={opening}>
          {opening ? 'Opening lesson' : 'Start the first lesson'}
        </button>
        <button type="button" className="icon mini" aria-label="Hide getting started" title="Hide" onClick={onHide}><X size={13} /></button>
      </div>
    </section>
  );
}
