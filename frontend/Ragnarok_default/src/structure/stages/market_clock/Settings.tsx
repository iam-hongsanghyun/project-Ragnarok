/** The settings of a market run as a whole. A blank field is missing; nothing is filled in for the user. What belongs to one stage is on its tab. */
import React from 'react';
import { getMagoCapability, MAGO_DISABLED_TOOLTIP, magoStatusSummary } from 'app/project_settings/logic/magoCapability';
import { STAGES, wayOf, type MarketSettings, type Period } from 'app/market_cards/api';
import { type Connected } from './api';
import { PolicyChoice } from './PolicyChoice';
import { StageChoices } from './StageChoices';

/** A number field whose blank is a blank, not a zero. */
export function NumberField({ label, value, onChange, step }: { label: string; value: number | undefined; onChange: (v: number | undefined) => void; step?: string }) {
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

/** Which days ST runs. */
export function RunDays({ settings, onChange }: { settings: MarketSettings; onChange: (s: MarketSettings) => void }) {
  return (
    <>
      <div className="msim-row">
        <label className="msim-field"><span>Days</span>
          <select aria-label="Days" value={settings.days ?? ''} onChange={(e) => onChange({ ...settings, days: (e.target.value || undefined) as MarketSettings['days'] })}>
            <option value="">Choose...</option>
            <option value="all">Every day</option>
            <option value="periods">Stated periods</option>
          </select>
        </label>
        <span className="msim-note">{settings.days === 'periods' ? 'Only these days are run. Each stands for so many days, by which its energy and money count.' : 'Fewer days make a run shorter.'}</span>
      </div>
      {settings.days === 'periods' && <Periods periods={settings.periods ?? []} onChange={(periods) => onChange({ ...settings, periods })} />}
    </>
  );
}

interface Props { settings: MarketSettings; onChange: (s: MarketSettings) => void; policies: string[]; connected: Connected | null }

export function RunSettings({ settings, onChange, policies, connected }: Props) {
  const set = (patch: MarketSettings) => onChange({ ...settings, ...patch });
  const mago = getMagoCapability();
  const magoActive = mago.active && connected?.['actors.mago'] !== false;
  const connectedSources = Object.keys(connected ?? {}).filter((k) => k.startsWith('actors.') && connected?.[k]).map((k) => k.slice('actors.'.length));
  const sources = connectedSources.includes('mago') ? connectedSources : [...connectedSources, 'mago'];
  const on = STAGES.filter((s) => wayOf(settings.stages, s) !== 'off');
  // Nobody decides in a stage that is optimised, so a run of such stages needs no source of decisions and no seed.
  const decides = on.some((s) => s !== 'PASA' && wayOf(settings.stages, s) === 'simulate');
  const withNow = (choices: string[], now: string | undefined) => (now && !choices.includes(now) ? [...choices, now] : choices);
  return (
    <>
      <div className="msim-row">
        <label className="msim-field"><span>First year</span><NumberField label="First year" value={settings.fromYear} onChange={(fromYear) => set({ fromYear })} /></label>
        <label className="msim-field"><span>Last year</span><NumberField label="Last year" value={settings.toYear} onChange={(toYear) => set({ toYear })} /></label>
        <label className="msim-field" title="Every simulated year uses the snapshots and series of this year. Blank: each year has its own.">
          <span>Series of year</span><NumberField label="Series of year" value={settings.seriesYear} onChange={(seriesYear) => set({ seriesYear })} />
        </label>
        {decides && <label className="msim-field"><span>Decisions from</span>
          <select
            aria-label="Decisions from"
            value={settings.actors ?? ''}
            onChange={(e) => {
              const next = e.target.value || undefined;
              if (next === 'mago' && !magoActive) return;
              set({ actors: next });
            }}
          >
            <option value="">Choose...</option>
            {withNow(sources, settings.actors).map((a) => {
              const isDisabledMago = a === 'mago' && !magoActive;
              return (
                <option
                  key={a}
                  value={a}
                  disabled={isDisabledMago}
                  className={isDisabledMago ? 'mago-disabled' : undefined}
                  title={isDisabledMago ? MAGO_DISABLED_TOOLTIP : undefined}
                >
                  {a === 'table' ? 'table (RAGNAROK_Sim_decisions)' : a}
                </option>
              );
            })}
          </select>
        </label>}
        {decides && <label className="msim-field" title="Whole number. The same seed gives the same result."><span>Seed</span><NumberField label="Seed" value={settings.seed} onChange={(seed) => set({ seed })} /></label>}
      </div>
      {decides && !magoActive && settings.actors === 'mago' && (
        <p className="mago-disabled-banner" role="status" title={MAGO_DISABLED_TOOLTIP}>
          {magoStatusSummary(mago)}
        </p>
      )}
      <StageChoices stages={settings.stages} onChange={(stages) => set({ stages })} />
      {on.includes('LT') && on.length > 1 && (
        <label className="msim-field"><span>Order of the years</span>
          <select aria-label="Order of the years" value={settings.order ?? 'loop'} onChange={(e) => set({ order: e.target.value as MarketSettings['order'] })}>
            <option value="loop">Loop: after each LT the other stages run, and the next LT sees their results</option>
            <option value="once">Once: LT decides all years first, then the other stages run with what it decided</option>
          </select>
        </label>
      )}
      <PolicyChoice settings={settings} onChange={onChange} policies={policies} />
    </>
  );
}
