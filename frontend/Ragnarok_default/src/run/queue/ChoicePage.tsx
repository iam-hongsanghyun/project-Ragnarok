/**
 * First page of the run box: what the run solves, how, and what is added. Each row is chosen, possible, or grey with the reason the run
 * itself would give and the way to the page where it is put right.
 */
import React from 'react';
import type { RunChoiceRow } from './logic/runChoice';
import type { RunBox } from './useRunBox';

function Row({ row, chosen, single, busy, onPress, onOpenItem }: {
  row: RunChoiceRow; chosen: boolean; single: boolean; busy: boolean; onPress: () => void; onOpenItem: (item: string) => void;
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

export function ChoicePage({ box, onOpenItem }: { box: RunBox; onOpenItem: (item: string) => void }) {
  const { list, shown, chooseWhat, toggle, row: picked } = box;
  if (!list || !shown) {
    return <p className="run-config-hint" role="status">{box.error ?? 'Reading what this project can solve...'}</p>;
  }
  const busy = box.pending;
  const several = (rows: RunChoiceRow[]) => rows.map((row) => (
    <Row key={row.id} row={row} chosen={shown.with.includes(row.id)} single={false} busy={busy} onPress={() => toggle(row.id)} onOpenItem={onOpenItem} />
  ));
  // Why the choice cannot run, where no row says it.
  const said = new Set([...list.what.filter((r) => r.id === shown.solve), ...[...list.how, ...list.add].filter((r) => shown.with.includes(r.id))].flatMap((r) => r.reasons));
  const general = list.reasons.filter((reason) => !said.has(reason));
  return (
    <div className="run-choices" aria-busy={busy}>
      {box.error && <p className="run-choice-problem" role="alert">{box.error}</p>}
      {!busy && general.map((reason) => <p key={reason} className="run-choice-problem" role="alert">{reason}</p>)}
      {list.left.length > 0 && (
        <p className="run-config-hint">
          On in the project, but experimental, and experimental functions are off in Settings: {list.left.join(', ')}. This run is without them, and
          starting it switches them off.
        </p>
      )}
      <fieldset className="run-choice-group" data-tour="run-choice-what">
        <legend className="validation-section-title">What to solve</legend>
        {list.what.map((row) => (
          <Row key={row.id} row={row} chosen={shown.solve === row.id} single busy={busy} onPress={() => chooseWhat(row.id)} onOpenItem={onOpenItem} />
        ))}
      </fieldset>
      <fieldset className="run-choice-group">
        <legend className="validation-section-title">How to solve it</legend>
        {several(list.how)}
      </fieldset>
      <fieldset className="run-choice-group">
        <legend className="validation-section-title">What to add</legend>
        {several(list.add)}
      </fieldset>
      {picked?.way !== 'companies' && (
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
      )}
    </div>
  );
}
