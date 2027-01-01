/**
 * Limits section: one number box per limit (app/project_settings/logic/limits). Blank = no limit, and every box starts blank.
 */
import React from 'react';
import { LIMIT_FIELDS, withLimit, type Limits } from 'app/project_settings/logic/limits';
import { NullableNumberInput } from 'app/run_settings/OptionRow';

export interface LimitsSectionProps {
  limits?: Limits;
  onLimitsChange: (v: Limits) => void;
}

export function LimitsSection({ limits, onLimitsChange }: LimitsSectionProps) {
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Limits</h3>
        <p>
          Nothing is limited while a box is blank. Enter a number to keep a study or request
          from growing past it. The limits are saved in the project.
        </p>
      </header>
      {LIMIT_FIELDS.map((f) => (
        <div key={f.key} className="sg-setting-row">
          <label className="sg-setting-label" htmlFor={`rs-${f.key}`}>{f.label} ({f.unit})</label>
          <div className="sg-btn-row">
            <NullableNumberInput
              id={`rs-${f.key}`} min={1} step={1} placeholder="no limit" value={limits?.[f.key]}
              onChange={(v) => onLimitsChange(withLimit(limits, f.key, v))}
            />
          </div>
          <p className="sg-setting-hint">{f.hint}</p>
        </div>
      ))}
    </section>
  );
}
