/**
 * Flexible demand resources: list, add, change, remove and preview.
 *
 * A resource is a row of the project sheet RAGNAROK_FlexDemand (docs/flexible-demand.md): a load whose draw moves in time
 * (shift), a part of a load that may be reduced at a cost (reduce), work that needs an amount of energy by a deadline
 * (serve), or a place where one of these may draw (site). The server checks and stores it (`/api/flex-demand`), and every run builds it; there is no apply step.
 */
import React, { useCallback, useEffect, useState } from 'react';
import {
  listFlexDemand, previewFlexDemand, removeFlexDemand, setFlexDemand,
  type FlexDemandList, type FlexDemandPreview, type FlexKind, type FlexResourceRow,
} from 'component/demand/flexible/api';
import { useSessionSync } from 'app/session/useSessionSync';
import { SheetRows } from './DemandResponseApply';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface FlexDemandProps {
  /** Push the browser's working model to the session (the server reads the session). */
  onSessionSync: () => Promise<void>;
  /** Pull the session model back after the server wrote sheets. */
  onSessionReload: () => Promise<void>;
}

type NumberColumn = 'p_min_mw' | 'p_max_mw' | 'energy_mwh' | 'ramp_mw_per_h' | 'cost' | 'factor' | 'max_calls' | 'min_call_h' | 'max_call_h' | 'rest_h';
type TextColumn = 'per' | 'start' | 'end' | 'levels';
/** `place`: the load, or the bus of `serve`; for a site what it draws for. `site`: the bus of a site. */
type Draft = { name: string; kind: FlexKind; place: string; site: string } & Record<NumberColumn | TextColumn, string>;
type Hourly = { text: string; remove: boolean };

const KINDS: { id: FlexKind; label: string; hint: string }[] = [
  { id: 'shift', label: 'Shift', hint: 'The load is served in full; when it draws from the grid can move.' },
  { id: 'reduce', label: 'Reduce', hint: 'A part of the load may be left out at a cost, such as lifts off or slower inference. Several rows on one load make steps.' },
  { id: 'serve', label: 'Serve by a deadline', hint: 'Work at a bus that needs an amount of energy, such as a training job.' },
  { id: 'site', label: 'Site', hint: 'A place where a load or work may draw, such as one of several data centres. The sites of one demand share it in every hour and replace its own bus. List that bus too if it may draw there.' },
];

const NONE = { shift: null, serve: null, site: null };

type FieldGroup = 'limits' | 'energy' | 'calls';

const FIELDS: { key: NumberColumn; group: FieldGroup; label: string; hint: Record<FlexKind, string | null> }[] = [
  { key: 'p_max_mw', group: 'limits', label: 'Upper power limit (MW)', hint: { shift: 'Most the load may draw from the grid.', reduce: 'Most that may be reduced at once.', serve: 'Most the work may draw.', site: 'Most that is drawn here, loss included.' } },
  { key: 'p_min_mw', group: 'limits', label: 'Lower power limit (MW)', hint: { shift: 'Least the load draws. Blank = 0.', reduce: 'Reduction that always happens; with limits on calls, the least while a call lasts. Blank = 0.', serve: 'Least the work draws in its window. Blank = 0.', site: 'Least that is drawn here. Blank = 0.' } },
  { key: 'energy_mwh', group: 'energy', label: 'Energy (MWh)', hint: { shift: 'Most energy that can be ahead or behind.', reduce: 'Most that is reduced in the run, or in each period. Blank = no limit.', serve: 'Energy the work needs, or needs in each period.', site: null } },
  { key: 'cost', group: 'energy', label: 'Cost (per MWh)', hint: { shift: 'Per MWh moved. Blank = free.', reduce: 'Per MWh reduced.', serve: 'Per MWh not served by the deadline. Blank = all of it must be served.', site: 'Per MWh drawn here, on top of the price of power. Blank = 0.' } },
  { key: 'ramp_mw_per_h', group: 'limits', label: 'Rate of change (MW per hour)', hint: { shift: 'Up and down. Blank = no limit.', reduce: 'Up and down. Blank = no limit.', serve: 'Up and down. Blank = no limit.', site: 'Up and down. Blank = no limit.' } },
  { key: 'factor', group: 'energy', label: 'Drawn per MWh served', hint: { shift: null, reduce: null, serve: null, site: 'Loss or overhead: 1.2 draws a fifth more than it serves. Blank = 1.' } },
  { key: 'max_calls', group: 'calls', label: 'Most calls', hint: { ...NONE, reduce: 'In the run, or in each period. A call is a stretch of hours with a reduction. Limits on calls need the lower power limit, or levels. They make the run slower, and it gives no reliable prices.' } },
  { key: 'min_call_h', group: 'calls', label: 'Shortest call (h)', hint: { ...NONE, reduce: 'Blank = no limit.' } },
  { key: 'max_call_h', group: 'calls', label: 'Longest call (h)', hint: { ...NONE, reduce: 'Blank = no limit.' } },
  { key: 'rest_h', group: 'calls', label: 'Rest between calls (h)', hint: { ...NONE, reduce: 'Least time from the end of a call to the next. Blank = no limit.' } },
];

const EMPTY: Draft = { name: '', kind: 'reduce', place: '', site: '', p_min_mw: '', p_max_mw: '', energy_mwh: '', ramp_mw_per_h: '', cost: '', factor: '', max_calls: '', min_call_h: '', max_call_h: '', rest_h: '', levels: '', per: '', start: '', end: '' };
const KEEP: Hourly = { text: '', remove: false };
const shown = (v: unknown): string => (v === null || v === undefined ? '' : String(v));

const toDraft = (r: FlexResourceRow): Draft => ({
  name: r.name, kind: r.kind, place: shown(r.kind === 'serve' ? r.bus : r.load), site: shown(r.kind === 'site' ? r.bus : ''), p_min_mw: shown(r.p_min_mw), p_max_mw: shown(r.p_max_mw),
  energy_mwh: shown(r.energy_mwh), ramp_mw_per_h: shown(r.ramp_mw_per_h), cost: shown(r.cost), factor: shown(r.factor),
  max_calls: shown(r.max_calls), min_call_h: shown(r.min_call_h), max_call_h: shown(r.max_call_h), rest_h: shown(r.rest_h), levels: shown(r.levels), per: shown(r.per), start: shown(r.start), end: shown(r.end),
});

const PER_HINT: Record<FlexKind, string | null> = {
  shift: 'What moved is settled at the end of each period. Blank = at the end of the run.',
  reduce: 'The energy and the most calls count for each period. Blank = for the whole run.',
  serve: 'The energy is needed in each period, as in a factory with a daily output. Blank = once.',
  site: null,
};

/** The row the server stores. Blank fields and those the kind does not use are left out. */
export function toRow(d: Draft): FlexResourceRow {
  const row: FlexResourceRow = { name: d.name.trim(), kind: d.kind, [d.kind === 'serve' ? 'bus' : 'load']: d.place };
  if (d.kind === 'site') row.bus = d.site;
  for (const f of FIELDS) if (f.hint[d.kind] !== null && d[f.key].trim() !== '') row[f.key] = Number(d[f.key]);
  if (d.kind === 'reduce' && d.levels.trim() !== '') row.levels = d.levels.trim();
  for (const k of ['per', 'start', 'end'] as const) if ((k !== 'per' || PER_HINT[d.kind] !== null) && d[k].trim() !== '') row[k] = d[k].trim();
  return row;
}

/** `null` keeps the stored values, `[]` removes them. Throws on text that is not a number. */
export function hourlyValues(h: Hourly, label: string): number[] | null {
  if (h.remove) return [];
  const parts = h.text.split(/[\s,;]+/).filter(Boolean);
  if (parts.length === 0) return null;
  const wrong = parts.find((p) => !Number.isFinite(Number(p)));
  if (wrong !== undefined) throw new Error(`${label}: ${wrong} is not a number.`);
  return parts.map(Number);
}

/** The limits on the calls of a reduction in a few words. */
function callLimits(r: FlexResourceRow): string {
  return [
    r.max_calls ? `${r.max_calls} at most` : '', r.min_call_h ? `${r.min_call_h} h or more` : '', r.max_call_h ? `${r.max_call_h} h or less` : '',
    r.rest_h ? `${r.rest_h} h apart` : '', r.levels ? `levels ${r.levels}` : '',
  ].filter(Boolean).join(', ');
}

export function FlexDemand({ onSessionSync, onSessionReload }: FlexDemandProps) {
  const [list, setList] = useState<FlexDemandList | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  /** Name of the stored resource the form changes; null = a new one. */
  const [editing, setEditing] = useState<string | null>(null);
  const [hourlyMax, setHourlyMax] = useState<Hourly>(KEEP);
  const [hourlyMin, setHourlyMin] = useState<Hourly>(KEEP);
  const [preview, setPreview] = useState<FlexDemandPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try { setList(await listFlexDemand()); } catch (e) { setError(e instanceof Error ? e.message : 'Flexible demand failed'); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  useSessionSync(() => { void refresh(); }); // an agent changed the project

  const run = async (step: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try { await step(); } catch (e) { setError(e instanceof Error ? e.message : 'Flexible demand failed'); } finally { setBusy(false); }
  };
  const open = (d: Draft, name: string | null) => { setDraft(d); setEditing(name); setHourlyMax(KEEP); setHourlyMin(KEEP); setError(null); };
  /** The browser's edits go first, then the server's change comes back into the browser. */
  const write = (change: () => Promise<unknown>) => run(async () => {
    await onSessionSync();
    await change();
    await onSessionReload();
    setPreview(null);
    setDraft(null);
    await refresh();
  });
  const save = () => write(async () => {
    if (!draft) return;
    const row = toRow(draft);
    if (editing === null && list?.resources.some((r) => r.name === row.name)) throw new Error(`A resource called ${row.name} exists. Choose another name, or change that one.`);
    await setFlexDemand(row, hourlyValues(hourlyMin, 'Hourly lower limit'), hourlyValues(hourlyMax, 'Hourly upper limit'));
  });
  const set = (patch: Partial<Draft>) => setDraft((d) => (d ? { ...d, ...patch } : d));

  const stored = list?.resources.find((r) => r.name === editing);
  const buses = list?.buses ?? [];
  const work = (list?.resources ?? []).filter((r) => r.kind === 'serve').map((r) => r.name);
  const places = draft?.kind === 'serve' ? buses : draft?.kind === 'site' ? [...(list?.loads ?? []), ...work] : list?.loads ?? [];

  const numbers = (group: FieldGroup) => draft && FIELDS.filter((f) => f.group === group && f.hint[draft.kind] !== null).map((f) => (
    <div className="sg-setting-row" key={f.key}>
      <label className="sg-setting-label">{f.label}</label>
      <input type="number" min={0} step="any" className="sg-num-input" aria-label={f.label} value={draft[f.key]} onChange={(e) => set({ [f.key]: e.target.value })} />
      <p className="sg-setting-hint">{f.hint[draft.kind]}</p>
    </div>
  ));

  return (
    <div className="flex-demand" data-tour="flex-demand">
      <header className="constraints-workspace-section-header">
        <h3>Flexible demand resources</h3>
        <p>
          Demand that responds with its own limits: a load that moves in time, a part that can be left out at a cost, or work that has to be
          done by a deadline. Each can be spread over several sites. Resources are kept in the project (sheet RAGNAROK_FlexDemand) and every run builds them, so there is nothing to
          apply. They work beside shiftable and price-elastic demand; one load moves by one of the two.
        </p>
      </header>
      {list && list.resources.length > 0 && (
        <div className="rows-scroll"><table className="sg-table">
          <thead><tr><th>Name</th><th>Kind</th><th>Load or bus</th><th>Limits (MW)</th><th>Energy (MWh)</th><th>Window</th><th>Rate (MW/h)</th><th>Cost (per MWh)</th><th>Drawn per MWh served</th><th>Calls</th><th /></tr></thead>
          <tbody>
            {list.resources.map((r, i) => (
              <tr key={`${r.name}-${i}`}>
                <td>{shown(r.name)}</td><td>{shown(r.kind)}</td><td>{r.kind === 'site' ? `${shown(r.bus)} for ${shown(r.load)}` : shown(r.kind === 'serve' ? r.bus : r.load)}</td>
                <td>{r.hourlyMin ? 'hourly' : shown(r.p_min_mw ?? 0)} to {r.hourlyMax ? 'hourly' : shown(r.p_max_mw)}</td>
                <td>{shown(r.energy_mwh)}{r.per ? ` per ${r.per}` : ''}</td><td>{r.start || r.end ? `${shown(r.start) || 'start'} to ${shown(r.end) || 'end'}` : ''}</td>
                <td>{shown(r.ramp_mw_per_h)}</td><td>{shown(r.cost)}</td><td>{shown(r.factor)}</td><td>{callLimits(r)}</td>
                <td>
                  <button type="button" className="tb-btn" disabled={busy} onClick={() => open(toDraft(r), r.name)}>Change</button>
                  <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => void write(() => removeFlexDemand(r.name))}>Remove</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table></div>
      )}
      {list && list.resources.length === 0 && <p className="sg-setting-hint">No resources yet.</p>}
      {list?.problem && <p className="sg-setting-hint" role="alert">A run would stop: {list.problem}</p>}
      <div className="forge-actions">
        <button type="button" className="tb-btn" disabled={busy || !list} onClick={() => open(EMPTY, null)}>Add resource</button>
        <button type="button" className="tb-btn" disabled={busy || !list?.resources.length}
          onClick={() => void run(async () => { await onSessionSync(); setPreview(null); setPreview(await previewFlexDemand()); })}>Preview resources</button>
      </div>
      {draft && (
        <div className="flex-demand-editor">
          <div className="sg-setting-row">
            <label className="sg-setting-label">Name</label>
            <input className="sg-text-input" aria-label="Name" value={draft.name} disabled={editing !== null} onChange={(e) => set({ name: e.target.value })} />
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Kind</label>
            <select className="sg-select" aria-label="Kind" value={draft.kind} onChange={(e) => {
              const kind = e.target.value as FlexKind;
              set({ kind, place: (kind === 'serve') === (draft.kind === 'serve') && !(draft.kind === 'site' && work.includes(draft.place)) ? draft.place : '' });
            }}>
              {KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
            </select>
            <p className="sg-setting-hint">{KINDS.find((k) => k.id === draft.kind)?.hint}</p>
          </div>
          <div className="sg-setting-row">
            <label className="sg-setting-label">{draft.kind === 'serve' ? 'Bus' : draft.kind === 'site' ? 'Draws for' : 'Load'}</label>
            <select className="sg-select" aria-label="Load or bus" value={draft.place} onChange={(e) => set({ place: e.target.value })}>
              {!places.includes(draft.place) && <option value={draft.place}>{draft.place || 'Pick one'}</option>}
              {places.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </div>
          {draft.kind === 'site' && (
            <div className="sg-setting-row">
              <label className="sg-setting-label">Bus of the site</label>
              <select className="sg-select" aria-label="Bus of the site" value={draft.site} onChange={(e) => set({ site: e.target.value })}>
                {!buses.includes(draft.site) && <option value={draft.site}>{draft.site || 'Pick one'}</option>}
                {buses.map((b) => <option key={b} value={b}>{b}</option>)}
              </select>
            </div>
          )}
          <SectionTabs id="flexResource" label="Flexible resource">
            <SectionTab id="limits" label="Power limits">
              {numbers('limits')}
              {draft.kind === 'reduce' && (
                <div className="sg-setting-row">
                  <label className="sg-setting-label">Levels</label>
                  <input className="sg-text-input" aria-label="Levels" placeholder="any power" value={draft.levels} onChange={(e) => set({ levels: e.target.value })} />
                  <p className="sg-setting-hint">The only reductions it can make, in MW (10, 20) or as shares of the load (10%, 20%), such as slower inference. The upper power limit may then stay blank.</p>
                </div>
              )}
              {([['Hourly upper limit (MW)', hourlyMax, setHourlyMax, stored?.hourlyMax], ['Hourly lower limit (MW)', hourlyMin, setHourlyMin, stored?.hourlyMin]] as const).map(([label, value, change, has]) => (
                <div className="sg-setting-row" key={label}>
                  <label className="sg-setting-label">{label}</label>
                  <textarea className="sg-text-input" aria-label={label} rows={2} value={value.text} disabled={value.remove} onChange={(e) => change({ ...value, text: e.target.value })} />
                  {has && <label className="sg-setting-hint"><input type="checkbox" checked={value.remove} onChange={(e) => change({ ...value, remove: e.target.checked })} /> Remove the stored hourly values</label>}
                  <p className="sg-setting-hint">
                    {has ? 'Hourly values are stored; blank keeps them.' : 'Optional: one number per snapshot, in order. They replace the fixed limit.'}
                  </p>
                </div>
              ))}
            </SectionTab>
            <SectionTab id="energy" label="Energy and cost">
              {numbers('energy')}
              {PER_HINT[draft.kind] !== null && <div className="sg-setting-row">
                <label className="sg-setting-label">Energy counts per</label>
                <input className="sg-text-input" aria-label="Energy counts per" list="flex-demand-periods" placeholder="whole run" value={draft.per} onChange={(e) => set({ per: e.target.value })} />
                <datalist id="flex-demand-periods">{['day', 'week', 'month', 'year', '12h'].map((p) => <option key={p} value={p} />)}</datalist>
                <p className="sg-setting-hint">day, week, month, year, or a number of hours such as 36h. {PER_HINT[draft.kind]}</p>
              </div>}
            </SectionTab>
            {draft.kind === 'reduce' && (
              <SectionTab id="calls" label="Calls">
                {numbers('calls')}
              </SectionTab>
            )}
            <SectionTab id="window" label="Window">
              {(['start', 'end'] as const).map((k) => (
                <div className="sg-setting-row" key={k}>
                  <label className="sg-setting-label">{k === 'start' ? 'First snapshot' : 'Last snapshot (deadline)'}</label>
                  <input className="sg-text-input" aria-label={k === 'start' ? 'First snapshot' : 'Last snapshot'} placeholder="2030-01-01 00:00" value={draft[k]} onChange={(e) => set({ [k]: e.target.value })} />
                  <p className="sg-setting-hint">Both are included. Blank = {k === 'start' ? 'from the start' : 'to the end'} of the run.</p>
                </div>
              ))}
            </SectionTab>
          </SectionTabs>
          <div className="forge-actions">
            <button type="button" className="run-button" disabled={busy || !draft.name.trim() || !draft.place || (draft.kind === 'site' && !draft.site)} onClick={() => void save()}>Save resource</button>
            <button type="button" className="tb-btn tb-btn--muted" disabled={busy} onClick={() => setDraft(null)}>Cancel</button>
          </div>
        </div>
      )}
      {error && <p className="sg-setting-hint" role="alert">{error}</p>}
      {preview && (
        <>
          {preview.notes.map((n) => <p key={n} className="sg-setting-hint">{n}</p>)}
          <SheetRows title="Components a run adds" rows={preview.components} />
        </>
      )}
    </div>
  );
}
