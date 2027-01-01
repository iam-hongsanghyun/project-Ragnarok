/**
 * One stochastic scenario row — name, weight, and a table of attribute
 * overrides (sheet · attribute · scope · op · value).
 */
import React from 'react';
import {
  StochasticScenarioConfig,
  StochasticScenarioOverride,
  WorkbookModel,
} from 'app/types';
import { PYPSA_COMPONENTS } from 'app/constants/pypsa_schema';
import { SearchableSelect } from 'app/components/SearchableSelect';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

/**
 * Attributes PyPSA >= 1.4 requires to be identical across scenarios (topology and
 * problem structure): offering them would end in a ConsistencyError at solve
 * time, so the backend rejects them with a 400 and the picker never lists them.
 * Mirrors `pypsa.constants.RE_INVARIANT_ATTRS` (the backend uses PyPSA's own).
 */
const SCENARIO_INVARIANT_ATTR =
  /^(?:bus\d*|type|[pse]_nom_(?:extendable|mod|set|opt)|committable|sign|carrier|weight|build_year|lifetime|active|(?:cyclic_)?delay\d*)$/;

export const isScenarioInvariantAttribute = (attribute: string): boolean =>
  SCENARIO_INVARIANT_ATTR.test(attribute);

/** `carriers.fuel_price` is not a PyPSA attribute: the fuel-costs module reads it (a multiplier or a value on a carrier's
 *  fuel price, applied to the fuel term only; the VOM is not scaled). */
const FUEL_PRICE_SHEET = 'carriers';
const FUEL_PRICE_ATTRIBUTE = 'fuel_price';

const overridableAttributes = (sheet: string | undefined): string[] =>
  sheet === FUEL_PRICE_SHEET ? [FUEL_PRICE_ATTRIBUTE] : (PYPSA_COMPONENTS.find((c) => c.sheet_name === sheet)?.input_static_attributes ?? [])
    .filter((a) => !isScenarioInvariantAttribute(a));

const OVERRIDABLE_SHEETS = PYPSA_COMPONENTS
  .filter((c) => !['snapshots', 'network', 'carriers'].includes(c.sheet_name) && overridableAttributes(c.sheet_name).length > 0)
  .map((c) => c.sheet_name)
  .concat([FUEL_PRICE_SHEET]);

interface Props {
  scenario: StochasticScenarioConfig;
  model: WorkbookModel;
  onUpdate: (patch: Partial<StochasticScenarioConfig>) => void;
  onRemove: () => void;
}

export function StochasticScenarioRow({ scenario, model, onUpdate, onRemove }: Props) {
  const setOverrides = (next: StochasticScenarioOverride[]) => onUpdate({ overrides: next });
  const addOverride = () => {
    const id = `ov_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    const firstSheet = OVERRIDABLE_SHEETS[0] ?? 'generators';
    const firstAttr = overridableAttributes(firstSheet)[0] ?? 'marginal_cost';
    setOverrides([
      ...scenario.overrides,
      { id, sheet: firstSheet, attribute: firstAttr, scopeType: 'all', scopeValue: '', operation: 'multiply', value: 1.0 },
    ]);
  };
  const updateOverride = (id: string, patch: Partial<StochasticScenarioOverride>) =>
    setOverrides(scenario.overrides.map((o) => (o.id === id ? { ...o, ...patch } : o)));
  const removeOverride = (id: string) =>
    setOverrides(scenario.overrides.filter((o) => o.id !== id));

  return (
    <div className="stochastic-scenario-row">
      <div className="sg-stochastic-row">
        <input
          className="sg-stochastic-name"
          type="text"
          value={scenario.name}
          onChange={(e) => onUpdate({ name: e.target.value })}
          placeholder="name"
        />
        <label className="sg-stochastic-field" title="Probability weight">
          <span>w</span>
          <NumberDraftInput
            step="0.05"
            min={0}
            value={scenario.weight}
            placeholder="needed"
            onCommit={(v) => onUpdate({ weight: v })}
          />
        </label>
        <span style={{ flex: 1, color: 'var(--muted)', fontSize: '0.78rem' }}>
          {scenario.overrides.length === 0
            ? 'no overrides — equal to baseline'
            : `${scenario.overrides.length} override${scenario.overrides.length === 1 ? '' : 's'}`}
        </span>
        <button className="gcc-del" onClick={onRemove} title="Remove scenario">x</button>
      </div>

      <div style={{ marginLeft: 12, marginTop: 4, marginBottom: 12 }}>
        <table className="constraints-table" style={{ marginBottom: 6 }}>
          <thead>
            <tr>
              <th>Sheet</th>
              <th>Attribute</th>
              <th>Scope</th>
              <th>Match</th>
              <th>Op</th>
              <th>Value</th>
              <th aria-label="actions" />
            </tr>
          </thead>
          <tbody>
            {scenario.overrides.length === 0 && (
              <tr>
                <td colSpan={7} style={{ color: 'var(--muted)', textAlign: 'center', padding: '8px 0', fontStyle: 'italic' }}>
                  No overrides yet — solver sees the baseline values for this scenario.
                </td>
              </tr>
            )}
            {scenario.overrides.map((o) => {
              const attrOptions = overridableAttributes(o.sheet);
              const sheetRows = (model[o.sheet] ?? []) as Array<Record<string, unknown>>;
              const matchOptions = o.scopeType === 'name' || (o.scopeType === 'carrier' && o.sheet === FUEL_PRICE_SHEET)
                ? Array.from(new Set(sheetRows.map((r) => String(r.name ?? '').trim()).filter(Boolean)))
                : o.scopeType === 'carrier'
                  ? Array.from(new Set(sheetRows.map((r) => String(r.carrier ?? '').trim()).filter(Boolean)))
                  : [];
              return (
                <tr key={o.id}>
                  <td>
                    <SearchableSelect
                      className="constraints-cell-input"
                      value={o.sheet}
                      options={OVERRIDABLE_SHEETS}
                      onChange={(nextSheet) => {
                        const nextAttr = overridableAttributes(nextSheet)[0] ?? o.attribute;
                        updateOverride(o.id, { sheet: nextSheet, attribute: nextAttr, scopeValue: '' });
                      }}
                    />
                  </td>
                  <td>
                    <SearchableSelect
                      className="constraints-cell-input"
                      value={o.attribute}
                      options={attrOptions}
                      onChange={(v) => updateOverride(o.id, { attribute: v })}
                    />
                  </td>
                  <td>
                    <SearchableSelect
                      className="constraints-cell-input"
                      value={o.scopeType}
                      options={[
                        { value: 'all', label: 'all rows' },
                        { value: 'name', label: 'by name' },
                        { value: 'carrier', label: 'by carrier' },
                      ]}
                      onChange={(v) => updateOverride(o.id, { scopeType: v as 'all' | 'name' | 'carrier', scopeValue: '' })}
                    />
                  </td>
                  <td>
                    {o.scopeType === 'all' ? (
                      <span style={{ color: 'var(--muted)', fontStyle: 'italic' }}>—</span>
                    ) : matchOptions.length === 0 ? (
                      <span style={{ color: 'var(--muted)', fontStyle: 'italic' }}>
                        no {o.scopeType}s
                      </span>
                    ) : (
                      <SearchableSelect
                        className="constraints-cell-input"
                        value={o.scopeValue}
                        options={matchOptions}
                        placeholder={`— pick ${o.scopeType} —`}
                        onChange={(v) => updateOverride(o.id, { scopeValue: v })}
                      />
                    )}
                  </td>
                  <td>
                    <SearchableSelect
                      className="constraints-cell-input"
                      value={o.operation}
                      options={[
                        { value: 'multiply', label: '×' },
                        { value: 'set', label: '=' },
                      ]}
                      onChange={(v) => updateOverride(o.id, { operation: v as 'multiply' | 'set' })}
                    />
                  </td>
                  <td>
                    <NumberDraftInput
                      className="constraints-cell-input constraints-cell-input--num"
                      value={o.value}
                      placeholder="needed"
                      step="0.1"
                      onCommit={(v) => updateOverride(o.id, { value: v })}
                    />
                  </td>
                  <td>
                    <button className="gcc-del" onClick={() => removeOverride(o.id)} title="Delete override">×</button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <button className="tb-btn" style={{ fontSize: '0.85rem' }} onClick={addOverride}>+ Add override</button>
      </div>
    </div>
  );
}
