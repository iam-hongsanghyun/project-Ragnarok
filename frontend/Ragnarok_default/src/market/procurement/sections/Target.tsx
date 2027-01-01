/** Target: the renewable share the site wants, and which of its equipment counts in it. */
import React from 'react';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import type { Primitive } from 'app/types';
import { busesOf, freeName, ownGenerators, setTarget, SHEETS, showsYears, SITE_OF, targetFields } from '../logic/tables';
import { useTable, type TableProps } from '../useTable';
import { Fields, Header, NameList, SaveBar } from './Parts';

export interface TargetSectionProps extends TableProps {
  onUpdateRow: (sheet: 'generators', rowIndex: number, key: string, value: Primitive) => void;
}

const SAID: Record<string, string> = { yes: 'renewable', no: 'not renewable', '': 'does not say' };

export function TargetSection({ onUpdateRow, ...props }: TargetSectionProps) {
  const table = useTable('targets', props);
  const { draft, change } = table;
  const [at, setAt] = usePersistedState<number>('ui:procurement:target', 0);
  const open = Math.min(Math.max(at, 0), draft.length - 1);
  const row = draft[open];
  const set = (key: string, value: string) => change(draft.map((r, i) => (i === open ? setTarget(r, key, value) : r)));
  const rows = props.model[SHEETS.sites] ?? [];
  const sites = rows.map((r) => String(r.site ?? ''));
  const mine = rows.find((r) => row?.site && String(r.site ?? '') === row.site);
  const own = ownGenerators(props.model, (mine ? [mine] : rows).flatMap(busesOf));
  return (
    <section className="constraints-workspace-section" data-tour="procurement-target">
      <Header title="Target">
        How much of the power the site uses must be renewable, and how closely it is matched. A run that cannot reach it says how much can be reached.
      </Header>
      <NameList
        label="Target" names={draft.map((r) => r.target ?? '')} added={table.added} open={open} onOpen={setAt}
        onAdd={() => { change([...draft, { target: freeName('Target', table.names) }]); setAt(draft.length); }}
        onRemove={() => { change(draft.filter((_, i) => i !== open)); setAt(Math.max(open - 1, 0)); }}
      />
      {!row && <p className="sg-setting-hint">No target. The run then looks at cost alone.</p>}
      {row && (
        <SectionTabs id="procurementTarget" label={`Target ${row.target ?? ''}`}>
          <SectionTab id="basics" label="Basics">
            <Fields
              row={row} base={table.base?.of[open]} onChange={set}
              fields={[...targetFields(row, showsYears(props.pathwayConfig, draft)), ...(sites.length > 1 || row.site ? [{ ...SITE_OF, blank: sites.length > 1 ? 'needed' : SITE_OF.blank, options: sites.map((s): [string, string] => [s, s]) }] : [])]}
            />
          </SectionTab>
          <SectionTab id="own" label="Own equipment">
            <p className="sg-setting-hint">A generator counts when its row says that it is renewable, or else its carrier. Its name is not read. An offer says it on the page Offers.</p>
            {own.length === 0 ? <p className="sg-setting-hint">No generator stands at the site.</p> : (
              <table className="sg-table" data-table="procurement-renewable">
                <thead><tr><th>Generator</th><th>Carrier</th><th>Renewable</th></tr></thead>
                <tbody>
                  {own.map((g) => (
                    <tr key={g.at}>
                      <td>{g.name}</td><td>{g.carrier}</td>
                      <td>
                        <select className="sg-select" aria-label={`Renewable, ${g.name}`} value={g.said} onChange={(e) => onUpdateRow('generators', g.at, 'renewable', e.target.value)}>
                          <option value="">As its carrier ({SAID[g.ofCarrier]})</option><option value="yes">Yes</option><option value="no">No</option>
                        </select>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="sg-setting-hint">This writes the column renewable of the sheet generators at once. A carrier is set in Model → Editor, sheet carriers.</p>
          </SectionTab>
        </SectionTabs>
      )}
      <SaveBar table={table} about={SHEETS.targets} />
    </section>
  );
}
