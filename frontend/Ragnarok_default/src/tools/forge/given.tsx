/** Inputs of a tool that start empty: the user states them, and what is missing is named beside the button. */
import React from 'react';
import { usePersistedState } from 'app/hooks/usePersistedState';

/** A number that is saved in the project and starts empty (`null`), with the props of its field. */
export function useGivenNumber(key: string): [number | null, { value: number | null; onCommit: (value: number | null) => void }] {
  const [value, onCommit] = usePersistedState<number | null>(key, null);
  return [value, { value, onCommit }];
}

/** Exactly `count` numbers separated by commas or spaces; `null` until all of them are there. */
export function numbersOf(text: string, count: number): number[] | null {
  const parts = text.split(/[\s,;]+/).filter(Boolean);
  const values = parts.map(Number);
  return parts.length === count && values.every(Number.isFinite) ? values : null;
}

/** A row of numbers that is saved in the project and starts empty, with the props of `NumberRow`. */
export function useGivenNumbers(key: string, count: number): [number[] | null, { text: string; count: number; onText: (text: string) => void }] {
  const [text, onText] = usePersistedState<string>(key, '');
  return [numbersOf(text, count), { text, count, onText }];
}

export function NumberRow({ label, hint, text, count, onText }: { label: string; hint: string; text: string; count: number; onText: (text: string) => void }) {
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{label}</label>
      <input className="forge-select" type="text" aria-label={label} placeholder={`${count} numbers, separated by commas`} value={text} onChange={(e) => onText(e.target.value)} />
      <p className="sg-setting-hint">{hint}</p>
    </div>
  );
}

/** The labels of the inputs without a value. */
export const missingOf = (inputs: Record<string, unknown>): string[] =>
  Object.entries(inputs).filter(([, value]) => value === null || value === undefined || value === '').map(([label]) => label);

export function Missing({ names }: { names: string[] }) {
  return names.length ? <span className="sg-setting-hint">Not given: {names.join('; ')}.</span> : null;
}
