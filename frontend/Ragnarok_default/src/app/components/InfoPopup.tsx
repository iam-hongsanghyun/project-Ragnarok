/**
 * An (i) beside a term. Hover, keyboard focus or a tap opens a small popup right after it, whose links can be reached with the pointer and with Tab.
 * It closes with Escape, when the pointer or the focus leaves both, and with a press elsewhere.
 */
import React from 'react';

const GAP = 6;
const EDGE = 8;
/** Time for the pointer to cross from the (i) to the popup (ms). */
const LEAVE = 200;

export function InfoPopup({ title, children }: { title: string; children: React.ReactNode }) {
  const [open, setOpen] = React.useState(false);
  const around = React.useRef<HTMLSpanElement>(null);
  const mark = React.useRef<HTMLButtonElement>(null);
  const popup = React.useRef<HTMLSpanElement>(null);
  const leaving = React.useRef<number | undefined>(undefined);
  const quiet = React.useRef(false);
  const id = React.useId();

  const show = () => { window.clearTimeout(leaving.current); if (!quiet.current) setOpen(true); };
  const leave = () => {
    window.clearTimeout(leaving.current);
    leaving.current = window.setTimeout(() => { if (!around.current?.contains(document.activeElement)) setOpen(false); }, LEAVE);
  };
  React.useEffect(() => () => window.clearTimeout(leaving.current), []);

  React.useLayoutEffect(() => {
    if (!open) return undefined;
    const place = () => {
      const box = popup.current;
      if (!box || !mark.current) return;
      box.style.left = '0px';
      box.style.top = '0px';
      const zero = box.getBoundingClientRect(); // not at 0,0 where an ancestor is transformed
      const at = mark.current.getBoundingClientRect();
      const below = at.bottom + GAP + zero.height <= window.innerHeight - EDGE || at.top < window.innerHeight - at.bottom;
      const top = below ? Math.min(at.bottom + GAP, window.innerHeight - EDGE - zero.height) : at.top - GAP - zero.height;
      box.style.left = `${Math.max(EDGE, Math.min(at.left, window.innerWidth - EDGE - zero.width)) - zero.left}px`;
      box.style.top = `${Math.max(EDGE, top) - zero.top}px`;
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation(); // only the popup closes, not a window around it
      if (popup.current?.contains(document.activeElement)) {
        quiet.current = true;
        mark.current?.focus();
        quiet.current = false;
      }
      setOpen(false);
    };
    const press = (e: Event) => { if (!around.current?.contains(e.target as Node)) setOpen(false); };
    const scrolled = (e: Event) => { if (!popup.current?.contains(e.target as Node)) place(); };
    place();
    window.addEventListener('keydown', key, true);
    document.addEventListener('pointerdown', press);
    window.addEventListener('scroll', scrolled, true);
    window.addEventListener('resize', place);
    return () => {
      window.removeEventListener('keydown', key, true);
      document.removeEventListener('pointerdown', press);
      window.removeEventListener('scroll', scrolled, true);
      window.removeEventListener('resize', place);
    };
  }, [open]);

  return (
    <span
      ref={around} className="info-popup" onMouseEnter={show} onMouseLeave={leave} onFocus={show}
      onBlur={(e) => { if (!around.current?.contains(e.relatedTarget as Node | null)) setOpen(false); }}
    >
      <button ref={mark} type="button" className="info-popup-mark" aria-label={`About ${title}`} aria-expanded={open} aria-controls={open ? id : undefined} onClick={show}>i</button>
      {open && <span ref={popup} id={id} role="group" aria-label={title} className="info-popup-box">{children}</span>}
    </span>
  );
}
