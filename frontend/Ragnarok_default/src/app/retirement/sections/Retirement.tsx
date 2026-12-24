/** Economic retirement: which existing units may lose capacity that no longer pays the fixed cost of keeping it. */
import React, { useState } from 'react';
import { RetirementConfig, RetirementRule } from 'app/types';
import { defaultRetirementConfig } from 'run/scenarios/logic/scenarios';

export interface RetirementSectionProps {
  retirementConfig: RetirementConfig;
  onRetirementConfigChange: (config: RetirementConfig) => void;
}

const SHEETS: [RetirementRule['component'], string][] = [
  ['generators', 'Generators'], ['storage_units', 'Storage units'], ['links', 'Links'], ['processes', 'Processes'],
];

/** Two or more buttons, one of them on. */
export function Choice<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: [T, string][]; onChange: (value: T) => void }) {
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{label}</label>
      <div className="sg-btn-row">
        {options.map(([key, text]) => (
          <button key={key} className={`tb-btn sg-solver-btn${value === key ? '' : ' tb-btn--muted'}`} aria-pressed={value === key} onClick={() => onChange(key)}>{text}</button>
        ))}
      </div>
    </div>
  );
}

/** Values one per line, so a value may hold a comma. The text is kept as typed. */
function Values({ at, values, onChange }: { at: number; values: string[]; onChange: (values: string[]) => void }) {
  const [text, setText] = useState(values.join('\n'));
  return (
    <textarea className="sg-number-input" style={{ width: '14rem' }} rows={2} aria-label={`Values, rule ${at}`} value={text}
      onChange={(e) => { setText(e.target.value); onChange(e.target.value.split('\n').map((v) => v.trim()).filter(Boolean)); }} />
  );
}

/** The rules that name units by a column of their sheet. `sheets`: those a rule may name. */
export function Rules({ rules, sheets, onChange }: { rules: RetirementRule[]; sheets?: RetirementRule['component'][]; onChange: (rules: RetirementRule[]) => void }) {
  const offered = SHEETS.filter(([key]) => !sheets || sheets.includes(key));
  const change = (i: number, patch: Partial<RetirementRule>) => onChange(rules.map((r, k) => (k === i ? { ...r, ...patch } : r)));
  // The rules have no id. A new count draws them again, so the text of a removed rule does not stay in the next one.
  const drawn = rules.length;
  return (
    <>
      {rules.map((r, i) => (
        <div className="sg-setting-row" key={`${drawn}/${i}`}>
          <select className="sg-number-input" style={{ width: 'auto' }} aria-label={`Sheet, rule ${i + 1}`} value={r.component}
            onChange={(e) => change(i, { component: e.target.value as RetirementRule['component'] })}>
            {offered.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
          </select>
          <input type="text" className="sg-number-input" style={{ width: '8rem' }} aria-label={`Column, rule ${i + 1}`} value={r.column} onChange={(e) => change(i, { column: e.target.value })} />
          <Values at={i + 1} values={r.values} onChange={(values) => change(i, { values })} />
          <button className="tb-btn tb-btn--muted" aria-label={`Remove rule ${i + 1}`} onClick={() => onChange(rules.filter((_, k) => k !== i))}>Remove</button>
        </div>
      ))}
      <button className="tb-btn" onClick={() => onChange([...rules, { component: offered[0][0], column: 'carrier', values: [] }])}>Add rule</button>
    </>
  );
}

export function RetirementSection({ retirementConfig, onRetirementConfigChange }: RetirementSectionProps) {
  const cfg = { ...defaultRetirementConfig(), ...retirementConfig };
  const set = (patch: Partial<RetirementConfig>) => onRetirementConfigChange({ ...cfg, ...patch });

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Economic retirement</h3>
        <p>
          The run chooses how much of an existing unit is kept, between 0 (or its <code>p_nom_min</code>) and its <code>p_nom</code> of today. Capacity that is kept costs its
          yearly fixed cost; the investment is already paid and changes nothing. The answer is for the modelled period: it is not a year of closure.
        </p>
      </header>
      <Choice label="Mode" value={cfg.enabled ? 'on' : 'off'} options={[['off', 'Off'], ['on', 'On']]} onChange={(v) => set({ enabled: v === 'on' })} />
      <p className="sg-setting-hint">
        Every unit that may retire needs its yearly cost of staying open in the column <code>fom_cost</code>, in currency per MW
        and year. The older <code>retirement_fixed_cost</code> is read where that is blank or 0. These values hold for generation, renewables and storage alike, except where one of them states its own. Works in a single run and in a chain with LT. Not with a rolling run on its own, investment periods, stochastic,
        security-constrained, market simulation or near-optimal runs.
      </p>
      {cfg.enabled && (
        <>
          <Choice label="Units that may retire" value={cfg.units} options={[['selected', 'Selected'], ['all', 'All with a stated cost']]} onChange={(units) => set({ units })} />
          <p className="sg-setting-hint">
            The column <code>can_retire</code> decides for one unit: true = it may retire, false = never.
            {cfg.units === 'selected' && ' The rules below add every row whose column holds one of the values.'}
          </p>
          {cfg.units === 'selected' && (
            <>
              <Rules rules={cfg.rules} onChange={(rules) => set({ rules })} />
              <p className="sg-setting-hint">Sheet, column (for example carrier), and the values, one per line.</p>
            </>
          )}
          <Choice label="Size of a step" value={cfg.wholeUnits ? 'whole' : 'any'} options={[['any', 'Any MW'], ['whole', 'Whole units']]} onChange={(v) => set({ wholeUnits: v === 'whole' })} />
          <p className="sg-setting-hint">
            A whole unit has the size of <code>p_nom_mod</code>, else of <code>outage_unit_mw</code>, else the row is one unit. Whole units make the problem an integer one: it is slower, and a
            capacity market then has no price.
          </p>
        </>
      )}
    </section>
  );
}
