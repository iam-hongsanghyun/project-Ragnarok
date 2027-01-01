/**
 * Thresholds section: one number box per threshold (app/project_settings/logic/thresholds). A blank box takes the value shown in grey.
 */
import React from 'react';
import { THRESHOLD_FIELDS, withThreshold, type Thresholds } from 'app/project_settings/logic/thresholds';
import { NullableNumberInput } from 'app/run_settings/OptionRow';

export interface ThresholdsSectionProps {
  thresholds?: Thresholds;
  onThresholdsChange: (v: Thresholds) => void;
}

export function ThresholdsSection({ thresholds, onThresholdsChange }: ThresholdsSectionProps) {
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Thresholds</h3>
        <p>
          Where a check of a run or of the model speaks up, and the terms of the automatic price of stored energy.
          A blank box takes the value shown in grey. The thresholds are saved in the project.
        </p>
      </header>
      {THRESHOLD_FIELDS.map((f) => (
        <div key={f.key} className="sg-setting-row">
          <label className="sg-setting-label" htmlFor={`rs-${f.key}`}>{f.label}{f.unit ? ` (${f.unit})` : ''}</label>
          <div className="sg-btn-row">
            <NullableNumberInput
              id={`rs-${f.key}`} min={0} placeholder={String(f.start)} value={thresholds?.[f.key]}
              onChange={(v) => onThresholdsChange(withThreshold(thresholds, f.key, v))}
            />
          </div>
          <p className="sg-setting-hint">{f.hint}</p>
        </div>
      ))}
    </section>
  );
}
