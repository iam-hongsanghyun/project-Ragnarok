/** Input fields of the Chain tab. */
import React from 'react';
import type { ChainSetting, SettingValue } from 'market/structure/stages/chain/api';

/** Why `text` is not a valid value of `s`, or null. */
export function settingProblem(s: Pick<ChainSetting, 'min' | 'below' | 'whole'>, text: string): string | null {
  const n = Number(text);
  if (!text.trim() || !Number.isFinite(n)) return 'Enter a number.';
  if (s.whole && !Number.isInteger(n)) return 'Enter a whole number.';
  if (s.min !== null && n < s.min) return `Must be at least ${s.min}.`;
  if (s.below !== null && n >= s.below) return `Must be below ${s.below}.`;
  return null;
}

/** Any text; cleared = back to the starting value. */
export function TextField({ label, value, placeholder, onCommit }: {
  label: string;
  value: SettingValue | null;
  placeholder?: string;
  onCommit: (value: string | null) => void;
}) {
  const shown = value === null ? '' : String(value);
  const [text, setText] = React.useState(shown);
  React.useEffect(() => setText(shown), [shown]);
  const commit = () => { if (text.trim() !== shown) onCommit(text.trim() || null); };
  return (
    <input type="text" aria-label={label} value={text} placeholder={placeholder} onChange={(e) => setText(e.target.value)} onBlur={commit}
      onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setText(shown); }} />
  );
}

export function NumberField({ label, value, bounds, placeholder, onCommit }: {
  label: string;
  value: SettingValue | null;
  bounds: Pick<ChainSetting, 'min' | 'below' | 'whole'>;
  placeholder?: string;
  /** null = cleared (only when there is a placeholder to fall back to). */
  onCommit: (value: number | null) => void;
}) {
  const shown = value === null ? '' : String(value);
  const [text, setText] = React.useState(shown);
  React.useEffect(() => setText(shown), [shown]);
  const cleared = !text.trim() && placeholder !== undefined;
  const problem = cleared ? null : settingProblem(bounds, text);
  const commit = () => {
    if (text === shown) return;
    if (problem) setText(shown);
    else onCommit(cleared ? null : Number(text));
  };
  return (
    <span className="chain-number">
      <input type="text" inputMode="decimal" aria-label={label} aria-invalid={!!problem} value={text} placeholder={placeholder}
        onChange={(e) => setText(e.target.value)} onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Enter') commit(); if (e.key === 'Escape') setText(shown); }} />
      {problem && text !== shown && <span className="chain-problem">{problem}</span>}
    </span>
  );
}
