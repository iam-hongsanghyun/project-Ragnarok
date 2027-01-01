/**
 * "Add conversion technology" panel for the Build Links step.
 *
 * Pick a sector-coupling conversion (CCGT, electrolyser, heat pump, …), the
 * electricity bus it connects to, and a capacity — one click wires the Link,
 * its counterpart carrier bus, the carrier entries, and (for fuel-fed
 * conversions) a fuel-supply generator. The templates and the wiring come from
 * the backend (`/api/build/conversions`, `/api/build/conversion`) — the same
 * code the MCP `add_conversion` tool runs; this is presentation + a live preview.
 */
import React, { useEffect, useMemo, useState } from 'react';
import type { WorkbookModel } from 'app/types';
import type { WorkbookFragment } from 'app/workbook/mergeFragment';
import {
  buildConversion,
  fetchConversionTemplates,
  type ConversionList,
  type ConversionNumber,
  type ConversionOptions,
} from 'model/build/api/build';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

/** `[key, label, what a blank field means]`. A needed number that is left blank is refused by name. */
const NUMBERS: Array<[ConversionNumber, string, string]> = [
  ['efficiency', 'Efficiency', '1'], ['efficiency2', 'Efficiency of the second output', 'needed'], ['capitalCost', 'Capital cost (currency per MW)', 'needed when sized by the solver'],
  ['fomPct', 'Fixed O&M (% of capital cost a year)', '0'], ['lifetime', 'Lifetime (years)', 'without end'], ['marginalCost', 'Marginal cost (currency per MWh)', '0'],
  ['fuelCost', 'Fuel price (currency per MWh of fuel)', 'needed without a supply in the model'], ['co2', 'CO2 of the fuel (t per MWh)', '0'],
];
/** What CCGT and OCGT, built as composite plants, need in addition. */
const PLANT_NEEDS: ConversionNumber[] = ['capitalCost', 'fuelCost'];

interface Props {
  model: WorkbookModel;
  busNames: string[];
  /** Settings -> Discount rate: written to an extendable conversion as `discount_rate`. */
  discountRate?: number;
  onApply: (fragment: WorkbookFragment, label: string) => void;
  /** Where another page opens it for its own buses: the technologies offered, the first bus, and the bus of each carrier. */
  start?: { templates: string[]; anchorBus: string; carrierBuses: Record<string, string>; fuelSupply: boolean };
}

export function ConversionPicker({ model, busNames, discountRate, onApply, start }: Props) {
  const [catalog, setCatalog] = useState<ConversionList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [templateId, setTemplateId] = useState('');
  const [anchorBus, setAnchorBus] = useState<string>(start?.anchorBus ?? '');
  const [name, setName] = useState('');
  const [pNom, setPNom] = useState<number | null>(null);
  const [extendable, setExtendable] = useState(false);
  const [values, setValues] = useState<ConversionOptions['values']>({});
  const [busesOfCarriers, setCarrierBuses] = useState<Record<string, string>>(start?.carrierBuses ?? {});
  const [fuelSupply, setFuelSupply] = useState(start?.fuelSupply ?? true);
  const [preview, setPreview] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    fetchConversionTemplates()
      .then((list) => { if (live) { setCatalog(list); setTemplateId((id) => id || list.items[0]?.id || ''); } })
      .catch((e: unknown) => { if (live) setLoadError(e instanceof Error ? e.message : 'could not load templates'); });
    return () => { live = false; };
  }, []);

  const templates = (catalog?.items ?? []).filter((t) => !start || start.templates.includes(t.id));
  const template = templates.find((t) => t.id === templateId) ?? templates[0];
  // The anchor: the user's pick, else the bus the backend resolved as the default
  // electricity bus of this model (returned by the preview call below).
  const [resolvedAnchor, setResolvedAnchor] = useState('');
  const anchor = busNames.includes(anchorBus) ? anchorBus : resolvedAnchor;

  const carriers = useMemo(() => [template?.input, template?.output, template?.output2].flatMap((end) => (end?.role === 'carrier' && end.carrier ? [end.carrier] : [])), [template]);
  // a page may give the bus of a carrier that this technology does not have, which the server refuses
  const carrierBuses = useMemo(() => Object.fromEntries(Object.entries(busesOfCarriers).filter(([c]) => carriers.includes(c))), [busesOfCarriers, carriers]);
  // only a conversion that burns fuel, and is no plant with a price of its own, can have its fuel from elsewhere
  const canLeaveFuel = Boolean(template?.input.fuel && !template.plantType);
  const supplied = fuelSupply || !canLeaveFuel;
  const options: ConversionOptions = { anchorBus: anchor, name, pNom, extendable, discountRate, values, carrierBuses, fuelSupply: supplied };

  /** The capacity is empty and nobody else sets it. */
  const needsCapacity = pNom === null && !extendable;

  // Live preview of what will be created (also validates the anchor), from the backend.
  useEffect(() => {
    if (!template || busNames.length === 0 || needsCapacity) { setPreview(null); return undefined; }
    let live = true;
    const timer = window.setTimeout(() => {
      buildConversion(template.id, { anchorBus: busNames.includes(anchorBus) ? anchorBus : undefined, name, pNom, extendable, discountRate, values, carrierBuses, fuelSupply: supplied }, model)
        .then((built) => {
          if (!live) return;
          setResolvedAnchor(built.anchorBus);
          setPreview(Object.entries(built.fragment.sheets).map(([sheet, r]) => `${r.length} ${sheet}`).join(', '));
          setWarnings(built.warnings ?? []);
          setLoadError(null);
        })
        .catch((e: unknown) => { if (live) { setPreview(null); setWarnings([]); setLoadError(e instanceof Error ? e.message : 'could not build the conversion'); } });
    }, 150);
    return () => { live = false; window.clearTimeout(timer); };
  }, [template, anchorBus, busNames, name, pNom, needsCapacity, extendable, model, discountRate, values, carrierBuses, supplied]);

  const apply = async () => {
    if (!anchor || !template || busy) return;
    setBusy(true);
    try {
      const built = await buildConversion(template.id, options, model);
      onApply(built.fragment, template.label);
      setName('');
    } catch (e) {
      setPreview(null);
      setLoadError(e instanceof Error ? e.message : 'could not build the conversion');
    } finally {
      setBusy(false);
    }
  };

  if (!template) {
    return (
      <div className="conversion-picker">
        <h4 className="conversion-picker__title">Add conversion technology</h4>
        <p className="conversion-picker__hint">{loadError ?? 'Loading templates...'}</p>
      </div>
    );
  }

  return (
    <div className="conversion-picker">
      <h4 className="conversion-picker__title">Add conversion technology</h4>
      <p className="conversion-picker__hint">{template.description}</p>

      <label className="conversion-picker__field">
        <span>Technology</span>
        <select className="ss-input" value={template.id} onChange={(e) => { setTemplateId(e.target.value); setValues({}); setCarrierBuses(start?.carrierBuses ?? {}); }}>
          {templates.map((t) => (
            <option key={t.id} value={t.id}>{t.label}</option>
          ))}
        </select>
      </label>

      <label className="conversion-picker__field">
        <span>Connect at bus</span>
        <select className="ss-input" value={anchor} onChange={(e) => setAnchorBus(e.target.value)} disabled={busNames.length === 0}>
          {busNames.length === 0 && <option value="">(add a bus first)</option>}
          {busNames.map((b) => (
            <option key={b} value={b}>{b}</option>
          ))}
        </select>
      </label>

      <label className="conversion-picker__field">
        <span>Name (optional)</span>
        <input className="ss-input" value={name} placeholder={template.id} onChange={(e) => setName(e.target.value)} />
      </label>

      <div className="conversion-picker__row">
        <label className="conversion-picker__field conversion-picker__field--inline">
          <span>{template.capacityBasis === 'electricity' ? 'Capacity (MW of electricity)' : 'Capacity (MW of input)'}</span>
          <NumberDraftInput
            className="ss-input"
            min={0}
            value={pNom}
            placeholder="needed"
            disabled={extendable}
            onCommit={setPNom}
          />
        </label>
        <label className="conversion-picker__check">
          <input type="checkbox" checked={extendable} onChange={(e) => setExtendable(e.target.checked)} />
          <span>Let the solver size it</span>
        </label>
      </div>

      <details open>
        <summary>Numbers and buses</summary>
        {carriers.map((carrier) => (
          <label key={carrier} className="conversion-picker__field">
            <span>Bus for {carrier}</span>
            <select className="ss-input" value={carrierBuses[carrier] ?? ''} onChange={(e) => setCarrierBuses({ ...carrierBuses, [carrier]: e.target.value })}>
              <option value="">First {carrier} bus, or a new one</option>
              {busNames.map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
          </label>
        ))}
        {canLeaveFuel && (
          <label className="conversion-picker__check">
            <input type="checkbox" checked={!fuelSupply} onChange={(e) => setFuelSupply(!e.target.checked)} />
            <span>Its fuel is bought elsewhere, such as under a gas tariff of a site</span>
          </label>
        )}
        {NUMBERS.filter(([key]) => (supplied || (key !== 'fuelCost' && key !== 'co2')) && (key !== 'efficiency2' || template.output2) && ((key !== 'fuelCost' && key !== 'co2') || template.input.fuel)).map(([key, label, blank]) => (
          <label key={key} className="conversion-picker__field">
            <span>{label}</span>
            <NumberDraftInput
              className="ss-input" value={values?.[key] ?? null} placeholder={template.plantType && PLANT_NEEDS.includes(key) ? 'needed' : blank}
              onCommit={(v) => { const { [key]: _old, ...rest } = values ?? {}; setValues(v === null ? rest : { ...rest, [key]: v }); }}
            />
          </label>
        ))}
      </details>

      {preview && <p className="conversion-picker__preview">Creates: {preview}.</p>}
      {template.plantType && <p className="conversion-picker__hint">Built as a composite plant: edit it in Composites. Plants already in the model keep the numbers they have.</p>}
      {warnings.map((w) => <p key={w} className="conversion-picker__hint">{w}</p>)}
      {loadError && <p className="conversion-picker__hint">{loadError}</p>}

      <button className="run-button" onClick={apply} disabled={!anchor || busy}>
        Add {template.label.split(' (')[0]}
      </button>
    </div>
  );
}
