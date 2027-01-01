/**
 * When one stage decides: how often, how far it looks beyond that, and its time step. A blank field keeps its stated meaning, which is written beside it;
 * no number is filled in. The years between two LT decisions are here too, because they belong to LT.
 */
import React from 'react';
import { wayOf, type MarketSettings, type RunYear, type Stage, type Timing } from 'app/market_cards/api';
import { NumberField } from './Settings';

const UNIT: Record<Stage, string> = { LT: 'years', PASA: 'months', MT: 'months', ST: 'days' };
const EVERY: Record<Stage, string> = { LT: 'Blank: every year.', PASA: 'Blank: once a year.', MT: 'Blank: every month.', ST: 'Blank: every day.' };
const AHEAD: Record<Stage, string> = {
  LT: 'The last day it may look at goes to the finance part, the expected price and the companies. No rule of the power pack reads it yet, so it changes nothing now.',
  PASA: 'PASA checks these months too.',
  MT: 'PASA looks at these months too, with the outages decided so far.',
  ST: 'The dispatch solves these days too and keeps only the days it decides. This matters to storage, starts and ramps.',
};
const HOURS: Record<Stage, string> = {
  LT: 'Used by the finance part and PASA of the year. Where LT sees prices of ST, finance uses the time step of ST.',
  PASA: 'Blank: that of the stage it follows.',
  MT: 'Used by the PASA of the month.',
  ST: 'Used by demand, dispatch, prices and payments.',
};
/** What is different when the stage is optimised. */
const SOLVED: Partial<Record<Stage, Partial<Record<keyof Timing, string>>>> = {
  MT: { ahead: 'The plan reaches these months too. It must reach as far as the last day before the next MT looks.', hours: 'The plan is made on these steps.' },
  LT: { hours: 'LT is solved on these steps, and finance and PASA of the year use them.' },
  ST: { every: 'Blank: every day. These days are solved together.' },
};

export function StageTiming({ stage, settings, onChange }: { stage: Stage; settings: MarketSettings; onChange: (s: MarketSettings) => void }) {
  const timing = settings.timing?.[stage] ?? {};
  const set = (patch: Timing) => onChange({ ...settings, timing: { ...settings.timing, [stage]: { ...timing, ...patch } } });
  // PASA looks at the end of an LT or MT step, so it has an interval of its own only without them.
  const after = stage === 'PASA' ? (['LT', 'MT'] as const).filter((s) => wayOf(settings.stages, s) !== 'off') : [];
  const solved = wayOf(settings.stages, stage) === 'optimise';
  const said = (key: keyof Timing, about: string) => (solved && SOLVED[stage]?.[key]) || about;
  // An optimised PASA takes a whole year at its begin, and an optimised LT looks to the last year of its own settings.
  const wholeYear = solved && stage === 'PASA';
  const field = (key: keyof Timing, label: string, about: string) => (
    <tr>
      <td>{label}</td>
      <td><NumberField label={`${stage}: ${label}`} step={key === 'hours' ? 'any' : '1'} value={timing[key]} onChange={(v) => set({ [key]: v })} /></td>
      <td>{key === 'hours' ? 'hours' : UNIT[stage]}</td>
      <td className="msim-note">{about}</td>
    </tr>
  );
  return (
    <>
      {wholeYear && <p className="msim-note">PASA places the maintenance of a whole year when the year begins.{after.length > 0 ? ' It checks again after each decision of MT, if MT runs.' : ''}</p>}
      {!wholeYear && after.length > 0 && <p className="msim-note">PASA checks after each decision of {after.join(' and ')}, so how often and how far it looks is stated there.</p>}
      <table className="msim-table msim-table--narrow">
        <tbody>
          {!wholeYear && after.length === 0 && field('every', 'Decides every', said('every', EVERY[stage]))}
          {!wholeYear && after.length === 0 && !(solved && stage === 'LT') && field('ahead', 'Looks further ahead', `${said('ahead', AHEAD[stage])} Blank: no further.`)}
          {field('hours', 'Time step', `${said('hours', HOURS[stage])} ${stage === 'PASA' ? '' : 'Blank: the snapshots of the project. '}Longer steps take the mean, so energy stays and peaks get lower.`)}
        </tbody>
      </table>
      {stage === 'LT' && (timing.every ?? 1) > 1 && <RunYears every={timing.every ?? 1} years={settings.years ?? []} onChange={(years) => onChange({ ...settings, years: years.length ? years : undefined })} />}
    </>
  );
}

/** Which of the years between two LT decisions the later stages run, and how many years each stands for. */
function RunYears({ every, years, onChange }: { every: number; years: RunYear[]; onChange: (years: RunYear[]) => void }) {
  const set = (i: number, patch: RunYear) => onChange(years.map((y, k) => (k === i ? { ...y, ...patch } : y)));
  const stand = years.reduce((sum, y) => sum + (y.standsFor ?? 0), 0);
  return (
    <>
      <h5 className="msim-sub">Years between two decisions</h5>
      <p className="msim-note">
        {years.length === 0
          ? `Every one of the ${every} years is run. Add rows to run only some of them.`
          : `Year 1 is the year LT decides in. Each year stands for itself and those after it; together they stand for ${stand} of ${every} years. A year that is not run takes the payments of the one that stands for it.`}
      </p>
      {years.length > 0 && (
        <table className="msim-table msim-table--narrow">
          <thead><tr><th>Year that is run</th><th>Stands for (years)</th><th /></tr></thead>
          <tbody>
            {years.map((y, i) => (
              <tr key={i}>
                <td><NumberField label={`Run year ${i + 1}: year`} value={y.year} onChange={(year) => set(i, { year })} /></td>
                <td><NumberField label={`Run year ${i + 1}: stands for`} value={y.standsFor} onChange={(standsFor) => set(i, { standsFor })} /></td>
                <td><button type="button" className="ghost-button sm" onClick={() => onChange(years.filter((_, k) => k !== i))}>Remove</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <button type="button" className="ghost-button sm" onClick={() => onChange([...years, {}])}>Add year</button>
    </>
  );
}
