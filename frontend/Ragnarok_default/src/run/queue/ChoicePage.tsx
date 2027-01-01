/** First page of the run box: what the run solves. Exactly one; its conditions are on the second page. */
import React from 'react';
import { ChoiceRow } from './ChoiceRow';
import { hasOwnSettings } from 'app/run_settings/logic/runChoice';
import type { RunBox } from './useRunBox';

export function ChoicePage({ box, onOpenItem }: { box: RunBox; onOpenItem: (item: string) => void }) {
  const { list, solve, chooseWhat, row, pending } = box;
  if (!list) return <p className="run-config-hint" role="status">{box.error ?? 'Reading what this project can solve...'}</p>;
  const general = list.several.length > 0 && !solve ? list.reasons : hasOwnSettings(row) ? [] : list.problems;
  return (
    <div className="run-choices" aria-busy={pending}>
      {box.error && <p className="run-choice-problem" role="alert">{box.error}</p>}
      {!pending && general.map((reason) => <p key={reason} className="run-choice-problem" role="alert">{reason}</p>)}
      <fieldset className="run-choice-group" data-tour="run-choice-what">
        <legend className="validation-section-title">What to solve: one</legend>
        {list.what.map((r) => (
          <ChoiceRow key={r.id} row={r} chosen={solve === r.id} single busy={pending} onPress={() => chooseWhat(r.id)} onOpenItem={onOpenItem} />
        ))}
      </fieldset>
    </div>
  );
}
