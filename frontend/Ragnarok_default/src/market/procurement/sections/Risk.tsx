/** Risk: what the plan costs when the market price is another one, and the mix of contracts for less of that risk. */
import React from 'react';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { freeName, riskFields, SCENARIO_FIELDS, setRisk, SHEETS } from '../logic/tables';
import { together, useTable, type TableProps } from '../useTable';
import { OldForm } from './OldForm';
import { Fields, Header, NameList, SaveBar } from './Parts';

export function RiskSection(props: TableProps) {
  const risk = useTable('risk', props);
  const cases = useTable('scenarios', props);
  const [at, setAt] = usePersistedState<number>('ui:procurement:scenario', 0);
  const open = Math.min(Math.max(at, 0), cases.draft.length - 1);
  const row = risk.draft[0];
  const one = cases.draft[open];
  const fields = row && riskFields(row);
  const set = (key: string, value: string) => risk.change([setRisk(row, key, value), ...risk.draft.slice(1)]);
  const both = together(risk, cases, props);
  const drawn = Boolean(row?.scenarios);
  return (
    <section className="constraints-workspace-section" data-tour="procurement-risk">
      <Header title="Risk">
        The run makes its plan for the expected prices. Here its cost is worked out again in many scenarios of the market price, with the operation of the site as planned: battery and heat pump do not react.
      </Header>
      <OldForm {...props} />
      {!row && (
        <>
          <p className="sg-setting-hint">Risk is not looked at. The run then gives one cost, at the expected prices.</p>
          <div className="forge-actions"><button type="button" className="tb-btn" onClick={() => risk.change([{ risk: 'Risk' }])}>Look at risk</button></div>
        </>
      )}
      {row && fields && (
        <SectionTabs id="procurementRisk" label="Risk">
          <SectionTab id="measure" label="Measure">
            <Fields row={row} base={risk.base?.of[0]} onChange={set} fields={fields.measure} />
          </SectionTab>
          <SectionTab id="drawn" label="Drawn scenarios">
            <Fields row={row} base={risk.base?.of[0]} onChange={set} fields={fields.drawn} />
          </SectionTab>
          <SectionTab id="stated" label="Own scenarios" problem={!drawn && cases.draft.length === 0 && 'Draw scenarios, or enter one.'}>
            <p className="sg-setting-hint">Each changes the expected prices by its numbers and counts as much as a drawn one.</p>
            <NameList
              label="Scenario" names={cases.draft.map((r) => r.scenario ?? '')} added={cases.added} open={open} onOpen={setAt}
              onAdd={() => { cases.change([...cases.draft, { scenario: freeName('Scenario', cases.names) }]); setAt(cases.draft.length); }}
              onRemove={() => { cases.change(cases.draft.filter((_, i) => i !== open)); setAt(Math.max(open - 1, 0)); }}
            />
            {one && <Fields row={one} base={cases.base?.of[open]} onChange={(key, value) => cases.change(cases.draft.map((r, i) => (i === open ? { ...r, [key]: value } : r)))} fields={SCENARIO_FIELDS} />}
          </SectionTab>
        </SectionTabs>
      )}
      {(row || both.changed || (risk.base?.removed.length ?? 0) > 0) && (
        <>
          <div className="forge-actions">{row && <button type="button" className="tb-btn tb-btn--muted" onClick={() => risk.change([])}>Remove risk</button>}</div>
          <SaveBar table={both} more={[cases]} about={[SHEETS.risk, SHEETS.scenarios]} />
        </>
      )}
    </section>
  );
}
