/** Boxes of the plan. */
import React from 'react';
import type { GridRow } from 'app/types';
import { stringValue } from 'app/utils/helpers';

/** A number that can be blank. */
export function Num({ value, onChange, label, placeholder = '', step = 'any' }: { value: number | null | undefined; onChange: (v: number | null) => void; label: string; placeholder?: string; step?: string }) {
  return (
    <input className="scr-input siting-num" type="number" step={step} aria-label={label} placeholder={placeholder} value={value ?? ''}
      onChange={(e) => onChange(e.target.value === '' || Number.isNaN(Number(e.target.value)) ? null : Number(e.target.value))} />
  );
}

export function Choice<T extends string>({ value, options, onChange, label }: { value: T; options: Array<[T, string]>; onChange: (v: T) => void; label: string }) {
  return (
    <select className="scr-input" aria-label={label} value={value} onChange={(e) => onChange(e.target.value as T)}>
      {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
    </select>
  );
}

export function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="siting-line"><span className="scr-label">{label}</span>{children}</div>;
}

export function Step({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="scr-card"><h3>{title}</h3>{children}</section>;
}

export const valuesOf = (rows: GridRow[], column: string) => Array.from(new Set(rows.map((r) => stringValue(r[column])).filter(Boolean))).sort();
