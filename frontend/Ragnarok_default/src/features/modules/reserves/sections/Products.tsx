/**
 * Further reserve products — up or down, held at the same time as the first one. The backend shares each unit between them.
 */
import React from 'react';
import { ReserveConfig, ReserveProduct, WorkbookModel } from 'lib/types';
import { ReserveRegions } from './Regions';

type Patch = Partial<ReserveProduct>;

/** A number field; blank is null. `percent` shows a share as %. */
export function OptionalNumber({ label, value, hint, placeholder = 'none', percent = false, onChange }: {
  label: string;
  value: number | null | undefined;
  hint?: string;
  placeholder?: string;
  percent?: boolean;
  onChange: (value: number | null) => void;
}) {
  const shown = value == null ? '' : percent ? Number((value * 100).toPrecision(12)) : value;
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{label}
        <input type="number" className="sg-number-input" aria-label={label} min={0} step="any" placeholder={placeholder} value={shown}
          onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value) / (percent ? 100 : 1))} />
      </label>
      {hint && <p className="sg-setting-hint">{hint}</p>}
    </div>
  );
}

function Choice<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: [T, string][]; onChange: (value: T) => void }) {
  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">{label}
        <select className="sg-number-input" style={{ width: 'auto' }} aria-label={label} value={value} onChange={(e) => onChange(e.target.value as T)}>
          {options.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
        </select>
      </label>
    </div>
  );
}

function Tick({ label, checked, onChange }: { label: string; checked: boolean; onChange: (checked: boolean) => void }) {
  return (
    <div className="sg-setting-row">
      <label><input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} /> {label}</label>
    </div>
  );
}

function ProductFields({ product, at, buses, onChange, onRemove }: { product: ReserveProduct; at: number; buses?: WorkbookModel['buses']; onChange: (patch: Patch) => void; onRemove: () => void }) {
  const type = product.requirementType ?? 'fixed';
  const of = (label: string) => `${label}, product ${at}`;
  return (
    <fieldset className="constraints-workspace-section">
      <legend>{product.name || `Product ${at}`} ({product.direction})</legend>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Name
          <input type="text" className="sg-number-input" style={{ width: '14rem' }} aria-label={of('Name')} value={product.name}
            onChange={(e) => onChange({ name: e.target.value })} />
        </label>
        <button type="button" className="tb-btn" aria-label={`Remove product ${at}`} onClick={onRemove}>Remove</button>
      </div>
      <Choice label={of('Direction')} value={product.direction} options={[['up', 'Up: more output on call'], ['down', 'Down: less output on call']]}
        onChange={(direction) => onChange({ direction, ...(direction === 'down' && type !== 'fraction' ? { requirementType: 'fixed' } : {}) })} />
      <Choice label={of('Requirement')} value={type}
        options={[['fixed', 'Fixed MW'], ['fraction', 'Fraction of demand'],
          ...(product.direction === 'up' ? [['largestUnit', 'Largest unit'], ['both', 'Fraction and largest unit']] as [typeof type, string][] : [])]}
        onChange={(requirementType) => onChange({ requirementType, ...(requirementType === 'fraction' || requirementType === 'both' ? { fraction: product.fraction ?? 0.05 } : {}) })} />
      <OptionalNumber label={of('MW')} value={product.requirementMw} hint="At every snapshot; added to the other terms." onChange={(requirementMw) => onChange({ requirementMw })} />
      {(type === 'fraction' || type === 'both') && (
        <OptionalNumber label={of('Fraction of demand (%)')} percent value={product.fraction} onChange={(fraction) => onChange({ fraction })} />
      )}
      <OptionalNumber label={of('Wind forecast error (%)')} percent value={product.windError} hint="Share of the available wind output, added to the requirement."
        onChange={(windError) => onChange({ windError })} />
      <OptionalNumber label={of('Solar forecast error (%)')} percent value={product.solarError} onChange={(solarError) => onChange({ solarError })} />
      <OptionalNumber label={of('Response time (min)')} value={product.responseMinutes} placeholder="no ramp limit"
        hint="A generator holds at most what it ramps in this time. Products with the same or a shorter time share one ramp."
        onChange={(responseMinutes) => onChange({ responseMinutes })} />
      <Choice label={of('Providers')} value={product.providers ?? 'all'} options={[['all', 'All units'], ['thermal', 'Thermal only']]} onChange={(providers) => onChange({ providers })} />
      <div className="sg-setting-row">
        <label className="sg-setting-label">Provider selector
          <input type="text" className="sg-number-input" style={{ width: '14rem' }} placeholder="fuel=coal|lng" aria-label={of('Provider selector')}
            value={product.providerSelector ?? ''} onChange={(e) => onChange({ providerSelector: e.target.value })} />
        </label>
      </div>
      <Tick label="Only a generating unit holds it (spinning)" checked={Boolean(product.spinning)} onChange={(spinning) => onChange({ spinning })} />
      <Tick label="Storage units hold it too" checked={Boolean(product.includeStorageUnits)} onChange={(includeStorageUnits) => onChange({ includeStorageUnits })} />
      <FlexDemandHolds label={of('Flexible demand resources')} value={product} onChange={onChange} />
      {(product.includeStorageUnits || product.includeFlexDemand) && (
        <OptionalNumber label={of('Duration (h)')} value={product.reserveDurationHours} placeholder="1" hint="How long storage and flexible demand must be able to give it."
          onChange={(reserveDurationHours) => onChange({ reserveDurationHours })} />
      )}
      <OptionalNumber label={of('Shortfall price (per MW and hour)')} value={product.shortfallPrice} placeholder="must hold"
        hint="Blank: it must be held in every snapshot." onChange={(shortfallPrice) => onChange({ shortfallPrice })} />
      <OptionalNumber label={of('Reserve cost (per MW and hour)')} value={product.reserveCost} onChange={(reserveCost) => onChange({ reserveCost })} />
      <ReserveRegions value={product} buses={buses} down={product.direction === 'down'} of={of} onChange={onChange} />
    </fieldset>
  );
}

/** Flexible demand as a holder of a product: all of it, or the resources that are named. */
export function FlexDemandHolds({ label, value, onChange }: {
  label: string;
  value: Pick<ReserveConfig, 'includeFlexDemand' | 'flexDemandNames'>;
  onChange: (patch: Pick<ReserveConfig, 'includeFlexDemand' | 'flexDemandNames'>) => void;
}) {
  return (
    <>
      <Tick label="Flexible demand holds it too" checked={Boolean(value.includeFlexDemand)} onChange={(includeFlexDemand) => onChange({ includeFlexDemand })} />
      {value.includeFlexDemand && (
        <div className="sg-setting-row">
          <label className="sg-setting-label">
            {label}
            <input type="text" className="sg-text-input" placeholder="all" value={value.flexDemandNames ?? ''} onChange={(e) => onChange({ flexDemandNames: e.target.value })} />
          </label>
          <p className="sg-setting-hint">
            Names separated by commas, blank for all. Each holds only what it can give and still finish its work: later hours have to make up for it, and a reduction keeps its energy and
            its limits on calls.
          </p>
        </div>
      )}
    </>
  );
}

export function ReserveProducts({ config, buses, onChange }: { config: ReserveConfig; buses?: WorkbookModel['buses']; onChange: (patch: Partial<ReserveConfig>) => void }) {
  const products = config.products ?? [];
  const spinning = products.some((p) => p.spinning) && !config.spinning;
  return (
    <>
      <div className="sg-setting-divider" />
      <div className="sg-setting-row">
        <label className="sg-setting-label">More products</label>
        <button type="button" className="tb-btn sg-solver-btn"
          onClick={() => onChange({ products: [...products, { name: `Product ${products.length + 2}`, direction: 'down', requirementType: 'fixed', requirementMw: null }] })}>
          Add product
        </button>
        <p className="sg-setting-hint">
          The settings above are product 1, upward. Further products are held at the same time, up or down. A unit cannot use the same headroom,
          ramp or stored energy for two of them. Ramp rates come from the time units of the model, else from ramp_limit_up and ramp_limit_down.
        </p>
      </div>
      {products.map((p, i) => (
        // eslint-disable-next-line react/no-array-index-key -- a product has no other identity while its name is typed
        <ProductFields key={i} product={p} at={i + 2} buses={buses} onChange={(patch) => onChange({ products: products.map((q, k) => (k === i ? { ...q, ...patch } : q)) })}
          onRemove={() => onChange({ products: products.filter((_, k) => k !== i) })} />
      ))}
      {spinning && (
        <OptionalNumber label="Minimum stable load (%)" percent value={config.minStableLoad} placeholder="needed" hint="For the spinning products: share of the available output below which a unit cannot run."
          onChange={(minStableLoad) => onChange({ minStableLoad: minStableLoad ?? undefined })} />
      )}
    </>
  );
}
