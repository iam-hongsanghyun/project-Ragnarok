/** What the CLIMADA worker reads besides the scenario and the years: `Portfolio.scenario.hazard`. An empty field leaves it to the worker. */
import React, { useEffect, useState } from 'react';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { HazardOptions } from 'results/analysis/climate_risk/logic/configViews';

interface Props {
  options: HazardOptions | null | undefined;
  onChange: (next: HazardOptions) => void;
}

/** "10, 50, 200" -> [10, 50, 200]; an empty text is null, a part that is no number above 0 makes the text invalid (undefined). */
export function parsePeriods(text: string): number[] | null | undefined {
  const parts = text.split(/[\s,;]+/).filter(Boolean);
  if (parts.length === 0) return null;
  const years = parts.map(Number);
  return years.every((y) => Number.isFinite(y) && y > 0) ? years : undefined;
}

export function HazardOptionsCard({ options, onChange }: Props) {
  const o = options ?? {};
  const set = (patch: Partial<HazardOptions>) => onChange({ ...o, ...patch });
  const saved = (o.returnPeriods ?? []).join(', ');
  const [periods, setPeriods] = useState(saved);
  useEffect(() => { setPeriods((typed) => (parsePeriods(typed)?.join(', ') === saved ? typed : saved)); }, [saved]);
  const invalid = parsePeriods(periods) === undefined;

  const choice = (label: string, key: 'tcFutureMethod' | 'rfScenario' | 'rfYearRange' | 'windstormImpf', none: string, items: [string, string][]) => (
    <div className="sg-setting-row" key={key}>
      <label className="sg-setting-label">{label}</label>
      <select aria-label={label} value={o[key] ?? ''} onChange={(e) => set({ [key]: e.target.value || null })}>
        <option value="">{none}</option>
        {items.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
    </div>
  );
  const number = (label: string, key: keyof HazardOptions, whenEmpty: number | undefined, extra: { scale?: number; integer?: boolean; min?: number } = {}) => (
    <div className="sg-setting-row" key={key}>
      <label className="sg-setting-label">{label}</label>
      <NumberDraftInput
        className="sg-number-input"
        aria-label={label}
        value={o[key] as number | null | undefined}
        whenEmpty={whenEmpty}
        onCommit={(v) => set({ [key]: v })}
        {...extra}
      />
    </div>
  );

  return (
    <div className="chart-card" style={{ marginBottom: 16 }}>
      <h3>Hazard data and method</h3>
      <p className="sg-setting-hint">
        The hazard sets are published for a few years and scenarios only. Left to the worker, the nearest set is used, and the result says which.
      </p>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Return periods (years)</label>
        <input
          aria-label="Return periods (years)"
          value={periods}
          placeholder="10, 25, 50, 100, 250"
          onChange={(e) => {
            setPeriods(e.target.value);
            const years = parsePeriods(e.target.value);
            if (years !== undefined) set({ returnPeriods: years });
          }}
        />
        {invalid && <p className="sg-error-text">Numbers above 0, separated by commas. The last valid list is still in use.</p>}
      </div>
      {choice('Future tropical cyclones', 'tcFutureMethod', 'Published future sets', [['knutson', 'Present cyclones scaled (Knutson / Jewson)']])}
      <div className="sg-setting-row">
        <label className="sg-setting-label">Year of the cyclone set</label>
        <select aria-label="Year of the cyclone set" value={o.tcRefYear ?? ''} onChange={(e) => set({ tcRefYear: e.target.value ? Number(e.target.value) : null })}>
          <option value="">Nearest to the horizon</option>
          {[2040, 2060, 2080].map((y) => <option key={y} value={y}>{y}</option>)}
        </select>
      </div>
      {choice('River-flood scenario', 'rfScenario', 'By the climate scenario (RCP 4.5 uses 6.0)', [['rcp26', 'RCP 2.6'], ['rcp60', 'RCP 6.0'], ['rcp85', 'RCP 8.5']])}
      {choice('River-flood years', 'rfYearRange', 'By the horizon', ['2010_2030', '2030_2050', '2050_2070', '2070_2090'].map((r): [string, string] => [r, r.replace('_', '-')]))}
      {choice('Windstorm damage function', 'windstormImpf', 'Choose…', [['schwierz', 'Schwierz et al.'], ['welker', 'Welker et al.']])}
      <div className="sg-setting-row">
        <label className="sg-setting-label">Windstorm climate model</label>
        <input aria-label="Windstorm climate model" value={o.windstormGcm ?? ''} placeholder="needed when several are published" onChange={(e) => set({ windstormGcm: e.target.value || null })} />
      </div>
      {number('Sea-level rise added to a surge (m)', 'seaLevelRiseM', 0)}
      {number('Distance between points of a line (degrees)', 'lineResolutionDeg', 0.02)}
      {number('Most points of one line', 'linePoints', 64, { integer: true, min: 1 })}
      {number('Uncertainty of the asset value (± %)', 'exposureRange', undefined, { scale: 100 })}
      {number('Uncertainty of the damage curve (± %)', 'vulnerabilityRange', undefined, { scale: 100 })}
      {number('Uncertainty of the event frequency (± %)', 'frequencyRange', undefined, { scale: 100 })}
      {number('Samples of the uncertainty run', 'nSamples', 50, { integer: true, min: 2 })}
      {number('Calibration: highest half-damage wind speed tried (m/s)', 'calibrationMaxVHalf', 200, { min: 26 })}
    </div>
  );
}
