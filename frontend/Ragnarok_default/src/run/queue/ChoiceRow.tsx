/** One row of the run box: chosen, possible, or grey with the reason the run itself would give and the way to the page where it is put right. */
import React from 'react';
import type { RunChoiceRow } from 'app/run_settings/logic/runChoice';

export function ChoiceRow({ row, chosen, single, busy, onPress, onOpenItem }: {
  row: RunChoiceRow; chosen: boolean;
  /** One of a list of which exactly one is chosen. */
  single: boolean;
  busy: boolean; onPress: () => void; onOpenItem: (item: string) => void;
}) {
  const state = chosen ? 'chosen' : row.available ? 'possible' : 'off';
  return (
    <div className={`run-choice run-choice--${state}${chosen && !row.available ? ' is-refused' : ''}`} data-run-choice={row.id} data-state={state}>
      <label className="run-choice-main">
        <input
          type={single ? 'radio' : 'checkbox'}
          name={single ? 'run-choice-what' : undefined}
          checked={chosen}
          // What is chosen can always be taken back.
          disabled={!row.available && !chosen}
          aria-describedby={row.reasons.length ? `run-choice-${row.id}` : undefined}
          onChange={onPress}
        />
        <span>
          <span className="run-choice-label">{row.label}</span>{' '}
          <span className="run-choice-hint">{row.hint}</span>
        </span>
      </label>
      {row.reasons.length > 0 && !busy && (
        <div className="run-choice-why" id={`run-choice-${row.id}`}>
          {row.reasons.map((reason) => <p key={reason}>{reason}</p>)}
          <button type="button" className="link-button" onClick={() => onOpenItem(row.item)}>Open {row.place}</button>
        </div>
      )}
      {chosen && row.notes.map((note) => <p key={note} className="run-choice-note">{note}</p>)}
    </div>
  );
}
