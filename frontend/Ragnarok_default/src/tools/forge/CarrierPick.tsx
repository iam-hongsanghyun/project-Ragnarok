/** The carriers a Forge tool works on: the user's pick, or the suggestion from the names while nothing is picked. */
import React, { useEffect, useRef, useState } from 'react';

/**
 * Searchable multi-select for a (potentially large) list of string options —
 * e.g. picking which carriers are solar vs wind without one row per carrier.
 * Trigger shows a summary; the panel has a search box + checkboxes and closes
 * on outside click or Escape.
 */
function SearchableMultiSelect({
  options, selected, onChange, placeholder = 'None selected',
}: {
  options: string[];
  selected: string[];
  onChange: (v: string[]) => void;
  placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const rootRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => { if (!rootRef.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => { document.removeEventListener('mousedown', onDoc); document.removeEventListener('keydown', onKey); };
  }, [open]);
  const selectedSet = new Set(selected);
  const shown = query.trim()
    ? options.filter((o) => o.toLowerCase().includes(query.trim().toLowerCase()))
    : options;
  const summary = selected.length === 0
    ? placeholder
    : selected.length <= 3 ? selected.join(', ') : `${selected.length} selected`;
  const toggle = (o: string) =>
    onChange(selectedSet.has(o) ? selected.filter((x) => x !== o) : [...selected, o]);
  return (
    <div ref={rootRef} className="ss-wrap forge-msel">
      <button type="button" className="ss-input forge-msel__trigger" onClick={() => setOpen((s) => !s)} aria-expanded={open}>
        {summary}
      </button>
      {open && (
        <div className="ss-menu forge-msel__panel">
          <input
            className="forge-msel__search"
            placeholder="Search…"
            value={query}
            autoFocus
            onChange={(e) => setQuery(e.target.value)}
          />
          <div className="forge-msel__head">
            <button type="button" className="data-import-multiselect__head-btn" onClick={() => onChange(Array.from(new Set([...selected, ...shown])))}>Select shown</button>
            <button type="button" className="data-import-multiselect__head-btn" onClick={() => onChange(selected.filter((s) => !shown.includes(s)))}>Clear shown</button>
          </div>
          <ul className="forge-msel__list" role="listbox" aria-multiselectable="true">
            {shown.length === 0 && <li className="forge-msel__empty">No matches</li>}
            {shown.map((o) => (
              <li key={o} className="ss-option forge-msel__option">
                <label>
                  <input type="checkbox" checked={selectedSet.has(o)} onChange={() => toggle(o)} />
                  <span>{o}</span>
                </label>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** `null` = nothing picked yet; an empty list is a pick too (none of them). */
export type CarrierPick = string[] | null;

/** What the tool works on, and what the screen shows. */
export const carriersInUse = (pick: CarrierPick, suggested: string[]): string[] => pick ?? suggested;

export function CarrierPickField({ pick, suggested, options, onPick, placeholder }: {
  pick: CarrierPick;
  /** The carriers whose names look right. */
  suggested: string[];
  options: string[];
  onPick: (pick: CarrierPick) => void;
  placeholder: string;
}) {
  const differs = pick !== null && [...pick].sort().join('|') !== [...suggested].sort().join('|');
  return (
    <div>
      <SearchableMultiSelect options={options} selected={carriersInUse(pick, suggested)} onChange={onPick} placeholder={placeholder} />
      {pick === null && suggested.length > 0 && (
        <p className="sg-setting-hint">Suggested from the names. Change the list to pick your own; your pick is kept with the project.</p>
      )}
      {differs && (
        <p className="sg-setting-hint">
          Your pick. The names suggest: {suggested.join(', ') || 'none'}.{' '}
          <button type="button" className="tb-btn tb-btn--muted" onClick={() => onPick(null)}>Use the suggestion</button>
        </p>
      )}
    </div>
  );
}
