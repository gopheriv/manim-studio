import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown } from 'lucide-react';

export type MenuItem =
  | { rule: true }
  | { rule?: undefined; heading: string }
  | { rule?: undefined; heading?: undefined; label: string; keys?: string; run: () => void; disabled?: boolean; checked?: boolean; title?: string; danger?: boolean };
export type Menu = { id: string; label: string; items: MenuItem[] };

function MenuList({ items, label, right, onClose }: { items: MenuItem[]; label: string; right?: boolean; onClose: () => void }) {
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => { list.current?.querySelector<HTMLElement>('button:not(:disabled)')?.focus({ preventScroll: true }); }, []);
  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const rows = Array.from(list.current?.querySelectorAll<HTMLElement>('button:not(:disabled)') ?? []);
    const at = rows.indexOf(document.activeElement as HTMLElement);
    const next = event.key === 'ArrowDown' ? (at + 1) % rows.length
      : event.key === 'ArrowUp' ? (at - 1 + rows.length) % rows.length
        : event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 : null;
    if (next === null) return;
    event.preventDefault();
    event.stopPropagation();
    rows[next]?.focus();
  };
  return (
    <div ref={list} className={`pop${right ? ' right' : ''}`} role="menu" aria-label={label} onKeyDown={onKeyDown}>
      {items.map((item, index) => {
        if (item.rule) return <span className="rule" key={index} role="separator" />;
        if (item.heading !== undefined) return <span className="pop-heading" key={index} role="presentation">{item.heading}</span>;
        return (
          <button key={index} type="button" className={`pop-row${item.danger ? ' danger' : ''}`} disabled={item.disabled} title={item.title}
            role={item.checked === undefined ? 'menuitem' : 'menuitemcheckbox'} aria-checked={item.checked}
            onClick={() => { onClose(); item.run(); }}>
            <span className="tickbox">{item.checked && <Check size={14} aria-hidden="true" />}</span>
            <span className="grow cut">{item.label}</span>
            {item.keys && <span className="keys" aria-hidden="true">{item.keys}</span>}
          </button>
        );
      })}
    </div>
  );
}

/** Closes on Escape and on a press outside, and gives the focus back to the button that opened it. */
function useMenu() {
  const [open, setOpen] = useState<string | null>(null);
  const root = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (!open) return;
    const press = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(null); };
    const key = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      setOpen(null);
      root.current?.querySelector<HTMLElement>(`[data-menu="${open}"]`)?.focus();
    };
    window.addEventListener('pointerdown', press, true);
    window.addEventListener('keydown', key, true);
    return () => {
      window.removeEventListener('pointerdown', press, true);
      window.removeEventListener('keydown', key, true);
    };
  }, [open]);
  return { open, setOpen, root };
}

export function MenuBar({ menus, disabled }: { menus: Menu[]; disabled?: boolean }) {
  const { open, setOpen, root } = useMenu();
  return (
    <nav className="menus" aria-label="Menu" ref={root}>
      {menus.map((menu) => (
        <span className="menu-wrap" key={menu.id}>
          <button type="button" data-menu={menu.id} className={`menu-btn${open === menu.id ? ' on' : ''}`} disabled={disabled}
            aria-haspopup="menu" aria-expanded={open === menu.id}
            onClick={() => setOpen(open === menu.id ? null : menu.id)}
            onPointerEnter={() => { if (open && open !== menu.id) setOpen(menu.id); }}>{menu.label}</button>
          {open === menu.id && <MenuList items={menu.items} label={menu.label} onClose={() => setOpen(null)} />}
        </span>
      ))}
    </nav>
  );
}

export type MenuPoint = { x: number; y: number };

/** A menu at a point of the window: beside a button, or where a block was right-clicked. It stays inside the window. */
export function MenuAt({ at, items, label, onClose }: { at: MenuPoint; items: MenuItem[]; label: string; onClose: () => void }) {
  const root = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState(at);
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; }, [onClose]);
  useLayoutEffect(() => {
    const list = root.current?.firstElementChild?.getBoundingClientRect();
    if (list) setPlace({ x: Math.max(8, Math.min(at.x, window.innerWidth - list.width - 8)), y: Math.max(8, Math.min(at.y, window.innerHeight - list.height - 8)) });
  }, [at.x, at.y]);
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const press = (event: Event) => { if (!root.current?.contains(event.target as Node)) close.current(); };
    const key = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' && event.key !== 'Tab') return;
      event.preventDefault();
      event.stopPropagation();
      close.current();
      before?.focus({ preventScroll: true });
    };
    const leave = () => close.current();
    window.addEventListener('pointerdown', press, true);
    window.addEventListener('wheel', press, true);
    window.addEventListener('keydown', key, true);
    window.addEventListener('resize', leave);
    return () => {
      window.removeEventListener('pointerdown', press, true);
      window.removeEventListener('wheel', press, true);
      window.removeEventListener('keydown', key, true);
      window.removeEventListener('resize', leave);
    };
  }, []);
  return createPortal(<div ref={root} className="menu-at" style={{ left: place.x, top: place.y }}><MenuList items={items} label={label} onClose={onClose} /></div>, document.body);
}

export function PickMenu({ label, children, items, disabled }: { label: string; children: ReactNode; items: MenuItem[]; disabled?: boolean }) {
  const { open, setOpen, root } = useMenu();
  return (
    <span className="menu-wrap" ref={root}>
      <button type="button" data-menu="pick" className="btn pick" aria-label={label} aria-haspopup="menu" aria-expanded={open !== null}
        disabled={disabled} onClick={() => setOpen(open ? null : 'pick')}>
        {children}<ChevronDown size={14} aria-hidden="true" />
      </button>
      {open && <MenuList items={items} label={label} right onClose={() => setOpen(null)} />}
    </span>
  );
}
