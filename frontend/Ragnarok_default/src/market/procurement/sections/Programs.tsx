/** Programs: who pays the site for power that is ready and delivered when it is called. */
import React from 'react';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { busesOf, freeName, programFields, setProgram, SHEETS, SITE_OF, standingOn } from '../logic/tables';
import { useTable, type TableProps } from '../useTable';
import { Fields, Header, NameList, SaveBar, Suggestions } from './Parts';

export function ProgramsSection(props: TableProps) {
  const table = useTable('programs', props);
  const { draft, change } = table;
  const [at, setAt] = usePersistedState<number>('ui:procurement:program', 0);
  const open = Math.min(Math.max(at, 0), draft.length - 1);
  const row = draft[open];
  const set = (key: string, value: string) => change(draft.map((r, i) => (i === open ? setProgram(r, key, value) : r)));
  const rows = props.model[SHEETS.sites] ?? [];
  const sites = rows.map((r) => String(r.site ?? ''));
  const own = standingOn(props.model, rows.flatMap(busesOf)).filter((r) => ['generators', 'storage_units', 'links'].includes(r.sheet)).map((r) => r.name);
  const fields = row && programFields(row);
  return (
    <section className="constraints-workspace-section" data-tour="procurement-programs">
      <Header title="Programs">
        Programs that pay own equipment to be ready and to deliver when it is called, such as demand response or a reserve. The run chooses how much power is promised. 1 MW is sold once in an hour: what is promised does not lower the bill in the same hour.
      </Header>
      <NameList
        label="Program" names={draft.map((r) => r.program ?? '')} added={table.added} open={open} onOpen={setAt}
        onAdd={() => { change([...draft, { program: freeName('Program', table.names) }]); setAt(draft.length); }}
        onRemove={() => { change(draft.filter((_, i) => i !== open)); setAt(Math.max(open - 1, 0)); }}
      />
      {!row && <p className="sg-setting-hint">No program. Own equipment then works for the site alone.</p>}
      {row && fields && (
        <SectionTabs id="procurementPrograms" label={`Program ${row.program ?? ''}`}>
          <SectionTab id="basics" label="Basics">
            <Fields row={row} base={table.base?.of[open]} onChange={set} fields={[...fields.basics, ...(sites.length > 1 || row.site ? [{ ...SITE_OF, blank: sites.length > 1 ? 'needed' : SITE_OF.blank, options: sites.map((s): [string, string] => [s, s]) }] : [])]} />
          </SectionTab>
          <SectionTab id="payment" label="Payment"><Fields row={row} base={table.base?.of[open]} onChange={set} fields={fields.payment} /></SectionTab>
          <SectionTab id="calls" label="Calls"><Fields row={row} base={table.base?.of[open]} onChange={set} fields={fields.calls} /></SectionTab>
        </SectionTabs>
      )}
      <Suggestions model={props.model} series={table.stored?.series ?? []} equipment={own} />
      <SaveBar table={table} about={SHEETS.programs} />
    </section>
  );
}
