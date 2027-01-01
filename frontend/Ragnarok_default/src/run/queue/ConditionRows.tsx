/** The conditions of the one solve of the run box: those it takes, and any the project has on that it does not take, to be taken back here. */
import React from 'react';
import { ChoiceRow } from './ChoiceRow';
import type { RunChoiceRow } from 'app/run_settings/logic/runChoice';
import type { RunBox } from './useRunBox';

export function ConditionRows({ box, onOpenItem }: { box: RunBox; onOpenItem: (item: string) => void }) {
  const { list, chosen, toggle, pending } = box;
  if (!list) return null;
  const shown = (rows: RunChoiceRow[]) => rows.filter((r) => r.accepted || chosen.includes(r.id));
  const groups = ([['Way of solving', shown(list.how)], ['Also decided or studied in this solve', shown(list.add)]] as const).filter(([, rows]) => rows.length > 0);
  return (
    <div className="run-choices" aria-busy={pending}>
      {groups.map(([name, rows]) => (
        <fieldset key={name} className="run-choice-group validation-section">
          <legend className="validation-section-title">{name}</legend>
          {rows.map((r) => (
            <ChoiceRow key={r.id} row={r} chosen={chosen.includes(r.id)} single={false} busy={pending} onPress={() => toggle(r.id)} onOpenItem={onOpenItem} />
          ))}
        </fieldset>
      ))}
      <div className="validation-section">
        <p className="validation-section-title">In the run as part of the model</p>
        <ul className="run-choice-model">
          {list.model.map((m) => (
            <li key={m.id}>
              <b>{m.label}</b>: {m.holds || 'none'}{' '}
              <button type="button" className="link-button" title={m.place} onClick={() => onOpenItem(m.item)}>Open</button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
