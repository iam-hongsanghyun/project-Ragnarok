/**
 * A menu that hangs below a button, as an overlay.
 *
 * It is drawn at the end of the page, not inside the bar, so nothing cuts it off and the screen below neither moves
 * nor renders again. Its entries are ordinary buttons with the menu roles.
 */
import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

export interface MenuEntry {
  id: string;
  label: string;
  hint?: string;
  icon?: React.ReactNode;
  badge?: React.ReactNode;
  /** The view that is open now. */
  current?: boolean;
  /** `data-tour` name. */
  tourId?: string;
  onSelect: () => void;
}

export type InitialFocus = 'first' | 'last' | 'none';

interface Props {
  id: string;
  anchor: HTMLElement;
  label: string;
  entries: MenuEntry[];
  /** Entry to focus on opening: opened by key, the menu takes the focus; by pointer, the button keeps it. */
  focus: InitialFocus;
  onClose: (returnFocus: boolean) => void;
  /** Left / right arrow: to the neighbour in a menu bar. */
  onStep?: (direction: 1 | -1) => void;
  /** Held open for a tour step: a press elsewhere (the step's own buttons) leaves it open. */
  held?: boolean;
}

const EDGE = 8;

export function PopupMenu({ id, anchor, label, entries, focus, onClose, onStep, held = false }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [at, setAt] = useState<{ left: number; top: number; maxHeight: number } | null>(null);
  const uid = useId();
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  // Below the button, moved left as far as needed to stay inside the window.
  useLayoutEffect(() => {
    const place = () => {
      const button = anchor.getBoundingClientRect();
      const width = ref.current?.offsetWidth ?? 0;
      const top = button.bottom + 4;
      setAt({
        left: Math.max(EDGE, Math.min(button.left, window.innerWidth - width - EDGE)),
        top,
        maxHeight: window.innerHeight - top - EDGE,
      });
    };
    place();
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [anchor, entries.length]);

  const items = () => Array.from(ref.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []);

  useEffect(() => {
    if (focus === 'none') return;
    const all = items();
    all[focus === 'first' ? 0 : all.length - 1]?.focus();
  }, [focus, anchor]);

  useEffect(() => {
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!held && !ref.current?.contains(target) && !anchor.contains(target)) closeRef.current(false);
    };
    // Caught before anything else on the page hears it: Escape belongs to the open menu.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      closeRef.current(true);
    };
    // A press inside an embedded frame, or outside the page, never reaches this document.
    const onBlur = () => { if (!held) closeRef.current(false); };
    document.addEventListener('pointerdown', onPointer, true);
    document.addEventListener('keydown', onKey, true);
    window.addEventListener('blur', onBlur);
    return () => {
      document.removeEventListener('pointerdown', onPointer, true);
      document.removeEventListener('keydown', onKey, true);
      window.removeEventListener('blur', onBlur);
    };
  }, [anchor, held]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    const all = items();
    const now = all.indexOf(document.activeElement as HTMLElement);
    const go = (index: number) => all[(index + all.length) % all.length]?.focus();
    if (e.key === 'ArrowDown') go(now + 1);
    else if (e.key === 'ArrowUp') go(now < 0 ? all.length - 1 : now - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(all.length - 1);
    else if (e.key === 'ArrowRight' && onStep) onStep(1);
    else if (e.key === 'ArrowLeft' && onStep) onStep(-1);
    else if (e.key === 'Tab') { closeRef.current(true); return; }
    else if (e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const order = [...all.slice(now + 1), ...all.slice(0, now + 1)];
      order.find((el) => el.textContent?.toLowerCase().startsWith(e.key.toLowerCase()))?.focus();
    } else return;
    e.preventDefault();
    e.stopPropagation();
  };

  return createPortal(
    <div
      ref={ref}
      id={id}
      role="menu"
      aria-label={label}
      className={`popup-menu${held ? ' is-held' : ''}`}
      style={at ?? { left: 0, top: 0, opacity: 0 }}
      onKeyDown={onKeyDown}
    >
      {entries.map((entry, i) => (
        <button
          key={entry.id}
          type="button"
          role="menuitem"
          tabIndex={-1}
          className={`popup-menu-item${entry.current ? ' is-current' : ''}`}
          data-tour={entry.tourId}
          aria-labelledby={`${uid}-${i}-name`}
          aria-describedby={entry.hint ? `${uid}-${i}-hint` : undefined}
          aria-current={entry.current ? 'page' : undefined}
          onClick={() => { closeRef.current(true); entry.onSelect(); }}
        >
          {entry.icon && <span className="popup-menu-icon">{entry.icon}</span>}
          <span className="popup-menu-text">
            <span className="popup-menu-name" id={`${uid}-${i}-name`}>{entry.label}{entry.badge}</span>
            {entry.hint && <span className="popup-menu-hint" id={`${uid}-${i}-hint`}>{entry.hint}</span>}
          </span>
        </button>
      ))}
    </div>,
    document.body,
  );
}
