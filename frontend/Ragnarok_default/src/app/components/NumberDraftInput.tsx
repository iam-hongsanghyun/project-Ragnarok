import React, { useEffect, useState } from 'react';

/** Shown = stored x scale, without the last floating-point digits (0.07 x 100 = 7, not 7.000000000000001). */
function shownText(stored: number | null | undefined, scale: number): string {
  return stored === null || stored === undefined || Number.isNaN(stored) ? '' : String(Number((stored * scale).toPrecision(12)));
}

/**
 * Number field that keeps what the user types and knows "empty".
 *
 * - An emptied field commits `null` ("not set"), never 0, and stays empty. `whenEmpty` is the default that then applies; it is
 *   shown as the greyed placeholder.
 * - Every number is committed while it is typed. One outside [min, max] is moved to the limit, and the field says so.
 * - Text that is not a number changes nothing: the stored value stays, and the field says so.
 * - A change of `value` from outside updates the field only while it is not being edited.
 *
 * `scale`: the field shows the stored number times this (100 for a share shown in %). `min`, `max` and `step` are in shown units.
 * All other input props pass through.
 */
export function NumberDraftInput({
  value,
  onCommit,
  min,
  max,
  scale = 1,
  integer = false,
  whenEmpty,
  ...rest
}: {
  value: number | null | undefined;
  /** `null` = the field was emptied. */
  onCommit: (v: number | null) => void;
  min?: number;
  max?: number;
  scale?: number;
  /** Whole numbers only: a fraction is cut off. */
  integer?: boolean;
  /** The stored value that applies while the field is empty. */
  whenEmpty?: number | null;
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'min' | 'max'>) {
  const [draft, setDraft] = useState<string>(shownText(value, scale));
  const [focused, setFocused] = useState(false);
  const [note, setNote] = useState('');

  useEffect(() => {
    if (!focused) setDraft(shownText(value, scale));
  }, [value, scale, focused]);

  const allowed = (typed: number): number => {
    let out = integer ? Math.trunc(typed) : typed;
    if (min !== undefined) out = Math.max(min, out);
    if (max !== undefined) out = Math.min(max, out);
    return out;
  };

  return (
    <>
      <input
        type="number"
        placeholder={shownText(whenEmpty, scale) || undefined}
        {...rest}
        min={min}
        max={max}
        value={draft}
        onFocus={(e) => {
          setFocused(true);
          rest.onFocus?.(e);
        }}
        onChange={(e) => {
          const raw = e.target.value;
          setDraft(raw);
          // The browser gives '' for text that is not a number, and says so in `badInput`.
          if (e.target.validity?.badInput) return;
          setNote('');
          if (raw.trim() === '') { onCommit(null); return; }
          const typed = Number(raw);
          if (Number.isFinite(typed)) onCommit(scale === 1 ? allowed(typed) : Number((allowed(typed) / scale).toPrecision(12)));
        }}
        onBlur={(e) => {
          setFocused(false);
          const raw = e.target.value.trim();
          if (e.target.validity?.badInput || (raw !== '' && !Number.isFinite(Number(raw)))) {
            const kept = shownText(value, scale);
            setNote(kept === '' ? 'Not a number, so the field stays empty.' : `Not a number, so ${kept} is kept.`);
            // The text the browser rejects is not in the draft, so the field itself has to be put back.
            e.target.value = '';
            setDraft(kept);
          } else if (raw !== '' && allowed(Number(raw)) !== Number(raw)) {
            const used = allowed(Number(raw));
            setNote(`${raw} became ${used}: ${integer && used === Math.trunc(Number(raw)) ? 'whole numbers only' : used === min ? 'the least allowed' : 'the most allowed'}.`);
          }
          rest.onBlur?.(e);
        }}
      />
      {note && <span role="alert" className="sg-number-note">{note}</span>}
    </>
  );
}
