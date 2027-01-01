import React from 'react';
import { InfoPopup } from 'app/components/InfoPopup';
import type { Formula, FormulaRegistry } from './formulas';

const words = (name: string) => { const t = name.replace(/_/g, ' '); return t[0].toUpperCase() + t.slice(1); };

/** What a formula is, in one line, and what each source says about it. */
export function About({ ids, formulas, registry }: { ids: string[]; formulas: Formula[]; registry: FormulaRegistry | null }) {
  return (
    <>
      {registry && formulas.filter((f) => ids.includes(f.id)).map((f) => (
        <InfoPopup key={f.id} title={f.name}>
          <strong>{f.name}</strong>
          <code>{f.formula}</code>
          <span>{words(f.kind)}: {registry.kinds[f.kind]}.</span>
          <span>{f.says}</span>
          {f.references.map((r) => (
            <span key={r.url + r.supports}>
              {r.authors}{r.year ? ` (${r.year})` : ''}. <a href={r.url} target="_blank" rel="noreferrer">{r.title}</a>. {r.in}. {r.supports} [{r.seen}: {registry.seen[r.seen]}]
            </span>
          ))}
          {f.no_reference && <span>No reference found. {f.no_reference}</span>}
        </InfoPopup>
      ))}
    </>
  );
}
