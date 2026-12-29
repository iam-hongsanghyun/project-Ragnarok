/**
 * CompositeForm — add (or edit) one composite asset: connections first, then sizing and parameters, the technology values it is built from,
 * a schematic of how it plugs into the network, and the rows it will create.
 *
 * Every field comes from the backend type catalogue (`GET /api/build/plant/types`); a field with a `port` is a connection and is
 * drawn in the Connections section from the model's own buses and generators. The backend builds every component
 * (`/api/build/plant`) and previews it; applying hands the change set to `onApply`, which removes / merges it as ONE edit.
 */
import React, { useEffect, useMemo, useState } from 'react';
import type { GridRow, WorkbookModel } from 'app/types';
import { derivedLines, type PlantCard, type PlantChange } from 'app/composites/logic/plants';
import { connectionsOf, fragmentComponentRows, isElectricCarrier, isGasCarrier, isH2Carrier, portPhrase } from 'app/composites/logic/connections';
import { carrierRenewableClass, stringValue } from 'app/utils/helpers';
import {
  fetchPlantTypes, loadTechnologyValues, previewPlant, previewPlantEdit,
  type PlantEntry, type PlantField, type PlantPreview, type PlantType,
} from 'app/composites/api';
import { ConnectionSchematic } from './ConnectionSchematic';
import { parseSeries, rowNames, RowSelect, TableField, withTable, type TableRow } from './TableField';

interface Props {
  model: WorkbookModel;
  onApply: (change: PlantChange, label: string) => void | Promise<void>;
  /** Composite to re-derive; the type is then fixed and the button saves changes. */
  editing?: PlantCard | null;
  onDoneEditing?: () => void;
  /** Settings -> Discount rate: written on every cost row unless the composite sets its own. */
  discountRate?: number;
  /** Offer only the types this part of the power system registered. */
  part?: string;
}

type Values = Record<string, unknown>;

/** Spec sent to the backend: blank -> omitted (not stated), numbers parsed, JSON parsed, generator lists kept. */
export function specFromValues(fields: PlantField[], values: Values): { spec: Values; error: string | null } {
  const spec: Values = {};
  for (const f of fields) {
    const raw = values[f.key];
    if (f.kind === 'bool') { if (f.default !== null || typeof raw === 'boolean') spec[f.key] = Boolean(raw); continue; }
    if (f.kind === 'generators') { if (Array.isArray(raw) && raw.length > 0) spec[f.key] = raw; continue; }
    if (f.kind === 'params') {
      const out: Values = {};
      for (const [key, v] of Object.entries((raw as Values | undefined) ?? {})) {
        const n = Number(v);
        if (v === '' || v === null) out[key] = null;                             // emptied: no longer stated
        else if (Number.isFinite(n)) out[key] = n;
        else return { spec, error: `${key} must be a number.` };
      }
      if (Object.keys(out).length > 0) spec[f.key] = out;
      continue;
    }
    if (f.kind === 'table') {
      const rows: Values[] = [];
      for (let i = 0; i < ((raw as TableRow[] | undefined) ?? []).length; i += 1) {
        const row = (raw as TableRow[])[i];
        const one = specFromValues(f.columns ?? [], row);
        if (one.error) return { spec, error: `${f.label}, ${String(row.name || `row ${i + 1}`)}: ${one.error}` };
        rows.push(one.spec);
      }
      spec[f.key] = rows;
      continue;
    }
    if (raw === undefined || raw === null || raw === '') continue;
    if (f.kind === 'series') {
      const s = parseSeries(raw);
      if (s.error) return { spec, error: `${f.label} ${s.error}` };
      if (s.value !== undefined) spec[f.key] = s.value;
      continue;
    }
    if (f.kind === 'number') {
      const n = Number(raw);
      if (!Number.isFinite(n)) return { spec, error: `${f.label} must be a number.` };
      spec[f.key] = n;
    } else if (f.kind === 'json') {
      if (typeof raw === 'string') {
        if (raw.trim() === '' || raw.trim() === '{}') continue;
        try { spec[f.key] = JSON.parse(raw); } catch { return { spec, error: `${f.label} is not valid JSON.` }; }
      } else if (typeof raw === 'object' && Object.keys(raw as object).length > 0) {
        spec[f.key] = raw;
      }
    } else {
      spec[f.key] = raw;
    }
  }
  return { spec, error: null };
}

function startValues(type: PlantType, editing?: PlantCard | null, discountRate?: number): Values {
  const out: Values = {};
  for (const f of type.fields) {
    const stored = editing?.spec?.[f.key];
    const v = stored !== undefined ? stored : (f.key === 'discountRate' && discountRate !== undefined ? discountRate : f.default);
    if (f.kind === 'generators' || f.kind === 'table') out[f.key] = Array.isArray(v) ? v : [];
    else if (f.kind === 'params') out[f.key] = { ...(v as Values | null) };
    else out[f.key] = f.kind === 'json' ? (v && Object.keys(v as object).length ? JSON.stringify(v) : '') : (v ?? '');
  }
  return out;
}

const fmt = (v: number): string => v.toLocaleString(undefined, { maximumFractionDigits: 4 });

/** A technology value matters while every field its `when` names has one of the values. */
const entryMatters = (e: PlantEntry, values: Values): boolean => Object.entries(e.when ?? {}).every(([key, any]) => any.includes(values[key] as never));

/** The technology values of a type, one input each; a blank one says what it counts as. */
function TechnologyValues({ field, values, onChange }: { field: PlantField; values: Values; onChange: (params: Values) => void }) {
  const params = (values[field.key] as Values | undefined) ?? {};
  const entries = (field.entries ?? []).filter((e) => entryMatters(e, values));
  const groups = Array.from(new Set(entries.map((e) => e.technology)));
  return (
    <>
      {field.help && <p className="cmp-note">{field.help}</p>}
      {groups.map((g) => (
        <details key={g} className="cmp-tech" open>
          <summary>{g}</summary>
          <div className="cmp-grid">
            {entries.filter((e) => e.technology === g).map((e) => (
              <label key={e.key} className="cmp-field" htmlFor={`cmp-param-${e.key}`} title={e.key}>
                <span>{e.label} ({e.unit})</span>
                <input id={`cmp-param-${e.key}`} className="ss-input" type="number" step="any" value={String(params[e.key] ?? '')} placeholder={e.blank}
                  onChange={(ev) => onChange({ ...params, [e.key]: ev.target.value })} />
              </label>
            ))}
          </div>
        </details>
      ))}
    </>
  );
}

export function CompositeForm({ model, onApply, editing, onDoneEditing, discountRate, part }: Props) {
  const [types, setTypes] = useState<PlantType[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [typeId, setTypeId] = useState('');
  const [values, setValues] = useState<Values>({});
  const [preview, setPreview] = useState<PlantPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showAllBuses, setShowAllBuses] = useState(false);
  const [showOtherGens, setShowOtherGens] = useState(false);
  const [perEur, setPerEur] = useState('');
  const [loaded, setLoaded] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    fetchPlantTypes(part)
      .then((t) => { if (live) setTypes(t); })
      .catch((e: unknown) => { if (live) setLoadError(e instanceof Error ? e.message : 'could not load composite types'); });
    return () => { live = false; };
  }, [part]);

  const type = useMemo(() => types.find((t) => t.id === (editing?.type ?? typeId)) ?? (editing ? undefined : types[0]), [types, typeId, editing]);
  const buses = useMemo(() => (model.buses ?? []) as GridRow[], [model.buses]);
  const generators = useMemo(() => (model.generators ?? []) as GridRow[], [model.generators]);

  useEffect(() => {
    if (!type) return;
    setValues(startValues(type, editing, discountRate));
    setPreview(null);
    setError(null);
    setLoaded(null);
  }, [type, editing, discountRate]);

  const { spec, error: formError } = useMemo(() => {
    if (!type) return { spec: {}, error: null };
    const out = specFromValues(type.fields, values);
    for (const f of editing ? type.fields : []) {
      const stored = editing?.spec?.[f.key];
      // A field the stored plant does not have (built by an older version) is sent only once it was changed: the server knows what the plant was built with.
      if (stored === undefined && (values[f.key] ?? '') === (f.default ?? '')) delete out.spec[f.key];
      // An emptied field of a stored plant is no longer stated.
      if (f.key !== 'plantId' && stored !== undefined && stored !== null && !(f.key in out.spec)) out.spec[f.key] = f.kind === 'generators' ? [] : null;
    }
    return out;
  }, [type, values, editing]);
  const specKey = JSON.stringify(spec);

  useEffect(() => {
    if (!type || formError) { setPreview(null); setError(formError); return undefined; }
    let live = true;
    const timer = window.setTimeout(() => {
      const call = editing ? previewPlantEdit(editing.plantId, spec, model) : previewPlant(type.id, spec, model);
      call
        .then((p) => { if (live) { setPreview(p); setError(null); } })
        .catch((e: unknown) => { if (live) { setPreview(null); setError(e instanceof Error ? e.message : 'could not preview'); } });
    }, 250);
    return () => { live = false; window.clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [type, specKey, formError, editing, model]);

  const connections = useMemo(
    () => (preview ? connectionsOf(fragmentComponentRows(preview.change.fragment), buses, Array.isArray(spec.designatedGenerators) ? (spec.designatedGenerators as string[]) : []) : null),
    [preview, buses, spec.designatedGenerators],
  );

  if (!type) {
    return <p className="cmp-note">{loadError ?? (editing && types.length > 0 ? `Composite type ${editing.type ?? '(unknown)'} is not available.` : 'Loading composite types...')}</p>;
  }

  const set = (key: string, v: unknown) => setValues((prev) => ({ ...prev, [key]: v }));
  const extendable = Boolean(values.extendable);
  const shown = type.fields.filter((f) => !f.of || ((values[f.of] as TableRow[] | undefined) ?? []).length > 0);
  const ports = shown.filter((f) => f.port);
  const tables = shown.filter((f) => f.kind === 'table');
  const technology = shown.filter((f) => f.kind === 'params');
  const params = shown.filter((f) => !f.port && !f.advanced && f.kind !== 'table' && f.kind !== 'params' && !f.of);
  const advanced = shown.filter((f) => !f.port && f.advanced);
  const ofTables = shown.filter((f) => f.of && f.kind !== 'table');               // settings of a table, shown under the tables

  // A port offers the buses whose carrier fits it (the chosen one always stays listed); "Show all buses" lifts the filter.
  const busesFor = (f: PlantField): GridRow[] => {
    if (showAllBuses) return buses;
    const fits = (carrier: string): boolean => {
      if (f.port === 'electricity') return isElectricCarrier(carrier);
      if (f.port === 'gas') return isGasCarrier(carrier);
      if (f.port === 'h2') return isH2Carrier(carrier);
      return !isElectricCarrier(carrier) && !isGasCarrier(carrier) && !isH2Carrier(carrier);     // a product bus (NH3, MeOH, e-fuel ...)
    };
    const chosen = String(values[f.key] ?? '');
    return buses.filter((b) => fits(stringValue(b.carrier)) || stringValue(b.name) === chosen);
  };
  const carrierByName = new Map(((model.carriers ?? []) as GridRow[]).map((c) => [stringValue(c.name), c]));

  const renderPort = (f: PlantField) => {
    const id = `cmp-${f.key}`;
    if (f.kind === 'generators') {
      const chosen = (values[f.key] as string[]) ?? [];
      const toggle = (name: string) => set(f.key, chosen.includes(name) ? chosen.filter((g) => g !== name) : [...chosen, name]);
      const clsOf = (g: GridRow) => carrierRenewableClass(carrierByName.get(stringValue(g.carrier)));
      const renewable = generators.filter((g) => clsOf(g) === 'renewable');
      const notClassified = generators.filter((g) => clsOf(g) === 'Not classified');
      const other = generators.filter((g) => clsOf(g) === 'non-renewable');
      const item = (g: GridRow) => {
        const name = stringValue(g.name);
        return (
          <label key={name}><input type="checkbox" checked={chosen.includes(name)} onChange={() => toggle(name)} />
            {name} <span className="cmp-note">{stringValue(g.carrier)}{stringValue(g.bus) ? ` on ${stringValue(g.bus)}` : ''}</span></label>
        );
      };
      return (
        <div key={f.key} className="cmp-port" role="group" aria-label={f.label}>
          <span className="cmp-port__label">{f.label}</span>
          <div className="cmp-gens">
            {generators.length === 0 && <span className="cmp-note">The model has no generators.</span>}
            {renewable.length > 0 && <span className="cmp-note">Renewable</span>}
            {renewable.map(item)}
            {notClassified.length > 0 && <span className="cmp-note">Not classified</span>}
            {notClassified.map(item)}
            {other.length > 0 && (
              <>
                <label className="cmp-note"><input type="checkbox" checked={showOtherGens || other.some((g) => chosen.includes(stringValue(g.name)))} onChange={(e) => setShowOtherGens(e.target.checked)} />
                  Show non-renewable generators ({other.length})</label>
                {(showOtherGens || other.some((g) => chosen.includes(stringValue(g.name)))) && other.map(item)}
              </>
            )}
          </div>
          <span className="cmp-port__help">{f.help} Leave all unticked: {f.blank}.</span>
        </div>
      );
    }
    return (
      <label key={f.key} className="cmp-port" htmlFor={id}>
        <span className="cmp-port__label">{f.label}</span>
        <select id={id} className="ss-input" value={String(values[f.key] ?? '')} onChange={(e) => set(f.key, e.target.value)}>
          <option value="">{f.blank ? `(${f.blank})` : '(none)'}</option>
          {busesFor(f).map((b) => {
            const name = stringValue(b.name);
            return <option key={name} value={name}>{name}{stringValue(b.carrier) ? ` - ${stringValue(b.carrier)}` : ''}</option>;
          })}
        </select>
        <span className="cmp-port__help">{f.help}</span>
      </label>
    );
  };

  const renderField = (f: PlantField) => {
    const id = `cmp-${f.key}`;
    const label = `${f.label}${f.unit ? ` (${f.unit})` : ''}`;
    if (f.kind === 'bool' && f.default !== null) {
      return (
        <label key={f.key} className="cmp-field cmp-field--check" title={f.help}>
          <input type="checkbox" checked={Boolean(values[f.key])} onChange={(e) => set(f.key, e.target.checked)} />
          <span>{f.label}</span>
        </label>
      );
    }
    let control: React.ReactNode;
    if (f.kind === 'bool') {
      control = (
        <select id={id} className="ss-input" value={String(values[f.key] ?? '')} onChange={(e) => set(f.key, e.target.value === '' ? '' : e.target.value === 'true')}>
          <option value="">(choose)</option><option value="true">yes</option><option value="false">no</option>
        </select>
      );
    } else if (f.kind === 'select') {
      control = <select id={id} className="ss-input" value={String(values[f.key] ?? '')} onChange={(e) => set(f.key, e.target.value)}>{(f.default ?? '') === '' && <option value="">{f.blank ? `(${f.blank})` : '(choose)'}</option>}{(f.options ?? []).map((o) => <option key={o} value={o}>{o}</option>)}</select>;
    } else if (f.kind === 'row') {
      control = <RowSelect id={id} field={f} value={values[f.key]} names={rowNames(f, values)} onChange={(v) => set(f.key, v)} />;
    } else if (f.kind === 'carrier') {
      const names = ((model.carriers ?? []) as GridRow[]).map((c) => stringValue(c.name));
      control = <><input id={id} className="ss-input" list={`${id}-list`} value={String(values[f.key] ?? '')} onChange={(e) => set(f.key, e.target.value)} /><datalist id={`${id}-list`}>{names.map((c) => <option key={c} value={c} />)}</datalist></>;
    } else if (f.kind === 'json') {
      control = <textarea id={id} className="ss-input" value={String(values[f.key] ?? '')} placeholder="{}" onChange={(e) => set(f.key, e.target.value)} />;
    } else if (f.kind === 'number') {
      control = <input id={id} className="ss-input" type="number" min={f.min} step="any" placeholder={f.blank} disabled={f.key === 'pNom' && (extendable || ((values.configurations as TableRow[] | undefined) ?? []).length > 0)} value={String(values[f.key] ?? '')} onChange={(e) => set(f.key, e.target.value)} />;
    } else {
      control = <input id={id} className="ss-input" value={String(values[f.key] ?? '')} disabled={Boolean(editing) && f.key === 'plantId'} placeholder={f.key === 'plantId' ? type.id : undefined} onChange={(e) => set(f.key, e.target.value)} />;
    }
    return (
      <label key={f.key} className="cmp-field" htmlFor={id} title={f.help}>
        <span>{label}</span>
        {control}
      </label>
    );
  };

  const counts = preview ? Object.entries(preview.rowCounts).filter(([s]) => !s.startsWith('RAGNAROK')).map(([s, n]) => `${n} ${s}`).join(', ') : '';
  const loadTechnology = async () => {
    setBusy(true);
    try {
      const choices = Object.fromEntries(type.fields.filter((f) => f.kind === 'select' || f.kind === 'bool').map((f) => [f.key, values[f.key] === '' ? null : values[f.key]]));
      const { params: own, ...rest } = await loadTechnologyValues(type.id, choices, perEur === '' ? null : Number(perEur));
      const technologyValues = (own as Values | undefined) ?? {};
      setValues((prev) => ({ ...prev, ...rest, ...(technology.length > 0 ? { params: { ...(prev.params as Values | undefined), ...technologyValues } } : {}) }));
      setLoaded(`${Object.keys(rest).length + Object.keys(technologyValues).length} values loaded. They are inputs of this plant now: check and edit them.`);
      setError(null);
    } catch (e) {
      setLoaded(null);
      setError(e instanceof Error ? e.message : 'could not load the technology data');
    } finally {
      setBusy(false);
    }
  };
  const apply = async () => {
    if (!preview || busy) return;
    setBusy(true);
    try {
      await onApply(preview.change, `${editing ? 'Updated' : 'Added'} ${preview.label}`);
      if (editing) onDoneEditing?.();
      else setValues(startValues(type, null, discountRate));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not apply');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="cmp-form" data-testid="composite-form">
      <h3>{editing ? `Edit composite ${editing.plantId}` : 'Add a composite'}</h3>
      {!editing && (
        <label className="cmp-field" htmlFor="cmp-type">
          <span>Composite type</span>
          <select id="cmp-type" className="ss-input" value={type.id} onChange={(e) => setTypeId(e.target.value)}>
            {types.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
          </select>
        </label>
      )}
      <p className="cmp-note">{type.description}</p>

      <section className="cmp-section" data-testid="composite-connections">
        <h4>Connections</h4>
        <p className="cmp-note">Where this composite plugs into the network. Every choice becomes a bus or generator name in the PyPSA rows it creates.</p>
        {type.portNote && <p className="cmp-note">{type.portNote}</p>}
        <div className="cmp-ports">{ports.map(renderPort)}</div>
        <label className="cmp-field cmp-field--check"><input type="checkbox" checked={showAllBuses} onChange={(e) => setShowAllBuses(e.target.checked)} /><span>Show all buses in the selects (default: only buses whose carrier fits the port)</span></label>
      </section>

      <section className="cmp-section">
        <h4>Size and parameters</h4>
        <div className="cmp-grid">{params.map(renderField)}</div>
        {advanced.length > 0 && (
          <details className="cmp-adv">
            <summary>Advanced (escape hatch)</summary>
            <div className="cmp-grid">{advanced.map(renderField)}</div>
          </details>
        )}
      </section>

      {(technology.length > 0 || type.loadable) && (
        <section className="cmp-section" data-testid="technology-values">
          <h4>Technology values</h4>
          {type.loadable && (
            <>
              <div className="cmp-actions">
                <button className="ghost-button sm" type="button" onClick={loadTechnology} disabled={busy}>Load technology data</button>
                <label className="cmp-field" htmlFor="cmp-per-eur"><span>Project currency for 1 EUR</span>
                  <input id="cmp-per-eur" className="ss-input" type="number" min={0} step="any" value={perEur} placeholder="not needed in a EUR project" onChange={(e) => setPerEur(e.target.value)} /></label>
              </div>
              <p className="cmp-note">Nothing is filled in by itself. Loading writes the example values of the technology file into the fields of this form; its costs are in EUR.</p>
              {loaded && <p className="cmp-note" role="status">{loaded}</p>}
            </>
          )}
          {technology.map((f) => <TechnologyValues key={f.key} field={f} values={values} onChange={(v) => set(f.key, v)} />)}
        </section>
      )}

      {tables.map((f) => (
        <TableField key={f.key} field={f} rows={(values[f.key] as TableRow[] | undefined) ?? []} buses={showAllBuses ? buses : buses.filter((b) => isElectricCarrier(stringValue(b.carrier)))}
          values={values} onChange={(rows) => setValues((prev) => withTable(type.fields, prev, f.key, rows))} />
      ))}
      {ofTables.length > 0 && <section className="cmp-section"><div className="cmp-grid">{ofTables.map(renderField)}</div></section>}

      {connections && (
        <section className="cmp-section">
          <h4>How it connects</h4>
          <ul className="cmp-portlist" aria-label="Connections of the preview">
            {connections.ports.map((p) => <li key={p.bus}>{portPhrase(p)} <code>{p.bus}</code>{p.created ? ' (created)' : ''}{p.loadMw !== null ? `; offtake load ${fmt(p.loadMw)} MW` : ''}</li>)}
            {connections.matched.length > 0 && <li>renewable supply matched to generators {connections.matched.map((g) => <code key={g}>{g} </code>)}</li>}
          </ul>
          <ConnectionSchematic connections={connections} />
        </section>
      )}

      {preview && <p className="cmp-note"><strong>{editing ? 'Re-creates' : 'Creates'}:</strong> {counts}.</p>}
      {preview && derivedLines(preview.registry).length > 0 && (
        <div className="cmp-derived" data-testid="plant-derived">
          <strong>Derived values (written to the rows)</strong>
          {derivedLines(preview.registry).map((l) => <p key={l}>{l}</p>)}
        </div>
      )}
      {preview?.warnings.map((w) => <p key={w} className="cmp-warn">{w}</p>)}
      {error && <p className="cmp-error" role="alert">{error}</p>}
      <div className="cmp-actions">
        <button className="run-button" type="button" onClick={apply} disabled={!preview || busy}>
          {editing ? 'Save changes' : `Add ${type.label.split(' (')[0]}`}
        </button>
        {editing && <button className="ghost-button sm" type="button" onClick={onDoneEditing}>Cancel</button>}
      </div>
    </div>
  );
}
