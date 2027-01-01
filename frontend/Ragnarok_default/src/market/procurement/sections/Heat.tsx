/** The heat of a site: its demand and its present boiler, made once from a form. Afterwards they are ordinary rows of the model. */
import React, { useState } from 'react';
import { Choice } from 'app/retirement/sections/Retirement';
import { usePlace } from 'app/place/place';
import { addHeat, type NewHeat } from '../api';
import { numbersIn, type Draft, type Field } from '../logic/tables';
import { useJob, type TableProps } from '../useTable';
import { Fields } from './Parts';

type Use = 'heat' | 'gas';
type How = 'flat' | 'yearly' | 'hours';
const USES: [Use, string][] = [['heat', 'The heat demand'], ['gas', 'The gas the boiler uses today']];
const HOW: [How, string][] = [['flat', 'The same every hour'], ['yearly', 'Energy of a year'], ['hours', 'Hour by hour']];

const howFields = (use: Use, how: How): Field[] => {
  const what = use === 'gas' ? 'Gas' : 'Heat';
  if (how === 'flat') return [{ key: 'mw', label: `${what} (MW)`, blank: 'needed' }];
  if (how === 'yearly') return [{ key: 'yearly_mwh', label: `${what} (MWh/year)`, blank: 'needed' }, { key: 'shape', label: 'Shape', blank: 'the same every hour', hint: 'The name of a series or of a load of the model.' }];
  return [];
};
const boilerFields = (use: Use): Field[] => [
  { key: 'boiler_efficiency', label: 'Efficiency of the boiler (heat for each MWh of gas)', blank: use === 'gas' ? 'needed' : 'there is no boiler' },
  { key: 'boiler_mw', label: 'Most heat of the boiler (MW)', blank: 'the highest heat demand' },
];

/** What the form says, as the body of the request; a text in a number field is named. */
export function newHeatOf(site: string, use: Use, how: How, row: Draft): NewHeat {
  const number = (key: string, label: string, needed: boolean): number | undefined => {
    if (!row[key]?.trim()) { if (needed) throw new Error(`${label} is needed, as a number.`); return undefined; }
    const value = Number(row[key]);
    if (!Number.isFinite(value)) throw new Error(`${label} is not a number.`);
    return value;
  };
  const body: NewHeat = { site, use };
  if (how === 'hours') body.series = numbersIn(row.values ?? '');
  else for (const f of howFields(use, how)) {
    if (f.key === 'shape') { if (row.shape?.trim()) body.shape = row.shape.trim(); } else body[f.key as 'mw' | 'yearly_mwh'] = number(f.key, f.label, true);
  }
  for (const f of boilerFields(use)) {
    const value = number(f.key, f.label, f.blank === 'needed');
    if (value !== undefined) body[f.key as 'boiler_efficiency' | 'boiler_mw'] = value;
  }
  return body;
}

export function HeatForm({ site, onMade, ...props }: TableProps & { site: string; onMade: () => void }) {
  const [use, setUse] = useState<Use>('heat');
  const [how, setHow] = useState<How>('flat');
  const [row, setRow] = useState<Draft>({});
  const job = useJob();
  const { sessionId } = usePlace();
  const set = (key: string, value: string) => setRow({ ...row, [key]: value });
  const values = `${use === 'gas' ? 'Gas' : 'Heat'} (MW), one value for each snapshot`;
  const make = () => job.run(async () => {
    const heat = newHeatOf(site, use, how, row);
    await props.onSessionSync?.();
    await addHeat(heat, sessionId);
    await props.onSessionReload?.();
    onMade();
  });
  return (
    <div data-form="procurement-heat">
      <h4>Heat of {site}</h4>
      <Choice label="What is known" value={use} options={USES} onChange={setUse} />
      <Choice label="Entered as" value={how} options={HOW} onChange={setHow} />
      <Fields row={row} onChange={set} fields={howFields(use, how)} />
      {how === 'hours' && (
        <div className="sg-setting-row">
          <label className="sg-setting-label">{values}
            <textarea className="sg-text-input" rows={4} aria-label={values} placeholder="needed" value={row.values ?? ''} onChange={(e) => set('values', e.target.value)} />
          </label>
        </div>
      )}
      <Fields row={row} onChange={set} fields={boilerFields(use)} />
      <p className="sg-setting-hint">This adds a heat bus with the demand, and with a boiler also a gas bus and the boiler between them. Then enter a gas tariff or offer, and add a heat pump, an electric boiler, a CHP or a heat store on the page DER.</p>
      <div className="forge-actions"><button type="button" className="run-button" disabled={job.busy} onClick={() => void make()}>{job.busy ? 'Adding the heat...' : 'Add the heat'}</button></div>
      {job.error && <p className="sg-setting-hint" role="alert">{job.error}</p>}
    </div>
  );
}
