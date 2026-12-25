import { Blocks, PencilRuler } from 'lucide-react';
import type { Drawer } from '../../hooks/useWorkbench';

export function ActivityRail({ drawer, onChange }: { drawer: Drawer; onChange: (drawer: Drawer) => void }) {
  const button = (id: 'blocks' | 'ask', label: string, icon: React.ReactNode) => (
    <button type="button" className={`rail-btn${drawer === id ? ' on' : ''}`} aria-pressed={drawer === id}
      onClick={() => onChange(drawer === id ? null : id)}>{icon}<span>{label}</span></button>
  );
  return (
    <nav className="rail" aria-label="Side panels">
      {button('blocks', 'Blocks', <Blocks size={18} aria-hidden="true" />)}
      {button('ask', 'Ask', <PencilRuler size={18} aria-hidden="true" />)}
    </nav>
  );
}
