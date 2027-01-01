/**
 * A menu that hangs below a button, as an overlay.
 *
 * It is drawn at the end of the page, not inside the bar, so nothing cuts it off and the screen below neither moves
 * nor renders again. Its entries are ordinary buttons with the menu roles. An entry with `entries` unfolds them below
 * itself; one is unfolded at a time.
 */
import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { SWITCHED_OFF } from 'app/project_settings/ExperimentalSwitch';

export interface MenuEntry {
  id: string;
  label: string;
  hint?: string;
  icon?: React.ReactNode;
  badge?: React.ReactNode;
  /** The view that is open now. */
  current?: boolean;
  /** Marked as an unconfirmed experimental function. */
  experimental?: boolean;
  /** Greyed: the switch of the experimental functions is off. It still opens. */
  off?: boolean;
  /** `data-tour` name. */
  tourId?: string;
  /** What the entry unfolds. Without it the entry does `onSelect`. */
  entries?: MenuEntry[];
  onSelect?: () => void;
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
  /** The entry to unfold; when not given, the one that holds the open view. */
  unfolded?: string;
}

const EDGE = 8;

export function PopupMenu({ id, anchor, label, entries, focus, onClose, onStep, held = false, unfolded }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [at, setAt] = useState<{ left: number; top: number; maxHeight: number } | null>(null);
  const uid = useId();
  const [open, setOpen] = useState<string | null>(() => unfolded ?? entries.find((e) => e.entries && e.current)?.id ?? null);
  useEffect(() => { if (unfolded) setOpen(unfolded); }, [unfolded]);
  /** Set when the first entry of the part that unfolds takes the focus. */
  const goInside = useRef(false);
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
  }, [anchor, entries.length, open]);

  const items = () => Array.from(ref.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []);
  const headOf = useCallback((entry: string) => ref.current?.querySelector<HTMLElement>(`[data-unfolds="${entry}"]`) ?? null, []);
  const enter = useCallback((entry: string) => {
    (headOf(entry)?.nextElementSibling?.querySelector<HTMLElement>('[role="menuitem"]'))?.focus();
  }, [headOf]);
  useEffect(() => {
    if (open && goInside.current) enter(open);
    goInside.current = false;
  }, [open, enter]);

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
    const head = all[now]?.dataset.unfolds;
    const inside = all[now]?.closest<HTMLElement>('[data-inside]')?.dataset.inside;
    const go = (index: number) => all[(index + all.length) % all.length]?.focus();
    if (e.key === 'ArrowDown') go(now + 1);
    else if (e.key === 'ArrowUp') go(now < 0 ? all.length - 1 : now - 1);
    else if (e.key === 'Home') go(0);
    else if (e.key === 'End') go(all.length - 1);
    else if (e.key === 'ArrowRight' && head) {
      if (open === head) enter(head);
      else { goInside.current = true; setOpen(head); }
    } else if (e.key === 'ArrowLeft' && inside) { headOf(inside)?.focus(); setOpen(null); }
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

  const button = (entry: MenuEntry, inside = '') => {
    const name = `${uid}-${inside}-${entry.id}`;
    const isOpen = open === entry.id;
    return (
      <button
        key={entry.id}
        type="button"
        role="menuitem"
        tabIndex={-1}
        className={`popup-menu-item${entry.current && !(entry.entries && isOpen) ? ' is-current' : ''}${entry.experimental ? ' is-experimental' : ''}${entry.off ? ' is-off' : ''}`}
        title={entry.off ? SWITCHED_OFF : undefined}
        data-tour={entry.tourId}
        data-experimental={entry.experimental ? 'true' : undefined}
        data-unfolds={entry.entries ? entry.id : undefined}
        aria-expanded={entry.entries ? isOpen : undefined}
        aria-labelledby={`${name}-name`}
        aria-describedby={entry.hint ? `${name}-hint` : undefined}
        aria-current={entry.current ? (entry.entries ? 'true' : 'page') : undefined}
        onClick={() => {
          if (entry.entries) setOpen(isOpen ? null : entry.id);
          else { closeRef.current(true); entry.onSelect?.(); }
        }}
      >
        {entry.icon && <span className="popup-menu-icon">{entry.icon}</span>}
        <span className="popup-menu-text">
          <span className="popup-menu-name" id={`${name}-name`}>
            {entry.label}
            {entry.experimental && <span className="experimental-badge">Experimental</span>}
            {entry.badge}
          </span>
          {entry.hint && !(entry.entries && isOpen) && <span className="popup-menu-hint" id={`${name}-hint`}>{entry.hint}</span>}
        </span>
        {entry.entries && <span className="popup-menu-caret" aria-hidden="true" />}
      </button>
    );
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
      {entries.map((entry) => (entry.entries ? (
        <React.Fragment key={entry.id}>
          {button(entry)}
          {open === entry.id && (
            <div role="group" aria-label={entry.label} className="popup-menu-inside" data-inside={entry.id}>
              {entry.entries.map((e) => button(e, entry.id))}
            </div>
          )}
        </React.Fragment>
      ) : button(entry)))}
    </div>,
    document.body,
  );
}
