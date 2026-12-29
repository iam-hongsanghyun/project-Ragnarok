/**
 * Forge — set a carrier's total capacity to a target (MW).
 *
 * Distributes the target across the carrier's units of one component by one of three
 * methods (proportional to current p_nom, equal split, or user-defined
 * per-unit MW) and writes it in one of two modes:
 *   • cap — each unit's share → `p_nom_max`, unit marked extendable, so the
 *     optimiser builds *up to* the share and the carrier is bounded AT target.
 *   • fix — each unit's share → `p_nom`, unit marked non-extendable, so the
 *     carrier's installed capacity EQUALS the target.
 *
 * The math lives server-side (`/api/transform/scale-carrier-capacity`); this is
 * the thin UI + the custom per-unit editor.
 */
import React, { useEffect, useMemo, useState } from 'react';
import type { WorkbookModel } from 'app/types';
import { usePersistedState } from 'app/hooks/usePersistedState';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { Missing, missingOf } from './given';
import { SearchableSelect } from 'app/components/SearchableSelect';

export interface ScaleCarrierCapacityResult {
  carrier: string;
  targetMw: number;
  before: number;
  after: number;
  method: string;
  mode: string;
  perUnit: Array<{ name: string; before: number; after: number }>;
  notes?: string[];
}

interface Props {
  model: WorkbookModel;
  onScaleCarrierCapacity: (opts: {
    carrier: string;
    targetMw: number;
    method: 'proportional' | 'equal' | 'custom';
    mode: 'cap' | 'fix';
    shares?: Record<string, number>;
    component: string;
  }) => Promise<ScaleCarrierCapacityResult>;
  onStatus: (msg: string) => void;
}

type Method = 'proportional' | 'equal' | 'custom';
type Mode = 'cap' | 'fix';

/** Component sheet -> its capacity column and unit. */
const COMPONENTS: Record<string, { size: string; unit: string; label: string }> = {
  generators: { size: 'p_nom', unit: 'MW', label: 'Generators' },
  storage_units: { size: 'p_nom', unit: 'MW', label: 'Storage units' },
  links: { size: 'p_nom', unit: 'MW', label: 'Links' },
  stores: { size: 'e_nom', unit: 'MWh', label: 'Stores' },
  lines: { size: 's_nom', unit: 'MVA', label: 'Lines' },
  transformers: { size: 's_nom', unit: 'MVA', label: 'Transformers' },
};

const num = (v: unknown): number => {
  const n = Number(v);
  return Number.isFinite(n) ? n : 0;
};

export function CapacityTargetPanel({ model, onScaleCarrierCapacity, onStatus }: Props) {
  const [picked, setPicked] = usePersistedState<string>('ui:forge-captarget-component', '');
  const component = picked in COMPONENTS ? picked : '';
  const { size, unit, label } = COMPONENTS[component] ?? { size: 'p_nom', unit: 'MW', label: '' };
  // `?? []` would mint a new array every render on a model without the sheet,
  // invalidating every downstream memo; memoise so the identity is stable.
  const generators = useMemo(() => model[component] ?? [], [model, component]);
  const carriers = useMemo(
    () =>
      Array.from(new Set(generators.map((g) => String(g.carrier ?? '')).filter(Boolean))).sort(),
    [generators],
  );

  const [carrier, setCarrier] = usePersistedState<string>('ui:forge-captarget-carrier', '');
  const [target, setTarget] = usePersistedState<number | null>('ui:forge-captarget-mw', null);
  const [method, setMethod] = usePersistedState<Method | ''>('ui:forge-captarget-method', '');
  const [mode, setMode] = usePersistedState<Mode | ''>('ui:forge-captarget-mode', '');
  const [shares, setShares] = usePersistedState<Record<string, number>>('ui:forge:capacity-target:shares', {});
  const [busy, setBusy] = useState(false);

  const activeCarrier = carriers.includes(carrier) ? carrier : '';
  const carrierGens = useMemo(
    () => generators.filter((g) => String(g.carrier ?? '') === activeCarrier),
    [generators, activeCarrier],
  );
  const currentTotal = useMemo(
    () => carrierGens.reduce((s, g) => s + num(g[size]), 0),
    [carrierGens, size],
  );

  // Seed the custom per-unit editor from current p_nom whenever it opens or the
  // carrier changes; preserve any values the user has already typed.
  useEffect(() => {
    if (method !== 'custom') return;
    setShares((prev) => {
      const next: Record<string, number> = {};
      carrierGens.forEach((g) => {
        const name = String(g.name);
        next[name] = name in prev ? prev[name] : num(g[size]);
      });
      return next;
    });
  }, [method, activeCarrier, carrierGens, setShares, size]);

  const shareSum = useMemo(
    () => carrierGens.reduce((s, g) => s + num(shares[String(g.name)]), 0),
    [shares, carrierGens],
  );
  const customValid = method !== 'custom' || target === null || Math.abs(shareSum - target) <= 1e-6 * Math.max(1, target);
  const missing = missingOf({ component, carrier: activeCarrier, 'target capacity': target, distribute: method, 'write as': mode });
  const canApply = missing.length === 0 && carrierGens.length > 0 && customValid && !busy;

  const apply = async () => {
    if (!canApply || target === null || !method || !mode) return;
    setBusy(true);
    try {
      const r = await onScaleCarrierCapacity({
        carrier: activeCarrier,
        targetMw: target,
        method,
        mode,
        shares: method === 'custom' ? Object.fromEntries(carrierGens.map((g) => [String(g.name), num(shares[String(g.name)])])) : undefined,
        component,
      });
      onStatus(
        `${r.carrier}: ${r.before.toFixed(1)} → ${r.after.toFixed(1)} ${unit} ` +
          `(${r.method}, ${r.mode === 'cap' ? 'expansion limit' : 'fixed capacity'})` +
          (r.notes && r.notes.length ? ` — ${r.notes.join(' ')}` : ''),
      );
    } catch (e) {
      onStatus(e instanceof Error ? e.message : 'Capacity adjustment failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="forge-section">
      <header className="forge-section-header">
        <h3>Set carrier capacity target</h3>
        <p>
          Adjust a carrier's total capacity to a target and distribute it across its
          units. <b>Expansion limit</b> writes <code>{size}_max</code> (extendable — the
          solver builds up to the target); <b>fixed capacity</b> writes <code>{size}</code>
          (installed capacity equals the target). The original values are kept: another target for the
          carrier starts from them and replaces this one. The Log of the part that owns the
          units shows it and takes it back.
        </p>
      </header>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Component</label>
        <select className="forge-adjust-select" value={component} onChange={(e) => setPicked(e.target.value)}>
          <option value="">Select a component</option>
          {Object.entries(COMPONENTS).map(([sheet, c]) => <option key={sheet} value={sheet}>{c.label}</option>)}
        </select>
        {component && carriers.length === 0 && <span className="sg-setting-hint" style={{ margin: 0 }}>None with a carrier in this model.</span>}
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Carrier</label>
        <SearchableSelect
          className="forge-adjust-select"
          value={activeCarrier}
          placeholder="carrier"
          options={carriers.map((c) => ({
            value: c,
            label: `${c} (${generators.filter((g) => String(g.carrier ?? '') === c).length})`,
          }))}
          onChange={setCarrier}
        />
        {activeCarrier && <span className="sg-setting-hint" style={{ margin: 0 }}>
          {carrierGens.length} of {label.toLowerCase()} · currently {currentTotal.toFixed(1)} {unit}
        </span>}
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Target capacity ({unit})</label>
        <NumberDraftInput
          className="forge-number" min={0} step={100}
          value={target}
          onCommit={setTarget}
          style={{ width: 120 }}
        />
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Distribute</label>
        <select className="forge-adjust-select" value={method} onChange={(e) => setMethod(e.target.value as Method)}>
          <option value="">Select</option>
          <option value="proportional">Proportional to current capacity</option>
          <option value="equal">Equal across units</option>
          <option value="custom">User-defined per unit</option>
        </select>
      </div>

      <div className="sg-setting-row">
        <label className="sg-setting-label">Write as</label>
        <select className="forge-adjust-select" value={mode} onChange={(e) => setMode(e.target.value as Mode)}>
          <option value="">Select</option>
          <option value="cap">Expansion limit ({size}_max, extendable — up to target)</option>
          <option value="fix">Fixed capacity ({size} — exactly target)</option>
        </select>
      </div>

      {method === 'custom' && (
        <div className="forge-captarget-custom">
          {carrierGens.map((g) => {
            const name = String(g.name);
            return (
              <div className="forge-adjust-row" key={name}>
                <span className="sg-setting-label" style={{ minWidth: 160 }}>{name}</span>
                <NumberDraftInput
                  className="forge-number" min={0} step={10}
                  value={shares[name] ?? 0}
                  onCommit={(value) => setShares((prev) => ({ ...prev, [name]: value ?? 0 }))}
                  style={{ width: 110 }}
                />
                <span className="sg-setting-hint" style={{ margin: 0 }}>{unit}</span>
              </div>
            );
          })}
          <p className="sg-setting-hint" style={{ color: customValid ? undefined : 'var(--warning, #b45309)' }}>
            Per-unit total: {shareSum.toFixed(1)} {unit} {customValid ? '=' : '≠'} target {target === null ? 'not given' : `${target.toFixed(1)} ${unit}`}
          </p>
        </div>
      )}

      <div className="forge-adjust-actions">
        <button type="button" className="primary-button" onClick={apply} disabled={!canApply}>
          {busy ? 'Applying…' : `Set ${activeCarrier || 'carrier'} to ${target === null ? '…' : target.toFixed(0)} ${unit}`}
        </button>
        <Missing names={missing} />
      </div>
    </section>
  );
}
