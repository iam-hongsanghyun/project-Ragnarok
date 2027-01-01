/** One cell of a rule's row: what is typed is written when the field is left or Enter is pressed, so one change is one step of undo. */
import React from 'react';

interface CellProps {
  label: string;
  value: string;
  onCommit: (typed: string) => void;
  /** Why what is typed cannot be written; `null`: it can. */
  check?: (typed: string) => string | null;
  type?: 'text' | 'date';
  placeholder?: string;
  options?: readonly string[];
  className?: string;
  disabled?: boolean;
}

export function Cell({ label, value, onCommit, check, type = 'text', placeholder, options, className, disabled }: CellProps) {
  const [draft, setDraft] = React.useState(value);
  const [wrong, setWrong] = React.useState<string | null>(null);
  const id = React.useId();
  React.useEffect(() => { setDraft(value); setWrong(null); }, [value]);
  const commit = () => {
    const typed = draft.trim();
    if (typed === value) { setDraft(value); setWrong(null); return; }
    const why = check?.(typed) ?? null;
    setWrong(why);
    if (why) return;
    onCommit(typed);
    // A field that adds a row stays blank; one that shows a cell gets the new value from the sheet.
    setDraft(value);
  };
  return (
    <span className="msim-cell">
      <input
        aria-label={label} type={type} className={className} value={draft} placeholder={placeholder} disabled={disabled} list={options?.length ? id : undefined}
        aria-invalid={wrong ? true : undefined}
        onChange={(e) => setDraft(e.target.value)} onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') { setDraft(value); setWrong(null); } }}
      />
      {options && options.length > 0 && <datalist id={id}>{options.map((o) => <option key={o} value={o} />)}</datalist>}
      {wrong && <span className="msim-wrong" role="alert">{wrong}</span>}
    </span>
  );
}

/** What is typed must be a number, or blank where `blank` says a cell may be cleared. */
export const isNumber = (blank = false) => (typed: string) =>
  ((blank && typed === '') || (typed !== '' && Number.isFinite(Number(typed))) ? null : typed === '' ? 'State a number, or remove the row' : `${typed} is not a number`);
