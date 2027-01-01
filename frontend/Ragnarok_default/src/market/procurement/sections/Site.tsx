/** The site: where the buyer stands in the model, its market price, its series, and whether a run solves it. */
import React, { useEffect, useState } from 'react';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { Choice } from 'app/retirement/sections/Retirement';
import type { ProcurementConfig } from 'app/types';
import { usePlace } from 'app/place/place';
import { fetchReportRuns } from 'app/session/api/runs';
import { getTables, makeSite, removeSeries, saveSeries, type NewSite, type SeriesSummary } from '../api';
import { freeName, numbersIn, RESAMPLED, SHEETS, SITE_FIELDS, type Draft, type Field } from '../logic/tables';
import { useJob, useTable, type TableProps } from '../useTable';
import { HeatForm } from './Heat';
import { Fields, Header, NameList, SaveBar, Suggestions } from './Parts';

export interface SiteSectionProps extends TableProps {
  procurementConfig: ProcurementConfig;
  onProcurementConfigChange: (config: ProcurementConfig) => void;
}

type Load = 'flat' | 'yearly' | 'hours' | 'model';
const LOADS: [Load, string][] = [['flat', 'The same every hour'], ['yearly', 'Energy of a year'], ['hours', 'Hour by hour'], ['model', 'Buses of the model']];
const LOAD_FIELDS: Record<Load, Field[]> = {
  flat: [{ key: 'load_mw', label: 'Load (MW)', blank: 'needed' }],
  yearly: [
    { key: 'yearly_mwh', label: 'Energy (MWh/year)', blank: 'needed' },
    { key: 'load_shape', label: 'Shape', blank: 'the same every hour', hint: 'The name of a series or of a load of the model.' },
  ],
  hours: [],
  model: [{ key: 'buses', label: 'Buses, the first has the meter', blank: 'needed', suggest: 'bus', hint: 'Several are separated by a comma. Their loads and equipment are the site.' }],
};

/** What the form says, as the body of the request; a text in a number field is named. */
export function newSiteOf(load: Load, row: Draft): NewSite {
  const number = (key: string, label: string) => {
    const value = Number(row[key]);
    if (!row[key]?.trim() || !Number.isFinite(value)) throw new Error(`${label} is needed, as a number.`);
    return value;
  };
  const site = row.site?.trim() ?? '';
  if (!site) throw new Error('The site needs a name.');
  if (load === 'flat') return { site, load_mw: number('load_mw', 'Load (MW)') };
  if (load === 'yearly') return { site, yearly_mwh: number('yearly_mwh', 'Energy (MWh/year)'), ...(row.load_shape?.trim() ? { load_shape: row.load_shape.trim() } : {}) };
  if (load === 'hours') return { site, load_series: numbersIn(row.values ?? '') };
  if (!row.buses?.trim()) throw new Error('Name the buses of the site.');
  return { site, buses: row.buses.trim() };
}

function MakeSite({ names, onMade, ...props }: TableProps & { names: string[]; onMade: () => void }) {
  const [load, setLoad] = useState<Load>('flat');
  const [row, setRow] = useState<Draft>({ site: freeName('Site', names) });
  const job = useJob();
  const { sessionId } = usePlace();
  const make = () => job.run(async () => {
    const site = newSiteOf(load, row);
    await props.onSessionSync?.();
    await makeSite(site, sessionId);
    await props.onSessionReload?.();
    onMade();
  });
  return (
    <div data-form="procurement-site">
      <Fields row={row} onChange={(key, value) => setRow({ ...row, [key]: value })} fields={[{ key: 'site', label: 'Name', blank: 'needed' }]} />
      <Choice label="Load" value={load} options={LOADS} onChange={setLoad} />
      <Fields row={row} onChange={(key, value) => setRow({ ...row, [key]: value })} fields={LOAD_FIELDS[load]} />
      {load === 'hours' && (
        <div className="sg-setting-row">
          <label className="sg-setting-label">Load (MW), one value for each snapshot
            <textarea className="sg-text-input" rows={4} aria-label="Load (MW), one value for each snapshot" placeholder="needed" value={row.values ?? ''} onChange={(e) => setRow({ ...row, values: e.target.value })} />
          </label>
        </div>
      )}
      <p className="sg-setting-hint">{load === 'model' ? 'Nothing is added to the model: a run takes these buses out of it.' : 'This adds a bus and a load with the name of the site. The model needs its snapshots first.'}</p>
      <div className="forge-actions"><button type="button" className="run-button" disabled={job.busy} onClick={() => void make()}>{job.busy ? 'Making the site...' : 'Make the site'}</button></div>
      {job.error && <p className="sg-setting-hint" role="alert">{job.error}</p>}
    </div>
  );
}

function SeriesEditor({ series, onChanged, ...props }: TableProps & { series: SeriesSummary[]; onChanged: () => void }) {
  const [name, setName] = useState('');
  const [values, setValues] = useState('');
  const job = useJob();
  const { sessionId, inCase } = usePlace();
  const write = (job_: () => Promise<unknown>, done: string) => job.run(async () => {
    await props.onSessionSync?.();
    await job_();
    onChanged();
    return done;
  });
  const num = (v: number | null) => (v === null ? '-' : v.toLocaleString(undefined, { maximumSignificantDigits: 5 }));
  return (
    <>
      <p className="sg-setting-hint">Prices by hour, or the output of an offer for each MW (0 to 1). A cell of a site or an offer names the series.</p>
      {series.length > 0 && (
        <table className="sg-table">
          <thead><tr><th>Series</th><th className="sg-table__num">Values</th><th className="sg-table__num">Least</th><th className="sg-table__num">Mean</th><th className="sg-table__num">Most</th><th /></tr></thead>
          <tbody>
            {series.map((s) => (
              <tr key={s.name}>
                <td>{s.name}</td><td className="sg-table__num">{s.count}</td><td className="sg-table__num">{num(s.min)}</td><td className="sg-table__num">{num(s.mean)}</td><td className="sg-table__num">{num(s.max)}</td>
                <td><button type="button" className="tb-btn tb-btn--muted" aria-label={`Remove series ${s.name}`} disabled={job.busy} onClick={() => void write(() => removeSeries(s.name, sessionId), 'Removed.')}>Remove</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="sg-setting-row">
        <label className="sg-setting-label">Name <input type="text" className="sg-text-input" aria-label="Name of the series" value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label className="sg-setting-label">Values, one for each snapshot
          <textarea className="sg-text-input" rows={4} aria-label="Values, one for each snapshot" value={values} onChange={(e) => setValues(e.target.value)} />
        </label>
      </div>
      <div className="forge-actions">
        <button type="button" className="tb-btn" disabled={job.busy || !name.trim() || !values.trim()} onClick={() => void write(async () => { await saveSeries(name.trim(), numbersIn(values), sessionId); setName(''); setValues(''); }, inCase ? `Kept in the case ${inCase.name}.` : 'Saved in the project.')}>Save series</button>
      </div>
      {job.error && <p className="sg-setting-hint" role="alert">{job.error}</p>}
      {job.message && <p className="sg-setting-hint" role="status">{job.message}</p>}
    </>
  );
}

export function SiteSection({ procurementConfig, onProcurementConfigChange, ...rest }: SiteSectionProps) {
  const props: TableProps = { model: rest.model, onSessionSync: rest.onSessionSync, onSessionReload: rest.onSessionReload };
  const table = useTable('sites', props);
  const { draft, change, names } = table;
  const [at, setAt] = usePersistedState<number>('ui:procurement:site', 0);
  const [making, setMaking] = useState(false);
  // the form is opened on purpose: a site without heat has nothing to fill in, so its tab shows no open point
  const [heating, setHeating] = useState<string | null>(null);
  const open = Math.min(Math.max(at, 0), draft.length - 1);
  const row = draft[open];
  const set = (key: string, value: string) => change(draft.map((r, i) => (i === open ? { ...r, [key]: value } : r)));
  const [runs, setRuns] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    fetchReportRuns().then((all) => { if (live) setRuns(all.map((r) => r.name)); }).catch(() => { if (live) setRuns([]); });
    return () => { live = false; };
  }, []);
  const check = useJob();
  const { sessionId, inCase } = usePlace();
  const [notes, setNotes] = useState<string[]>([]);
  return (
    <section className="constraints-workspace-section" data-tour="procurement-site">
      <Header title="Site">
        The place that buys: its load, its meter and the market price it sees. Each other page is there when it has rows: a site with solar alone, with a battery and a tariff, or with offers alone can all be run.
      </Header>
      {inCase ? <p className="sg-setting-hint">The solve box below the case says what is solved.</p> : <Choice
        label="A run solves" value={procurementConfig.enabled ? 'site' : 'model'} options={[['model', 'The whole model'], ['site', 'The site']]}
        onChange={(v) => onProcurementConfigChange({ ...procurementConfig, enabled: v === 'site' })}
      />}
      {draft.length > 0 && <NameList
        label="Site" names={draft.map((r) => r.site ?? '')} added={table.added} open={making ? -1 : open} onOpen={(i) => { setMaking(false); setAt(i); }} onAdd={() => setMaking(true)}
        onRemove={() => { change(draft.filter((_, i) => i !== open)); setAt(Math.max(open - 1, 0)); }}
      />}
      {(making || draft.length === 0) && <MakeSite {...props} names={names} onMade={() => { setMaking(false); setAt(draft.length); table.refresh(); }} />}
      {row && !making && (
        <SectionTabs id="procurementSite" label={`Site ${row.site ?? ''}`}>
          <SectionTab id="place" label="Basics"><Fields row={row} base={table.base?.of[open]} onChange={set} fields={[{ key: 'site', label: 'Name', blank: 'needed' }, ...SITE_FIELDS.place, ...(row.resampled ? [RESAMPLED] : [])]} /></SectionTab>
          <SectionTab id="market" label="Market price"><Fields row={row} base={table.base?.of[open]} onChange={set} fields={SITE_FIELDS.market} /></SectionTab>
          <SectionTab id="heat" label="Heat and gas">
            <Fields row={row} base={table.base?.of[open]} onChange={set} fields={SITE_FIELDS.gas} />
            {(props.model.buses ?? []).some((b) => String(b.name ?? '') === `${row.site ?? ''} heat`)
              ? <p className="sg-setting-hint">Its heat is on the bus {row.site} heat. Demand and boiler are rows of the model: change them in Model → Editor, sheets loads and links.</p>
              : table.changed && !inCase
                ? <p className="sg-setting-hint">Save the site to add its heat.</p>
                : heating !== row.site
                  ? <div className="forge-actions"><button type="button" className="tb-btn" onClick={() => { void (table.changed ? table.save() : Promise.resolve()).then(() => setHeating(row.site ?? '')); }}>Add heat to the site</button></div>
                  : <HeatForm key={row.site} {...props} site={row.site ?? ''} onMade={table.refresh} />}
          </SectionTab>
          <SectionTab id="series" label="Series"><SeriesEditor {...props} series={table.stored?.series ?? []} onChanged={table.refresh} /></SectionTab>
        </SectionTabs>
      )}
      <Suggestions model={props.model} series={table.stored?.series ?? []} runs={runs} />
      {(draft.length > 0 || table.changed) && <SaveBar table={table} about={SHEETS.sites} />}
      {draft.length > 0 && (
        <div className="forge-actions">
          <button type="button" className="tb-btn" disabled={check.busy || (table.changed && !inCase)} onClick={() => void check.run(async () => {
            setNotes([]);
            await props.onSessionSync?.();
            if (inCase && table.changed) { await table.write(); await props.onSessionReload?.(); }
            const found = (await getTables(true, sessionId)).check;
            if (!found?.ready) throw new Error(found?.problems.join(' ') ?? 'The server did not check the tables.');
            setNotes(found.notes);
            return 'A run can use the site, its offers and its tariff.';
          })}>Check what a run would use</button>
        </div>
      )}
      {check.error && <p className="sg-setting-hint" role="alert">{check.error}</p>}
      {check.message && <p className="sg-setting-hint" role="status">{check.message}</p>}
      {notes.length > 0 && <ul className="sg-setting-hint">{notes.map((n) => <li key={n}>{n}</li>)}</ul>}
    </section>
  );
}
