/** "What to add?": one search over everything that a Flow can hold, opened by a + at the place that the new box goes to. */
import React from 'react';
import { createPortal } from 'react-dom';
import { found, type Addable } from '../logic/adding';
import type { SolveChoice } from '../logic/types';

const WIDTH = 380;
const MARGIN = 8;
/** With less room than this below the + the list opens upwards, where there is more. */
const ROOM = 320;

export function AddPanel({ anchor, all, solveChoices, solves, onSolves, onChoose, onClose }: {
  /** The + that was pressed. */
  anchor: HTMLElement;
  all: Addable[];
  solveChoices: SolveChoice[];
  solves: string;
  onSolves: (id: string) => void;
  onChoose: (chosen: Addable) => void;
  onClose: () => void;
}) {
  const [typed, setTyped] = React.useState('');
  const [at, setAt] = React.useState(0);
  const panel = React.useRef<HTMLDivElement>(null);
  const field = React.useRef<HTMLInputElement>(null);
  const id = React.useId();
  const shown = React.useMemo(() => found(all, typed), [all, typed]);
  const [place] = React.useState<React.CSSProperties>(() => {
    const r = anchor.getBoundingClientRect();
    const below = window.innerHeight - r.bottom - 2 * MARGIN;
    const above = r.top - 2 * MARGIN;
    const width = Math.min(WIDTH, window.innerWidth - 2 * MARGIN);
    const left = Math.max(MARGIN, Math.min(r.left, window.innerWidth - width - MARGIN));
    return below < ROOM && above > below ? { left, width, bottom: window.innerHeight - r.top + 4, maxHeight: above } : { left, width, top: r.bottom + 4, maxHeight: below };
  });

  const close = React.useRef(onClose);
  close.current = onClose;
  React.useEffect(() => {
    field.current?.focus({ preventScroll: true });
    const outside = (e: Event) => { if (!panel.current?.contains(e.target as Node)) close.current(); };
    const away = () => close.current();
    document.addEventListener('pointerdown', outside);
    document.addEventListener('scroll', outside, true); // the + has moved away from under it
    window.addEventListener('resize', away);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('scroll', outside, true);
      window.removeEventListener('resize', away);
    };
  }, []);

  const go = (to: number) => {
    if (shown.length === 0) return;
    const next = (to + shown.length) % shown.length;
    setAt(next);
    panel.current?.querySelector(`[data-add-option="${next}"]`)?.scrollIntoView?.({ block: 'nearest' });
  };
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onClose(); anchor.focus(); }
  };
  const onFieldKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); go(at + 1); }
    if (e.key === 'ArrowUp') { e.preventDefault(); go(at - 1); }
    if (e.key === 'Enter' && shown[at]) { e.preventDefault(); onChoose(shown[at]); }
  };

  return createPortal(
    <div ref={panel} className="flow-add" role="dialog" aria-label="What to add?" style={place} onKeyDown={onKeyDown}>
      <input
        ref={field} type="text" className="flow-input" role="combobox" aria-label="What to add?" placeholder="What to add?" autoComplete="off"
        aria-expanded aria-controls={`${id}-list`} aria-autocomplete="list" aria-activedescendant={shown[at] ? `${id}-${at}` : undefined}
        value={typed} onChange={(e) => { setTyped(e.target.value); setAt(0); }} onKeyDown={onFieldKey}
      />
      <div id={`${id}-list`} className="flow-add-list" role="listbox" aria-label="What can be added">
        {shown.map((a, i) => (
          <React.Fragment key={a.key}>
            {a.place !== shown[i - 1]?.place && <div className="flow-add-place" role="presentation">{a.place}</div>}
            <div
              id={`${id}-${i}`} role="option" aria-selected={i === at} data-add-option={i} data-flow-add-item={a.key} className={`flow-add-item${i === at ? ' is-active' : ''}`}
              onMouseMove={() => { if (i !== at) setAt(i); }} onClick={() => onChoose(a)}
            >
              <span>{a.label}</span>
              {a.experimental && <span className="experimental-badge">Experimental</span>}
              {a.hint && <span className="sg-setting-hint">{a.hint}</span>}
            </div>
          </React.Fragment>
        ))}
        {shown.length === 0 && <p className="sg-setting-hint">Nothing has all of these words.</p>}
      </div>
      {all.some((a) => a.added.what === 'module') && (
        <label className="flow-add-solves">
          <span className="sg-setting-hint">A new solve box below a function solves</span>
          <select className="flow-input" aria-label="What the solve box below a new module solves" value={solves} onChange={(e) => onSolves(e.target.value)}>
            <option value="">what its pages solve, else the grid</option>
            {solveChoices.map((c) => <option key={c.id} value={c.id} title={c.hint}>{c.label}</option>)}
          </select>
        </label>
      )}
    </div>,
    document.body,
  );
}
