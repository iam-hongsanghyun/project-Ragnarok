/**
 * Tabular editor for PyPSA native `global_constraints` rows.
 *
 * Schema-driven and fully user-definable: the column set comes straight from
 * the PyPSA `global_constraints` schema (no hardcoded type/attribute lists),
 * and every field is free-form with inline `<datalist>` suggestions sourced
 * from the model. PyPSA accepts arbitrary `type` / `carrier_attribute` values
 * and silently ignores ones it doesn't recognise, so we suggest rather than
 * restrict. Only `sense` is a strict dropdown (PyPSA allows exactly <=, ==, >=).
 */
import React from 'react';
import { GridRow, Primitive } from 'app/types';
import { stringValue } from 'app/utils/helpers';
import { globalConstraintHints, TYPE_DESCRIPTION, type ConstraintHintContext } from 'market/policy/constraints/logic/globalConstraintHints';
import { getOrderedInputAttributes } from 'app/constants/pypsa_schema';
import { SearchableSelect } from 'app/components/SearchableSelect';
import { NumberDraftInput } from 'app/components/NumberDraftInput';

// PyPSA's five recognised constraint types — offered as suggestions only.
const TYPE_SUGGESTIONS = [
  'primary_energy',
  'operational_limit',
  'tech_capacity_expansion_limit',
  'transmission_volume_expansion_limit',
  'transmission_expansion_cost_limit',
];

const NATIVE_SENSES = ['<=', '==', '>='] as const;

interface Props {
  rows: GridRow[];
  /** Carrier names from the carriers sheet (model.carriers[].name). */
  carriers: string[];
  /** Numeric column names on the carriers sheet (e.g. co2_emissions). */
  carrierAttributes: string[];
  /** Bus names from the buses sheet (model.buses[].name). */
  busNames: string[];
  /** Configured investment periods (pathway periods); empty in single-period mode. */
  investmentPeriods: number[];
  /** Whether the run is multi-period; drives the investment_period hints. */
  pathwayEnabled: boolean;
  onAdd: () => void;
  onDelete: (rowIndex: number) => void;
  onSet: (rowIndex: number, key: string, value: Primitive) => void;
}

export function GlobalConstraintsTableEditor({
  rows,
  carriers,
  carrierAttributes,
  busNames,
  investmentPeriods,
  pathwayEnabled,
  onAdd,
  onDelete,
  onSet,
}: Props) {
  // Columns come from the schema, so any attribute PyPSA adds shows up here
  // automatically. `name` is rendered first as the required key column.
  const attrs = getOrderedInputAttributes('global_constraints');

  if (rows.length === 0) {
    return (
      <div className="constraints-empty">
        <p>No global constraints yet. Add one below to cap primary energy, transmission expansion, or other PyPSA-native limits.</p>
        <button className="tb-btn" onClick={onAdd}>+ Add global constraint</button>
      </div>
    );
  }

  // carrier_attribute can be either a carriers-sheet column (primary_energy) or
  // a carrier name (the limit types) or comma-separated carriers (transmission),
  // so suggest the union and let the user type whatever they need.
  const carrierAttrSuggestions = Array.from(new Set([...carrierAttributes, ...carriers]));
  const hintCtx: ConstraintHintContext = { carriers, carrierAttributes, investmentPeriods, pathwayEnabled };

  return (
    <div className="constraints-table-wrap">
      <datalist id="gc-period-options">
        {investmentPeriods.map((p) => (<option key={p} value={p} />))}
      </datalist>

      <table className="constraints-table">
        <thead>
          <tr>
            {attrs.map((attr) => (
              <th key={attr.attribute} title={attr.description}>
                {attr.attribute}
              </th>
            ))}
            <th>hints</th>
            <th aria-label="actions" />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {attrs.map((attr) => (
                <td key={attr.attribute}>
                  {renderField(attr.attribute, row, i, onSet, carrierAttrSuggestions, busNames)}
                </td>
              ))}
              <td className="gc-hints" data-gc-hints={i}>
                {(() => {
                  const hints = globalConstraintHints(row, hintCtx);
                  const desc = TYPE_DESCRIPTION[stringValue(row.type) || 'primary_energy'];
                  return (
                    <>
                      {hints.map((h, k) => (
                        <div key={k} className={`gc-hint gc-hint--${h.severity}`}>{h.severity === 'error' ? 'Error: ' : 'Warning: '}{h.message}</div>
                      ))}
                      {desc && <div className="sg-setting-hint">{desc}</div>}
                    </>
                  );
                })()}
              </td>
              <td>
                <button className="gcc-del" onClick={() => onDelete(i)} title="Delete row">x</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="tb-btn" style={{ marginTop: 12 }} onClick={onAdd}>+ Add global constraint</button>
    </div>
  );
}

function renderField(
  key: string,
  row: GridRow,
  i: number,
  onSet: (rowIndex: number, key: string, value: Primitive) => void,
  carrierAttrSuggestions: string[],
  busNames: string[],
): React.ReactNode {
  if (key === 'sense') {
    return (
      <SearchableSelect
        className="constraints-cell-input"
        value={stringValue(row.sense) || '<='}
        options={[...NATIVE_SENSES]}
        onChange={(v) => onSet(i, 'sense', v)}
      />
    );
  }

  if (key === 'constant') {
    return (
      <NumberDraftInput
        className="constraints-cell-input constraints-cell-input--num"
        value={row.constant === undefined || row.constant === null || row.constant === '' ? null : Number(row.constant)}
        whenEmpty={0}
        onCommit={(v) => onSet(i, 'constant', v ?? '')}
      />
    );
  }

  if (key === 'investment_period') {
    const raw = row.investment_period;
    const value = raw === undefined || raw === null || raw === '' ? '' : String(raw);
    return (
      <input
        type="text"
        inputMode="numeric"
        list="gc-period-options"
        className="constraints-cell-input"
        value={value}
        placeholder="all"
        onChange={(e) => {
          const v = e.target.value.trim();
          if (Number.isFinite(Number(v))) onSet(i, 'investment_period', v === '' ? '' : Number(v)); // letters are not taken
        }}
      />
    );
  }

  // type, carrier_attribute and bus: searchable dropdowns (free text allowed).
  if (key === 'type' || key === 'carrier_attribute' || key === 'bus') {
    const options =
      key === 'type' ? TYPE_SUGGESTIONS :
      key === 'carrier_attribute' ? carrierAttrSuggestions :
      busNames;
    return (
      <SearchableSelect
        className="constraints-cell-input"
        value={stringValue(row[key])}
        options={options}
        placeholder="—"
        onChange={(v) => onSet(i, key, v)}
      />
    );
  }

  // name (free text).
  return (
    <input
      className="constraints-cell-input"
      value={stringValue(row[key])}
      placeholder={key === 'name' ? 'name' : '—'}
      onChange={(e) => onSet(i, key, e.target.value)}
    />
  );
}
