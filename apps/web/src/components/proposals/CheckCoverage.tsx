import { timesText, type CheckCoverage as Coverage } from '../../checkCoverage';

const NAMED = 4;

/** Which moments were looked at and which objects were not, beside the findings they limit. */
export function CheckCoverage({ coverage: { times, unknown, objects }, nameOf }: { coverage: Coverage; nameOf: (nodeId: string) => string }) {
  if (!times.length && !unknown.length) return null;
  const names = unknown.slice(0, NAMED).map(nameOf).join(', ');
  return (
    <ul className="dim" aria-label="What was checked">
      {times.length > 0 && <li>{times.length === 1 ? '1 frame' : `${times.length} frames`} checked, at {timesText(times)}.</li>}
      {unknown.length > 0 && <li>Size and position unknown for {unknown.length} of {objects} objects: {names}{unknown.length > NAMED ? ` and ${unknown.length - NAMED} more` : ''}. Look at them in the video.</li>}
    </ul>
  );
}
