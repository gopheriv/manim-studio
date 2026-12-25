import {
  AlignCenterHorizontal, AlignCenterVertical, AlignEndHorizontal, AlignEndVertical, AlignHorizontalSpaceAround, AlignStartHorizontal,
  AlignStartVertical, AlignVerticalSpaceAround, type LucideIcon,
} from 'lucide-react';
import type { Arrangement } from '../../stage/arrange';

const ACTIONS: Array<{ how: Arrangement; label: string; icon: LucideIcon }> = [
  { how: 'left', label: 'Align left edges', icon: AlignStartVertical },
  { how: 'center', label: 'Align centers left to right', icon: AlignCenterVertical },
  { how: 'right', label: 'Align right edges', icon: AlignEndVertical },
  { how: 'top', label: 'Align top edges', icon: AlignStartHorizontal },
  { how: 'middle', label: 'Align centers top to bottom', icon: AlignCenterHorizontal },
  { how: 'bottom', label: 'Align bottom edges', icon: AlignEndHorizontal },
  { how: 'distribute-x', label: 'Equal gaps left to right', icon: AlignHorizontalSpaceAround },
  { how: 'distribute-y', label: 'Equal gaps top to bottom', icon: AlignVerticalSpaceAround },
];

/** What can be done with several selected objects, over the stage. */
export function ArrangeToolbar({ count, movable, onArrange }: { count: number; movable: number; onArrange: (how: Arrangement) => void }) {
  return <div className="tag" role="toolbar" aria-label="Selected objects">
    <span className="tag-name">{count} objects</span>
    {ACTIONS.map(({ how, label, icon: Icon }) => {
      const enough = movable >= (how.startsWith('distribute') ? 3 : 2);
      return <button key={how} type="button" className="icon mini" aria-label={label} disabled={!enough}
        title={enough ? label : how.startsWith('distribute') ? `${label} (select three or more)` : 'These blocks get their place from other blocks'}
        onClick={() => onArrange(how)}><Icon size={14} /></button>;
    })}
  </div>;
}
