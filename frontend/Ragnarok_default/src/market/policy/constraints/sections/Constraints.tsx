/**
 * Constraints sections, split into two Settings nav entries:
 *  - Standard Constraints: the custom-solver table + native PyPSA
 *    `global_constraints` table. The growth limits of the carriers are in Expansion; here is the way to them.
 *  - Advanced Constraints: the free-text constraint code box, the read-only
 *    applied-constraints list, and the constraints the model carries as sheets
 *    (hourly group floors / caps, period budgets).
 */
import React from 'react';
import { EXPANSION_PLACES } from 'app/expansion/places';
import { AppliedConstraint, CustomConstraint, GridRow, PathwayConfig, Primitive, WorkbookModel } from 'app/types';
import { generatorCarriers } from 'market/policy/constraints/logic/custom';
import { GlobalConstraintsSection as CustomConstraintsEditor } from 'market/policy/constraints/GlobalConstraintsSection';
import { GlobalConstraintsTableEditor } from './Constraints/GlobalConstraintsTableEditor';
import { CustomDslSection } from 'market/policy/constraints/CustomDslSection';
import { SheetConstraintsSection } from 'market/policy/constraints/SheetConstraintsSection';

export interface ConstraintsSectionProps {
  /** Open an item of the menu. */
  onNavigate: (section: string) => void;
  model: WorkbookModel;
  pathwayConfig: PathwayConfig;
  constraints: CustomConstraint[];
  onConstraintsChange: (next: CustomConstraint[]) => void;
  customDsl: string;
  onCustomDslChange: (text: string) => void;
  appliedConstraints?: AppliedConstraint[];
  onUpdateRow: (sheet: 'global_constraints', rowIndex: number, key: string, value: Primitive) => void;
  onAddRow: (sheet: 'global_constraints') => void;
  onDeleteRow: (sheet: 'global_constraints', rowIndex: number) => void;
}

// Reserved carrier columns that are metadata, not numeric attributes you can
// weight a global constraint by. Everything else on the carriers sheet is
// fair game for `primary_energy` constraints.
const CARRIER_META_COLS = new Set(['name', 'color', 'nice_name', 'renewable']);

export function StandardConstraintsSection(props: ConstraintsSectionProps) {
  const carriers = Array.from(
    new Set(props.model.carriers.map((c) => String(c.name ?? '')).filter(Boolean)),
  );
  // Only these can bind a custom carrier constraint (see generatorCarriers).
  const genCarriers = generatorCarriers(props.model);
  // Numeric columns on the carriers sheet (co2_emissions, max_growth, …)
  // are the valid `carrier_attribute` choices for `primary_energy` rows.
  const carrierAttributes = Array.from(
    new Set(
      props.model.carriers
        .flatMap((row) => Object.keys(row))
        .filter((key) => !CARRIER_META_COLS.has(key)),
    ),
  );
  const busNames = Array.from(
    new Set((props.model.buses ?? []).map((b) => String(b.name ?? '')).filter(Boolean)),
  );
  const investmentPeriods = props.pathwayConfig.enabled
    ? props.pathwayConfig.periods.map((p) => p.period)
    : [];
  const globalRows = (props.model.global_constraints ?? []) as GridRow[];
  return (
    <>
      <section className="constraints-workspace-section">
        <header className="constraints-workspace-section-header">
          <h3>Custom solver constraints</h3>
          <p>Applied as <code>linopy</code> constraints during the solve. Add custom rows for caps and floors that aren't expressible in the native <code>global_constraints</code> sheet.</p>
        </header>
        <CustomConstraintsEditor
          constraints={props.constraints}
          // Generator carriers, NOT the carriers sheet: the solver resolves a
          // carrier constraint against `generators.carrier`, so offering sheet-only
          // carriers (e.g. "AC") would silently produce constraints it drops.
          carriers={genCarriers}
          onChange={props.onConstraintsChange}
        />
      </section>
      <div className="sg-setting-divider" style={{ margin: '24px 0' }} />
      <section className="constraints-workspace-section">
        <header className="constraints-workspace-section-header">
          <h3>PyPSA <code>global_constraints</code> sheet</h3>
          <p>Native PyPSA constraints that flow through the generic import path and persist as rows in the <code>global_constraints</code> workbook sheet.</p>
        </header>
        <GlobalConstraintsTableEditor
          rows={globalRows}
          carriers={carriers}
          carrierAttributes={carrierAttributes}
          busNames={busNames}
          investmentPeriods={investmentPeriods}
          pathwayEnabled={props.pathwayConfig.enabled}
          onAdd={() => props.onAddRow('global_constraints')}
          onDelete={(rowIndex) => props.onDeleteRow('global_constraints', rowIndex)}
          onSet={(rowIndex, key, value) => props.onUpdateRow('global_constraints', rowIndex, key, value)}
        />
      </section>
      <div className="sg-setting-divider" style={{ margin: '24px 0' }} />
      <section className="constraints-workspace-section">
        <header className="constraints-workspace-section-header">
          <h3>Carrier growth limits</h3>
          <p>New capacity per investment period is limited with the part its carrier belongs to.</p>
        </header>
        <div className="sg-btn-row">
          {EXPANSION_PLACES.map((p) => <button key={p.item} type="button" className="tb-btn" onClick={() => props.onNavigate(p.item)}>{p.label}</button>)}
        </div>
      </section>
    </>
  );
}

export function AdvancedConstraintsSection(props: ConstraintsSectionProps) {
  return (
    <>
      <CustomDslSection
        customDsl={props.customDsl}
        onCustomDslChange={props.onCustomDslChange}
        appliedConstraints={props.appliedConstraints}
      />
      <div className="sg-setting-divider" style={{ margin: '24px 0' }} />
      <SheetConstraintsSection model={props.model} />
    </>
  );
}
