/**
 * EV fleets section: electric vehicles at a fixed bus as energy storage, one-way smart charging or vehicle-to-grid.
 *
 * A fleet is written into the workbook as one PyPSA storage unit, like a BESS (chargers as p_nom, the plugged-in share
 * as the charge / discharge limits, driving as a negative inflow), so the optimisation decides when it charges and,
 * with V2G, when it sells. This section edits the fleet list (kept in the project as `ui:ev-fleet:config`), previews the rows
 * (`POST /api/ev-fleet/preview`) and only Apply writes them (`POST /api/ev-fleet/apply`). The server computes every
 * row; an optional field left blank has no effect (efficiency 1, no V2G, no degradation cost, always plugged in).
 */
import React, { useState } from 'react';
import type { EvFleetConfig, EvFleetSpec, WorkbookModel } from 'app/types';
import { applyEvFleets, previewEvFleets, type EvFleetPreview } from 'component/demand/ev/api';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { SectionTab, SectionTabs } from 'app/components/primitives';

export interface EvFleetsSectionProps {
  model: WorkbookModel;
  /** Push the working model to the session / pull it back: the rows are read from and written to the session workbook. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

export const EV_FLEET_CONFIG_KEY = 'ui:ev-fleet:config';

type NumberField = Exclude<keyof EvFleetSpec, 'name' | 'bus' | 'cyclic' | 'availability' | 'driving'>;

type FleetGroup = 'use' | 'grid' | 'battery';

const FIELDS: { key: NumberField; group: FleetGroup; label: string; hint: string; required?: boolean; blank?: string; step: number }[] = [
  { key: 'vehicles', group: 'use', label: 'Vehicles', hint: 'Number of vehicles in the fleet.', required: true, step: 1000 },
  { key: 'batteryKWh', group: 'use', label: 'Battery (kWh per vehicle)', hint: 'Fleet battery = vehicles x this.', required: true, step: 5 },
  { key: 'chargerKW', group: 'use', label: 'Charger (kW per vehicle)', hint: 'Rating at the grid side.', required: true, step: 1 },
  { key: 'dailyKWh', group: 'use', label: 'Driving (kWh per vehicle per day)', hint: 'Energy driving takes out of the battery each day.', required: true, step: 1 },
  { key: 'v2gShare', group: 'grid', label: 'V2G share (0-1)', hint: 'Share of chargers that can discharge to the grid: 0 = one-way smart charging, 1 = every charger two-way.', blank: '0', step: 0.1 },
  { key: 'degradationCost', group: 'grid', label: 'Degradation cost (per MWh)', hint: 'Cost per MWh V2G delivers to the grid.', blank: '0', step: 5 },
  { key: 'chargeEfficiency', group: 'battery', label: 'Charge efficiency (0-1)', hint: 'Grid to battery. Blank = no loss.', blank: '1', step: 0.01 },
  { key: 'dischargeEfficiency', group: 'battery', label: 'Discharge efficiency (0-1)', hint: 'Battery to grid. Blank = no loss.', blank: '1', step: 0.01 },
  { key: 'initialSoc', group: 'battery', label: 'Initial state of charge (0-1)', hint: 'Before the first snapshot. Required when the battery is not cyclic; a cyclic one does not use it.', step: 0.05 },
];

const cell = (v: unknown): string => (typeof v === 'number' ? String(Math.round(v * 1000) / 1000) : String(v ?? ''));
const countNames = (by: Record<string, unknown[]>): number => Object.values(by).reduce((n, names) => n + names.length, 0);

/** 24 (hour of day) or 168 (hour of the week from Monday 00:00) comma- or space-separated numbers, or undefined when blank. */
export function parseProfile(text: string): number[] | undefined | null {
  const parts = text.split(/[\s,;]+/).filter(Boolean);
  if (parts.length === 0) return undefined;
  const values = parts.map(Number);
  return (values.length === 24 || values.length === 168) && values.every(Number.isFinite) ? values : null;
}

function FleetEditor({ fleet, buses, onChange, onRemove }: {
  fleet: EvFleetSpec;
  buses: string[];
  onChange: (next: EvFleetSpec) => void;
  onRemove: () => void;
}) {
  const [profileError, setProfileError] = useState<string | null>(null);
  const setNumber = (key: NumberField, raw: string) => {
    const next: EvFleetSpec = { ...fleet };
    if (raw.trim() === '') delete next[key];
    else if (Number.isFinite(Number(raw))) next[key] = Number(raw);
    onChange(next);
  };
  const setProfile = (key: 'availability' | 'driving', raw: string) => {
    const parsed = parseProfile(raw);
    if (parsed === null) { setProfileError(`${key}: enter 24 numbers, one per hour of day, or 168, one per hour of the week from Monday 00:00.`); return; }
    setProfileError(null);
    const next: EvFleetSpec = { ...fleet };
    if (parsed === undefined) delete next[key]; else next[key] = parsed;
    onChange(next);
  };
  const needed: Record<string, boolean> = { initialSoc: fleet.cyclic === false, driving: (fleet.dailyKWh ?? 0) > 0 };
  const numbers = (group: FleetGroup) => FIELDS.filter((f) => f.group === group).map((f) => (
    <div className="sg-setting-row" key={f.key}>
      <label className="sg-setting-label">{f.label}{f.required || needed[f.key] ? ' *' : ''}</label>
      <input
        type="number" min={0} step={f.step} className="sg-num-input" aria-label={f.label} aria-required={f.required || needed[f.key] || undefined}
        value={fleet[f.key] ?? ''} placeholder={f.blank}
        onChange={(e) => setNumber(f.key, e.target.value)}
      />
      <p className="sg-setting-hint">{f.hint}</p>
    </div>
  ));
  const profile = (key: 'availability' | 'driving') => (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{key === 'availability' ? 'Plugged-in share by hour' : 'Driving share by hour'}{needed[key] ? ' *' : ''}</label>
      <input
        key={(fleet[key] ?? []).join()} className="sg-text-input" aria-label={key} aria-required={needed[key] || undefined} defaultValue={(fleet[key] ?? []).join(', ')}
        placeholder={key === 'availability' ? 'always plugged in' : '24 values, hour 0 to 23'}
        onBlur={(e) => setProfile(key, e.target.value)}
      />
      <p className="sg-setting-hint">
        {key === 'availability' ? '24 values from 0 to 1 (hour 0 to 23): the share of the fleet at a charger. Blank = always plugged in.' : '24 values (hour 0 to 23): how a day\'s driving energy is spread; scaled to sum 1.'} Or 168 values, by hour of the week from Monday 00:00.
      </p>
      {profileError?.startsWith(`${key}:`) && <p className="sg-setting-hint" role="alert">{profileError}</p>}
    </div>
  );
  return (
    <div className="ev-fleet-editor" data-fleet={fleet.name}>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Fleet name</label>
        <input className="sg-text-input" value={fleet.name} onChange={(e) => onChange({ ...fleet, name: e.target.value })} aria-label="Fleet name" />
        <button type="button" className="tb-btn tb-btn--muted" onClick={onRemove}>Remove fleet</button>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Grid bus</label>
        <select className="sg-select" value={fleet.bus} onChange={(e) => onChange({ ...fleet, bus: e.target.value })} aria-label="Grid bus" aria-required>
          {!buses.includes(fleet.bus) && <option value={fleet.bus}>{fleet.bus || 'Pick a bus'}</option>}
          {buses.map((b) => <option key={b} value={b}>{b}</option>)}
        </select>
        <p className="sg-setting-hint">The bus the fleet charges from and discharges to.</p>
      </div>
      <SectionTabs id="evFleet" label={`Fleet ${fleet.name}`}>
        <SectionTab id="use" label="Vehicles and driving">
          {numbers('use')}
          {profile('driving')}
        </SectionTab>
        <SectionTab id="grid" label="Grid connection">
          {numbers('grid')}
          {profile('availability')}
        </SectionTab>
        <SectionTab id="battery" label="Battery" problem={fleet.cyclic === undefined && 'Choose whether the battery ends where it started.'}>
          <div className="sg-setting-row">
            <label className="sg-setting-label">Battery over the horizon *</label>
            <div className="sg-btn-row">
              <button type="button" className={`tb-btn sg-solver-btn${fleet.cyclic === true ? '' : ' tb-btn--muted'}`} onClick={() => onChange({ ...fleet, cyclic: true })}>Cyclic</button>
              <button type="button" className={`tb-btn sg-solver-btn${fleet.cyclic === false ? '' : ' tb-btn--muted'}`} onClick={() => onChange({ ...fleet, cyclic: false })}>Not cyclic</button>
            </div>
            <p className="sg-setting-hint">Cyclic: the battery ends where it started. A rolling-horizon run needs Not cyclic.</p>
          </div>
          {numbers('battery')}
        </SectionTab>
      </SectionTabs>
      <div className="sg-setting-divider" />
    </div>
  );
}

export function EvFleetsSection({ model, onSessionSync, onSessionReload }: EvFleetsSectionProps) {
  const [config, setConfig] = usePersistedState<EvFleetConfig>(EV_FLEET_CONFIG_KEY, { fleets: [] });
  const [preview, setPreview] = useState<EvFleetPreview | null>(null);
  const [previewOf, setPreviewOf] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fleets = config.fleets ?? [];
  const buses = ((model.buses ?? []) as Array<{ name?: unknown }>).map((r) => String(r.name ?? '')).filter(Boolean);
  const configKey = JSON.stringify(config);
  // A preview of an older config is stale: Apply stays off until the current config is previewed.
  const current = preview !== null && previewOf === configKey;
  const nothing = current && preview !== null && preview.sheets.length === 0;

  const setFleet = (i: number, next: EvFleetSpec) => setConfig({ fleets: fleets.map((f, k) => (k === i ? next : f)) });
  const addFleet = () => {
    const taken = new Set(fleets.map((f) => f.name));
    let n = fleets.length + 1;
    while (taken.has(`fleet${n}`)) n += 1;
    setConfig({ fleets: [...fleets, { name: `fleet${n}`, bus: '' }] });
  };

  const run = async (apply: boolean) => {
    setBusy(true);
    setError(null);
    try {
      await onSessionSync?.();
      if (apply) {
        const out = await applyEvFleets(config);
        await onSessionReload?.();
        setPreview(null);
        setMessage(`Written to ${out.sheetsWritten.join(', ') || 'no sheet'}. ${out.notes.join(' ')}`);
      } else {
        setPreview(await previewEvFleets(config));
        setPreviewOf(configKey);
        setMessage(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'EV fleets failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="constraints-workspace-section" data-tour="ev-fleets">
      <header className="constraints-workspace-section-header">
        <h3>EV fleets</h3>
        <p>
          Electric vehicles at a fixed bus as <strong>energy storage</strong>, like a BESS: <strong>one-way smart
          charging</strong> (V2G share 0) or <strong>vehicle-to-grid</strong>. The optimisation charges each fleet when
          power is cheap and, with V2G, sells from it when power is dear, while always covering the energy driving takes
          out. Each fleet is one storage unit (ev_&lt;name&gt;, carrier EV) in the workbook; fields marked * are required,
          the others have no effect while they are blank.
        </p>
      </header>

      <SectionTabs id="evFleets" label="EV fleets">
        <SectionTab id="fleets" label="Fleets">
          {fleets.length === 0 && <p className="sg-setting-hint">No fleet yet. Add one, then preview and apply.</p>}
          {fleets.map((fleet, i) => (
            <FleetEditor
              key={i} fleet={fleet} buses={buses}
              onChange={(next) => setFleet(i, next)}
              onRemove={() => setConfig({ fleets: fleets.filter((_, k) => k !== i) })}
            />
          ))}
          <div className="forge-actions">
            <button type="button" className="tb-btn" onClick={addFleet}>Add fleet</button>
          </div>
        </SectionTab>
        <SectionTab id="rows" label="Workbook rows">
          <header className="constraints-workspace-section-header">
            <h3>Workbook rows</h3>
            <p>
              The run builds the fleets from the ev_* storage units in the workbook. Preview shows what the fleets would write;
              Apply writes them (the module's previous rows are replaced; with no fleet, they are removed).
            </p>
          </header>
          <div className="forge-actions">
            <button type="button" className="tb-btn" disabled={busy} onClick={() => void run(false)}>Preview rows</button>
            <button type="button" className="run-button" disabled={busy || !current || nothing} onClick={() => void run(true)}>Apply rows</button>
          </div>
          {error && <p className="sg-setting-hint" role="alert">{error}</p>}
          {message && <p className="sg-setting-hint" role="status">{message}</p>}
          {preview && !current && <p className="sg-setting-hint" data-unfinished>The fleets changed since this preview; preview again to apply.</p>}
          {preview && (
            <>
              {preview.notes.map((n) => <p key={n} className="sg-setting-hint">{n}</p>)}
              {nothing && <p className="sg-setting-hint">The workbook already holds exactly these rows; nothing to write.</p>}
              {preview.fleets.length > 0 && (
                <table className="sg-table">
                  <thead><tr><th>Fleet</th><th>Bus</th><th>Battery MWh</th><th>Chargers MW</th><th>V2G MW</th><th>Driving MWh/day</th></tr></thead>
                  <tbody>
                    {preview.fleets.map((f) => (
                      <tr key={f.name}><td>{f.name}</td><td>{f.bus}</td><td>{cell(f.batteryMWh)}</td><td>{cell(f.chargeMW)}</td><td>{cell(f.v2gMW)}</td><td>{cell(f.dailyDrivingMWh)}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
              {Object.entries(preview.rows).filter(([, rows]) => rows.length > 0).map(([sheet, rows]) => {
                const columns = Array.from(new Set(rows.flatMap((r) => Object.keys(r))));
                return (
                  <div key={sheet}>
                    <p className="sg-setting-hint">{sheet}: {rows.length} row(s)</p>
                    <div className="rows-scroll"><table className="sg-table">
                      <thead><tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                      <tbody>
                        {rows.map((r, k) => <tr key={k}>{columns.map((c) => <td key={c}>{cell(r[c])}</td>)}</tr>)}
                      </tbody>
                    </table></div>
                  </div>
                );
              })}
              {Object.entries(preview.series).map(([sheet, columns]) => (
                <p key={sheet} className="sg-setting-hint">{sheet}: column(s) {columns.join(', ')}</p>
              ))}
              {Object.entries(preview.removed).filter(([, names]) => names.length > 0).map(([sheet, names]) => (
                <p key={sheet} className="sg-setting-hint">Remove from {sheet}: {names.join(', ')}</p>
              ))}
              {countNames(preview.existing) > 0 && (
                <p className="sg-setting-hint">The workbook already holds {countNames(preview.existing)} ev_* row(s) and column(s); Apply replaces them.</p>
              )}
            </>
          )}
        </SectionTab>
      </SectionTabs>
    </section>
  );
}
