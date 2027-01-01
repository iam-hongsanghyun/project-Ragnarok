/**
 * Two-stage sizing: size capacities on the LP relaxation, fix them, re-solve the dispatch (`options.twoStage`).
 */
import React from 'react';
import type { AdvancedSolveOptions } from 'app/project_settings/logic/advancedSolve';
import { OnOff, OptionRow, useOptionFields } from 'settings/sections/OptionRow';

export interface TwoStageSectionProps {
  advancedSolve?: AdvancedSolveOptions;
  onAdvancedSolveChange: (v: AdvancedSolveOptions) => void;
}

export function TwoStageSection({ advancedSolve, onAdvancedSolveChange }: TwoStageSectionProps) {
  const fields = useOptionFields('options.twoStage');
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Two-stage sizing</h3>
        <p>Capacities are sized on the relaxed problem and fixed; the dispatch is then solved with them.</p>
      </header>
      <OptionRow label="Two-stage sizing" field={fields['options.twoStage.enabled']}>
        <OnOff value={!!advancedSolve?.twoStage} onChange={(on) => onAdvancedSolveChange({ ...advancedSolve, twoStage: on || undefined })} />
      </OptionRow>
    </section>
  );
}
