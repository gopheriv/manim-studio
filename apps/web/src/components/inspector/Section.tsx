import type { ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';

export function Section({ title, open, onFlip, children }: { title: string; open: boolean; /** Without it the section is always open. */ onFlip?: () => void; children: ReactNode }) {
  return (
    <section className={`sec${open ? '' : ' shut'}`} aria-label={title}>
      <h4>{onFlip ? <button type="button" className="sec-head" aria-expanded={open} onClick={onFlip}><span className="turn"><ChevronRight size={14} aria-hidden="true" /></span>{title}</button> : <span className="sec-head fixed">{title}</span>}</h4>
      {open && children}
    </section>
  );
}
