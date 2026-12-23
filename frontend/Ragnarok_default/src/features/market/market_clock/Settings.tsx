/** The settings of a market run. A blank field is missing; nothing is filled in for the user. */
import React from 'react';
import { STAGES, type Connected, type MarketSettings, type Period, type Stage } from './api';

/** A number field whose blank is a blank, not a zero. */
function NumberField({ label, value, onChange, step }: { label: string; value: number | undefined; onChange: (v: number | undefined) => void; step?: string }) {
  const [draft, setDraft] = React.useState(value === undefined ? '' : String(value));
  const read = (text: string) => (text.trim() === '' || !Number.isFinite(Number(text)) ? undefined : Number(text));
  React.useEffect(() => { setDraft((d) => (read(d) === value ? d : value === undefined ? '' : String(value))); }, [value]);
  return <input type="number" step={step} aria-label={label} value={draft} onChange={(e) => { setDraft(e.target.value); onChange(read(e.target.value)); }} />;
}

function Periods({ periods, onChange }: { periods: Period[]; onChange: (p: Period[]) => void }) {
  const set = (i: number, patch: Partial<Period>) => onChange(periods.map((p, k) => (k === i ? { ...p, ...patch } : p)));
  return (
    <div>
      <table className="msim-table msim-table--narrow">
        <thead><tr><th>From (MM-DD)</th><th>To (MM-DD)</th><th>Each day stands for (days)</th><th /></tr></thead>
        <tbody>
          {periods.map((p, i) => (
            <tr key={i}>
              <td><input aria-label={`Period ${i + 1}: from`} value={p.from ?? ''} onChange={(e) => set(i, { from: e.target.value })} /></td>
              <td><input aria-label={`Period ${i + 1}: to`} value={p.to ?? ''} onChange={(e) => set(i, { to: e.target.value })} /></td>
              <td><NumberField label={`Period ${i + 1}: weight`} step="any" value={p.weight} onChange={(weight) => set(i, { weight })} /></td>
              <td><button type="button" className="ghost-button sm" onClick={() => onChange(periods.filter((_, k) => k !== i))}>Remove</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" className="ghost-button sm" onClick={() => onChange([...periods, {}])}>Add period</button>
    </div>
  );
}

const DOES: Record<Stage, string> = {
  LT: 'Years: who builds and retires what; WACC, needed price and loans. Off: nobody builds or retires, and what is due comes into service or retires on its date.',
  PASA: 'Whether load can be served, by region and month. Off: nothing is checked and no operator is asked.',
  MT: 'Months: outages and the use of each month. Off: the outages are those in RAGNAROK_MaintenanceSchedule.',
  ST: 'Days: offers, dispatch, prices and payments. Off: no prices and no income of a company.',
};

/** One switch per stage. Any combination may run. */
function StageSwitches({ stages, onChange }: { stages: Stage[]; onChange: (s: Stage[] | undefined) => void }) {
  const flip = (stage: Stage) => {
    const now = STAGES.filter((s) => stages.includes(s) !== (s === stage));
    onChange(now.length === STAGES.length ? undefined : now);
  };
  return (
    <div role="group" aria-label="Stages that run">
      {STAGES.map((s) => (
        <label key={s} className="msim-stage">
          <input type="checkbox" aria-label={s} checked={stages.includes(s)} onChange={() => flip(s)} />
          <strong>{s}</strong><span className="msim-note">{DOES[s]}</span>
        </label>
      ))}
    </div>
  );
}

interface Props { settings: MarketSettings; onChange: (s: MarketSettings) => void; policies: string[]; connected: Connected | null }

export function SettingsForm({ settings, onChange, policies, connected }: Props) {
  const set = (patch: MarketSettings) => onChange({ ...settings, ...patch });
  const sources = Object.keys(connected ?? {}).filter((k) => k.startsWith('actors.') && connected?.[k]).map((k) => k.slice('actors.'.length));
  const stages = settings.stages ?? [...STAGES];
  const days = stages.includes('ST');
  const decides = stages.some((s) => s !== 'PASA');
  const withNow = (choices: string[], now: string | undefined) => (now && !choices.includes(now) ? [...choices, now] : choices);
  return (
    <>
      <StageSwitches stages={stages} onChange={(next) => set({ stages: next })} />
      <div className="msim-row">
        <label className="msim-field"><span>First year</span><NumberField label="First year" value={settings.fromYear} onChange={(fromYear) => set({ fromYear })} /></label>
        <label className="msim-field"><span>Last year</span><NumberField label="Last year" value={settings.toYear} onChange={(toYear) => set({ toYear })} /></label>
        <label className="msim-field" title="Every simulated year uses the snapshots and series of this year. Blank: each year has its own.">
          <span>Series of year</span><NumberField label="Series of year" value={settings.seriesYear} onChange={(seriesYear) => set({ seriesYear })} />
        </label>
        {days && <label className="msim-field"><span>Days</span>
          <select aria-label="Days" value={settings.days ?? ''} onChange={(e) => set({ days: (e.target.value || undefined) as MarketSettings['days'] })}>
            <option value="">Choose...</option>
            <option value="all">Every day</option>
            <option value="periods">Stated periods</option>
          </select>
        </label>}
        <label className="msim-field"><span>Policy</span>
          <select aria-label="Policy" value={settings.policy ?? ''} onChange={(e) => set({ policy: e.target.value || undefined })}>
            <option value="">None</option>
            {withNow(policies, settings.policy).map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
        </label>
        {decides && <label className="msim-field"><span>Decisions from</span>
          <select aria-label="Decisions from" value={settings.actors ?? ''} onChange={(e) => set({ actors: e.target.value || undefined })}>
            <option value="">Choose...</option>
            {withNow(sources, settings.actors).map((a) => <option key={a} value={a}>{a === 'table' ? 'table (RAGNAROK_Sim_decisions)' : a}</option>)}
          </select>
        </label>}
        {decides && <label className="msim-field" title="Whole number. The same seed gives the same result."><span>Seed</span><NumberField label="Seed" value={settings.seed} onChange={(seed) => set({ seed })} /></label>}
      </div>
      {days && settings.days === 'periods' && <Periods periods={settings.periods ?? []} onChange={(periods) => set({ periods })} />}
    </>
  );
}
