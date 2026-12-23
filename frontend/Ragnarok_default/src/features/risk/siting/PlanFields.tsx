/** The questions of a plan, in the order a user answers them. Nothing is filled in for the user; what is still needed is listed by the preview. */
import React, { useMemo, useState } from 'react';
import { SearchableMultiSelect } from 'shared/components/SearchableMultiSelect';
import { usePersistedState } from 'shared/hooks/usePersistedState';
import type { GridRow, WorkbookModel } from 'lib/types';
import { stringValue } from 'lib/utils/helpers';
import type { Potential } from './api';
import { ACCEPT, change, type Plan, type Raster, TERMS, type Terms, type Way, withNumber, yearsOf } from './logic/plan';

interface Props {
  potential: Potential;
  plan: Plan;
  onPlan: (plan: Plan) => void;
  model: WorkbookModel;
  carriers: string[];
  currency: string;
  projectDiscountRate?: number;
  busy: string;
  onFiles: (files: File[]) => void;
  onAvailability: (file: File, layout: string, timezone: string) => void;
  onForget: (kind: 'availability' | 'weather') => void;
  onWeather: () => void;
}

const COLUMNS: Array<[key: string, label: string]> = [
  ['carrier', 'Carrier'], ['mw', 'Greatest capacity (MW)'], ['name', 'Name'], ['lat', 'Latitude'], ['lon', 'Longitude'], ['availability', 'Mean availability (0-1)'],
  ['class', 'Class'], ['cost', 'Overnight cost (/MW)'], ['built', 'Already built (MW)'], ['region', 'Region'],
];

/** A number that can be blank. */
export function Num({ value, onChange, label, placeholder = '', step = 'any' }: { value: number | null | undefined; onChange: (v: number | null) => void; label: string; placeholder?: string; step?: string }) {
  return (
    <input className="scr-input siting-num" type="number" step={step} aria-label={label} placeholder={placeholder} value={value ?? ''}
      onChange={(e) => onChange(e.target.value === '' || Number.isNaN(Number(e.target.value)) ? null : Number(e.target.value))} />
  );
}

function Choice<T extends string>({ value, options, onChange, label }: { value: T; options: Array<[T, string]>; onChange: (v: T) => void; label: string }) {
  return (
    <select className="scr-input" aria-label={label} value={value} onChange={(e) => onChange(e.target.value as T)}>
      {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
    </select>
  );
}

function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="siting-line"><span className="scr-label">{label}</span>{children}</div>;
}

function Step({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="scr-card"><h3>{title}</h3>{children}</section>;
}

const valuesOf = (rows: GridRow[], column: string) => Array.from(new Set(rows.map((r) => stringValue(r[column])).filter(Boolean))).sort();

/** Bands to choose from; one band needs no choice. */
function Band({ label, bands, value, onChange }: { label: string; bands: string[]; value: number | null; onChange: (v: number | null) => void }) {
  if (bands.length < 2) return null;
  return (
    <Line label={label}>
      <Choice label={label} value={value === null ? '' : String(value)} options={[['', 'Choose'], ...bands.map((b, i): [string, string] => [String(i + 1), `${i + 1}: ${b}`])]} onChange={(v) => onChange(v ? Number(v) : null)} />
    </Line>
  );
}

function RasterFields({ info, layer, raster, onRaster, busy, onFiles }: {
  info: NonNullable<Potential['raster']>; layer: string; raster: Raster; onRaster: (fields: Partial<Raster>) => void; busy: string; onFiles: (files: File[]) => void;
}) {
  const second = raster.secondLayer ? info.others.find((o) => o.name === raster.secondLayer)?.bands ?? [] : info.bands;
  return (
    <>
      <p className="scr-hint">{info.width.toLocaleString('en-US')} x {info.height.toLocaleString('en-US')} cells. A raster is shared by nearest bus.</p>
      <Band label="Band with the potential" bands={info.bands} value={raster.band} onChange={(band) => onRaster({ band })} />
      <Line label="A cell holds">
        <Choice label="A cell holds" value={raster.holds} options={[['', 'Choose'], ['mw', 'MW'], ['mw_per_km2', 'MW per km2'], ['share', 'usable share of its surface (0-1)'], ['percent', 'usable share of its surface (%)']]} onChange={(holds) => onRaster({ holds })} />
      </Line>
      {(raster.holds === 'share' || raster.holds === 'percent') && <Line label="MW per km2 of usable surface"><Num label="MW per km2" value={raster.mwPerKm2} onChange={(mwPerKm2) => onRaster({ mwPerKm2 })} /></Line>}
      <Line label="Empty value, if the file does not say it"><Num label="Empty value" placeholder="none" value={raster.nodata} onChange={(nodata) => onRaster({ nodata })} /></Line>
      <Line label="A second raster holds">
        <Choice label="A second raster holds" value={raster.second} options={[['', 'Nothing'], ['availability', 'mean availability (0-1)'], ['availability_percent', 'mean availability (%)'], ['class', 'class']]} onChange={(next) => onRaster({ second: next })} />
      </Line>
      {raster.second && (
        <>
          <Line label="Second raster">
            <Choice label="Second raster" value={raster.secondLayer} options={[['', 'the same file'], ...info.others.filter((o) => o.name !== layer).map((o): [string, string] => [o.name, o.name])]} onChange={(secondLayer) => onRaster({ secondLayer, secondBand: null })} />
          </Line>
          <Band label="Band of the second raster" bands={second} value={raster.secondBand} onChange={(secondBand) => onRaster({ secondBand })} />
          <label className="tb-btn siting-file">{busy === 'files' ? 'Reading...' : 'Add a raster file'}
            <input type="file" accept={ACCEPT} multiple hidden onChange={(e) => { const f = Array.from(e.target.files ?? []); e.target.value = ''; if (f.length) onFiles(f); }} />
          </label>
        </>
      )}
    </>
  );
}

export function PlanFields({ potential, plan, onPlan, model, carriers, currency, projectDiscountRate, busy, onFiles, onAvailability, onForget, onWeather }: Props) {
  const [layout, setLayout] = usePersistedState('ui:siting:series-layout', 'wide');
  const [timezone, setTimezone] = usePersistedState('ui:siting:series-timezone', 'UTC');
  const [years, setYears] = useState(plan.entry.years.join(', '));
  const buses = model.buses ?? [];
  const busColumns = useMemo(() => Array.from(new Set(buses.flatMap((b) => Object.keys(b)))).sort(), [buses]);
  const set = <K extends keyof Plan>(section: K, fields: Partial<Plan[K]>) => onPlan(change(plan, section, fields));
  const { mapping, raster, sharing, cut, availability, weather, standing, entry } = plan;
  const way = entry.way;
  const terms = way ? TERMS[way] : [];
  const setTerm = (carrier: string, key: keyof Terms, value: number | string | null) =>
    set('entry', { terms: { ...entry.terms, [carrier]: { ...entry.terms[carrier], [key]: value } } });
  const perCarrier = (row: (carrier: string) => React.ReactNode) => (carriers.length ? carriers.map(row) : <p className="scr-hint">The carriers show here once the columns are set.</p>);

  return (
    <>
      <Step title={potential.kind === 'raster' ? '1. What the raster holds' : '1. Columns of the file'}>
        {potential.layers.length > 1 && (
          <Line label="Layer">
            <Choice label="Layer" value={mapping.layer} options={[['', 'Choose'], ...potential.layers.map((l): [string, string] => [l, l])]} onChange={(layer) => set('mapping', { layer })} />
          </Line>
        )}
        {potential.kind !== 'points' && (
          <Line label="Coordinate system, if the file has none">
            <input className="scr-input siting-num" aria-label="Coordinate system" placeholder={potential.crs || 'EPSG:5179'} value={mapping.crs} onChange={(e) => set('mapping', { crs: e.target.value.trim() })} />
          </Line>
        )}
        {potential.raster && <RasterFields info={potential.raster} layer={mapping.layer} raster={raster} onRaster={(fields) => set('raster', fields)} busy={busy} onFiles={onFiles} />}
        {potential.kind !== 'raster' && COLUMNS.filter(([key]) => potential.kind === 'points' || (key !== 'lat' && key !== 'lon')).map(([key, label]) => (
          <Line key={key} label={label}>
            <Choice label={label} value={mapping[key] ?? ''} options={[['', key === 'carrier' ? 'One for all' : 'No column'], ...potential.columns.map((c): [string, string] => [c, c])]}
              onChange={(column) => set('mapping', { [key]: column })} />
          </Line>
        ))}
        {!mapping.carrier && (
          <Line label="Carrier of the whole file">
            <input className="scr-input siting-num" aria-label="Carrier of the whole file" value={mapping.carrierValue} onChange={(e) => set('mapping', { carrierValue: e.target.value })} />
          </Line>
        )}
      </Step>

      <Step title="2. Hourly availability">
        {potential.availability ? (
          <p className="scr-hint">
            {potential.availability.filename}: {potential.availability.series} series, {potential.availability.steps.toLocaleString('en-US')} steps from {potential.availability.start}.{' '}
            {potential.availability.notes.join(' ')} <button className="tb-btn tb-btn--muted" onClick={() => onForget('availability')}>Remove</button>
          </p>
        ) : (
          <>
            <p className="scr-hint">A CSV or XLSX with a time column and one column for each place (0-1), named as the place{potential.kind === 'raster' ? ' (for a raster: as the bus)' : ''}.</p>
            <Line label="Layout"><Choice label="Layout of the series" value={layout} options={[['wide', 'One column a place'], ['long', 'site, timestamp, value']]} onChange={setLayout} /></Line>
            <Line label="Time zone of the file"><input className="scr-input siting-num" aria-label="Time zone of the series" value={timezone} onChange={(e) => setTimezone(e.target.value.trim())} /></Line>
            <label className="tb-btn siting-file">Upload series
              <input type="file" accept=".csv,.xlsx" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) onAvailability(f, layout, timezone); }} />
            </label>
          </>
        )}
        <Line label="Hours the model's clock is ahead of UTC"><Num label="Hours ahead of UTC" value={availability.utcOffset} onChange={(utcOffset) => set('availability', { utcOffset })} /></Line>
        <Line label="Places without a series">
          <Choice label="Places without a series" value={availability.missing} options={[['', 'Not stated'], ['leave_out', 'Leave them out'], ['flat', 'Same value all year']]} onChange={(missing) => set('availability', { missing })} />
        </Line>
        {availability.missing === 'flat' && perCarrier((c) => (
          <Line key={c} label={`${c} (0-1)`}><Num label={`Flat availability of ${c}`} value={availability.flat[c]} onChange={(v) => set('availability', { flat: withNumber(availability.flat, c, v) })} /></Line>
        ))}
        <details>
          <summary className="scr-label">Fill places without a series from the weather</summary>
          <div className="scr-field siting-inner">
            <Line label="Source">
              <Choice label="Weather source" value={weather.source} options={[['', 'Choose'], ['open-meteo', 'Open-Meteo (ERA5)'], ['pvgis', 'PVGIS (EU JRC)'], ['nasa-power', 'NASA POWER (MERRA-2)']]} onChange={(source) => set('weather', { source })} />
            </Line>
            <Line label="From"><input className="scr-input siting-num" type="date" aria-label="Weather from" value={weather.dateFrom} onChange={(e) => set('weather', { dateFrom: e.target.value })} /></Line>
            <Line label="To"><input className="scr-input siting-num" type="date" aria-label="Weather to" value={weather.dateTo} onChange={(e) => set('weather', { dateTo: e.target.value })} /></Line>
            {perCarrier((c) => (
              <Line key={c} label={`${c} is`}>
                <Choice label={`Conversion of ${c}`} value={weather.kinds[c] ?? ''} options={[['', 'Choose'], ['solar', 'solar'], ['wind', 'wind']]} onChange={(kind) => set('weather', { kinds: { ...weather.kinds, [c]: kind } })} />
              </Line>
            ))}
            <Line label="Performance ratio of solar"><Num label="Performance ratio" value={weather.performanceRatio} onChange={(performanceRatio) => set('weather', { performanceRatio })} /></Line>
            <Line label="Grid points instead of every place"><Num label="Grid points" step="1" value={weather.gridPoints} onChange={(gridPoints) => set('weather', { gridPoints })} /></Line>
            <button className="tb-btn" disabled={busy !== ''} onClick={onWeather}>{busy === 'weather' ? 'Getting the weather...' : 'Get the weather'}</button>
          </div>
        </details>
        {potential.weather && (
          <p className="scr-hint">
            From the weather: {potential.weather.filled.join(', ')}. {potential.weather.notes.join(' ')} <button className="tb-btn tb-btn--muted" onClick={() => onForget('weather')}>Remove</button>
          </p>
        )}
      </Step>

      <Step title="3. Share among the buses">
        <Line label="Way">
          <Choice label="Way of sharing" value={sharing.method} options={[['', 'Choose'], ['nearest', 'Nearest bus'], ['region', 'Buses of the same region']]} onChange={(method) => set('sharing', { method })} />
        </Line>
        {sharing.method === 'region' && (
          <>
            <Line label="Region in the sheet buses">
              <Choice label="Region column of the buses" value={sharing.regionColumn} options={[['', 'Choose'], ...busColumns.map((c): [string, string] => [c, c])]} onChange={(regionColumn) => set('sharing', { regionColumn })} />
            </Line>
            <Line label="Inside a region">
              <Choice label="Inside a region" value={sharing.within} options={[['', 'Choose'], ['nearest', 'Nearest bus'], ['equal', 'Equally'], ['load', 'By mean load']]} onChange={(within) => set('sharing', { within })} />
            </Line>
          </>
        )}
        <Line label="Greatest distance (km)"><Num label="Greatest distance (km)" value={sharing.maxDistanceKm} placeholder="none" onChange={(maxDistanceKm) => set('sharing', { maxDistanceKm })} /></Line>
        <details>
          <summary className="scr-label">Which buses take part</summary>
          <div className="scr-field siting-inner">
            <Line label="Voltage from (kV)"><Num label="Voltage from (kV)" value={plan.buses.minKv} onChange={(minKv) => set('buses', { minKv })} /></Line>
            <Line label="Voltage to (kV)"><Num label="Voltage to (kV)" value={plan.buses.maxKv} onChange={(maxKv) => set('buses', { maxKv })} /></Line>
            <span className="scr-label">Carrier of the bus</span>
            <SearchableMultiSelect values={plan.buses.carriers} options={valuesOf(buses, 'carrier')} onChange={(list) => set('buses', { carriers: list })} />
            <span className="scr-label">Only these buses</span>
            <SearchableMultiSelect values={plan.buses.names} options={valuesOf(buses, 'name')} onChange={(names) => set('buses', { names })} />
          </div>
        </details>
      </Step>

      <Step title="4. Cut into plants">
        <p className="scr-hint">Greatest size of one plant. Blank = one plant for each bus. The best availability fills the first plants.</p>
        {perCarrier((c) => (
          <Line key={c} label={`${c} (MW)`}><Num label={`Plant size of ${c} (MW)`} value={cut.sizeMw[c]} placeholder="none" onChange={(v) => set('cut', { sizeMw: withNumber(cut.sizeMw, c, v) })} /></Line>
        ))}
        {(mapping.class || raster.second === 'class') && (
          <Line label="Best class, where the availability is the same">
            <Choice label="Best class" value={cut.bestClass} options={[['', 'Not stated'], ['lowest', 'the lowest'], ['highest', 'the highest']]} onChange={(bestClass) => set('cut', { bestClass })} />
          </Line>
        )}
        <label className="scr-label"><input type="checkbox" checked={cut.byClass} onChange={(e) => set('cut', { byClass: e.target.checked })} /> One class to a plant</label>
        <label className="scr-label"><input type="checkbox" checked={cut.wholeUnits} onChange={(e) => set('cut', { wholeUnits: e.target.checked })} /> Expansion builds whole plants only (integer run)</label>
      </Step>

      <Step title="5. Capacity that stands">
        <Line label="The MW of the file">
          <Choice label="What stands" value={standing.mode} options={[['', 'Not stated'], ['none', 'can all still be built'], ['column', 'include the built column'], ['model', 'include the plants in the model']]} onChange={(mode) => set('standing', { mode })} />
        </Line>
        {standing.mode === 'model' && (
          <Line label="They stand on">
            <Choice label="Where they stand" value={standing.take} options={[['', 'Choose'], ['best', 'the best places'], ['share', 'all places in proportion']]} onChange={(take) => set('standing', { take })} />
          </Line>
        )}
      </Step>

      <Step title="6. Into the model">
        <Line label="As">
          <Choice<Way> label="Way into the model" value={way} options={[['', 'Choose'], ['expansion', 'Expansion: the run chooses'], ['existing', 'Existing plants'], ['market', 'Projects of the market simulation']]} onChange={(next) => set('entry', { way: next })} />
        </Line>
        {way && carriers.map((c) => (
          <div key={c} className="siting-carrier">
            {(carriers.length > 1) && <strong className="scr-label">{c}</strong>}
            {terms.map((t) => (
              <Line key={t.key} label={`${t.label}${t.unit ? ` (${t.unit.startsWith('/') ? currency : ''}${t.unit})` : ''}${t.key === 'overnightCost' && mapping.cost ? ' where the file has none' : ''}`}>
                {t.text
                  ? <input className="scr-input siting-num" aria-label={`${t.label} of ${c}`} placeholder={t.optional ? 'optional' : ''} value={(entry.terms[c]?.[t.key] as string) ?? ''} onChange={(e) => setTerm(c, t.key, e.target.value)} />
                  : <Num label={`${t.label} of ${c}`} placeholder={t.optional ? 'optional' : ''} value={entry.terms[c]?.[t.key] as number | null} onChange={(v) => setTerm(c, t.key, v)} />}
              </Line>
            ))}
          </div>
        ))}
        {(way === 'expansion' || way === 'market') && (
          <Line label={`Connection (${currency}/MW/km)`}><Num label="Connection cost" placeholder="optional" value={entry.connectionCostPerMwKm} onChange={(connectionCostPerMwKm) => set('entry', { connectionCostPerMwKm })} /></Line>
        )}
        {way === 'expansion' && (
          <>
            <Line label="Discount rate (fraction)">
              <Num label="Discount rate" placeholder={projectDiscountRate === undefined ? '' : `project: ${projectDiscountRate}`} value={entry.discountRate} onChange={(discountRate) => set('entry', { discountRate })} />
            </Line>
            <Line label="Years it can be built in">
              <input className="scr-input siting-num" aria-label="Build years" placeholder="any" value={years} onChange={(e) => { setYears(e.target.value); set('entry', { years: yearsOf(e.target.value) }); }} />
            </Line>
          </>
        )}
      </Step>
    </>
  );
}
