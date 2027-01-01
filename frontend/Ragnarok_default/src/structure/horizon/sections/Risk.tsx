/**
 * Risk (CVaR) — a Solve option kept in the advanced solve settings.
 *
 * In stochastic mode PyPSA weighs the worst share of scenario probability next to the expected cost
 * (`options.riskPreference {alpha, omega}`); the backend refuses it without at least two weighted scenarios.
 * The section keeps the id `riskTwoStage`, which saved projects name.
 *
 * Labels' units and help text come from the run-options reference.
 */
import React from 'react';
import type { StochasticConfig } from 'app/types';
import type { AdvancedSolveOptions } from 'app/project_settings/logic/advancedSolve';
import { NullableNumberInput, OnOff, OptionRow, useOptionFields } from 'settings/sections/OptionRow';

export interface RiskSectionProps {
  advancedSolve?: AdvancedSolveOptions;
  onAdvancedSolveChange: (v: AdvancedSolveOptions) => void;
  stochasticConfig: StochasticConfig;
}

export function RiskSection({ advancedSolve, onAdvancedSolveChange, stochasticConfig }: RiskSectionProps) {
  const adv = advancedSolve ?? {};
  const set = (patch: Partial<AdvancedSolveOptions>) => onAdvancedSolveChange({ ...adv, ...patch });
  const risk = adv.riskPreference;
  const alphaFields = useOptionFields('options.riskPreference');
  const stochasticReady = stochasticConfig.enabled && stochasticConfig.scenarios.length >= 2;

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Risk (CVaR)</h3>
        <p>
          Stochastic planning minimises the expected cost over the weighted scenarios. A CVaR preference also weighs the
          worst scenarios, so the investment hedges tail risk.
        </p>
      </header>

      <OptionRow label="CVaR risk preference" field={alphaFields['options.riskPreference']}>
        <OnOff value={!!risk} onChange={(on) => set({ riskPreference: on ? { alpha: null, omega: null } : undefined })} offLabel="Risk-neutral" onLabel="CVaR" />
      </OptionRow>
      {risk && !stochasticReady && (
        <p className="sg-setting-hint" role="alert">
          CVaR needs stochastic mode with at least two weighted scenarios (Settings, Stochastic); the run is refused otherwise.
        </p>
      )}
      {risk && (
        <>
          <OptionRow label="Confidence level alpha" field={alphaFields['options.riskPreference.alpha']} htmlFor="rs-cvar-alpha">
            <NullableNumberInput
              id="rs-cvar-alpha" min={0.01} max={0.99} step={0.01} value={risk.alpha} placeholder="needed"
              onChange={(n) => { if (n === null || (n > 0 && n < 1)) set({ riskPreference: { ...risk, alpha: n } }); }}
            />
          </OptionRow>
          <OptionRow label="CVaR weight omega" field={alphaFields['options.riskPreference.omega']} htmlFor="rs-cvar-omega">
            <NullableNumberInput
              id="rs-cvar-omega" min={0} max={1} step={0.05} value={risk.omega} placeholder="needed"
              onChange={(n) => { if (n === null || (n >= 0 && n <= 1)) set({ riskPreference: { ...risk, omega: n } }); }}
            />
          </OptionRow>
        </>
      )}
    </section>
  );
}
