/**
 * Solver section — HiGHS thread and algorithm settings.
 */
import React from 'react';
import { SolveAcceptance, SolverType } from 'features/core/settings/useSettings';
import { SETTINGS_CONFIG } from 'lib/constants';
import { NumberDraftInput } from 'shared/components/NumberDraftInput';
import type { AdvancedSolveOptions, CrossoverMode } from 'features/core/settings/logic/advancedSolve';
import { SolverAdvanced } from './SolverAdvanced';
import { RelaxMaintenancePanel } from 'features/model/temporal/RelaxMaintenancePanel';

const CROSSOVER_MODES: Array<{ value: CrossoverMode; label: string }> = [
  { value: 'on', label: 'On' },
  { value: 'off', label: 'Off' },
  { value: 'auto', label: 'Auto' },
];

export interface SolverSectionProps {
  /** The engine the project names. Only pypsa runs; an old project can still name one that is gone. */
  backend: string;
  onBackendChange: (v: string) => void;
  solverThreads: number;
  solverType: SolverType;
  solveAcceptance: SolveAcceptance;
  objectiveAutoScale: boolean;
  queuePollSeconds: number;
  advancedSolve?: AdvancedSolveOptions;
  onAdvancedSolveChange: (v: AdvancedSolveOptions) => void;
  onSolverThreadsChange: (v: number) => void;
  onSolverTypeChange: (v: SolverType) => void;
  onSolveAcceptanceChange: (v: SolveAcceptance) => void;
  onObjectiveAutoScaleChange: (v: boolean) => void;
  onQueuePollSecondsChange: (v: number) => void;
  /** Visible workbook steps read and write the session: push the working model first, pull it back after. */
  onSessionSync?: () => Promise<void>;
  onSessionReload?: () => Promise<void>;
}

export function SolverSection(props: SolverSectionProps) {
  const solverThreadOptions = SETTINGS_CONFIG.solverThreads.options;
  const solverTypes = SETTINGS_CONFIG.solverTypes as Array<{ value: SolverType; label: string }>;

  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Solver settings</h3>
        <p>The HiGHS configuration of the optimisation.</p>
      </header>
      {props.backend !== 'pypsa' && (
        <div className="sg-setting-row" role="status">
          <label className="sg-setting-label">Engine</label>
          <div className="sg-btn-row">
            <button type="button" className="tb-btn" onClick={() => props.onBackendChange('pypsa')}>Use PyPSA</button>
          </div>
          <p className="sg-setting-hint">
            This project is set to the engine &quot;{props.backend}&quot;, which Ragnarok does not have. A run is refused until
            the project uses PyPSA (least-cost dispatch, so other results). Its sheets and stored runs stay as they are.
          </p>
        </div>
      )}
      <div className="sg-setting-row">
        <label className="sg-setting-label">Threads</label>
        <div className="sg-btn-row">
          {solverThreadOptions.map((n) => (
            <button
              key={n}
              className={`tb-btn sg-solver-btn${props.solverThreads === n ? '' : ' tb-btn--muted'}`}
              onClick={() => props.onSolverThreadsChange(n)}
            >
              {n === 0 ? 'auto' : String(n)}
            </button>
          ))}
        </div>
        <p className="sg-setting-hint">auto = HiGHS uses all available cores.</p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Method</label>
        <div className="sg-btn-row">
          {solverTypes.map(({ value, label }) => (
            <button
              key={value}
              className={`tb-btn sg-solver-btn${props.solverType === value ? '' : ' tb-btn--muted'}`}
              onClick={() => props.onSolverTypeChange(value)}
            >
              {label}
            </button>
          ))}
        </div>
        <p className="sg-setting-hint">
          HiGHS is always the solver; this picks its LP method. <b>Auto</b> lets
          HiGHS choose the fastest one (recommended). Simplex / IPM / PDLP pin a
          specific method. <b>HiPO</b> is HiGHS's newer interior-point solver —
          excellent on large energy LPs, but only in HiGHS builds compiled with
          it; where it's absent it falls back to IPM automatically, so it's safe
          to pick anywhere. (MIP / unit-commitment runs ignore this choice.)
        </p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Crossover</label>
        <div className="sg-btn-row" role="group" aria-label="Crossover">
          {CROSSOVER_MODES.map(({ value, label }) => (
            <button
              key={value}
              aria-pressed={(props.advancedSolve?.crossover ?? 'on') === value}
              className={`tb-btn sg-solver-btn${(props.advancedSolve?.crossover ?? 'on') === value ? '' : ' tb-btn--muted'}`}
              onClick={() => props.onAdvancedSolveChange({ ...props.advancedSolve, crossover: value })}
            >
              {label}
            </button>
          ))}
        </div>
        <p className="sg-setting-hint">
          The step after an interior-point solve (IPM / HiPO, on HiGHS and
          TZ-HiGHS) that moves the solution to a vertex. It does nothing for
          simplex. <b>On</b> (default) always runs it. <b>Off</b> skips it, which
          can save much of the solve time on large models, but dispatch and
          prices can then be a mix between equally cheap optima. <b>Auto</b> runs
          it only when interior point ends without proving optimality.
        </p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Solution acceptance</label>
        <div className="sg-btn-row">
          {(SETTINGS_CONFIG.solveAcceptanceOptions as Array<{ value: SolveAcceptance; label: string }>).map(
            ({ value, label }) => (
              <button
                key={value}
                className={`tb-btn sg-solver-btn${props.solveAcceptance === value ? '' : ' tb-btn--muted'}`}
                onClick={() => props.onSolveAcceptanceChange(value)}
              >
                {label}
              </button>
            ),
          )}
        </div>
        <p className="sg-setting-hint">
          What counts as a successful solve. <b>Lenient</b> (recommended) accepts
          any solution the solver toolchain validated, including interior-point
          (IPM / HiPO) runs that finish without crossover and report
          condition=&apos;unknown&apos;. <b>Strict</b> requires
          condition=&apos;optimal&apos; — vertex-optimal solutions with exact
          shadow prices — and fails the run otherwise. Infeasible or unbounded
          models fail in both modes.
        </p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Auto-scale objective</label>
        <div className="sg-btn-row">
          {[
            { value: false, label: 'Off' },
            { value: true, label: 'On' },
          ].map(({ value, label }) => (
            <button
              key={label}
              className={`tb-btn sg-solver-btn${props.objectiveAutoScale === value ? '' : ' tb-btn--muted'}`}
              onClick={() => props.onObjectiveAutoScaleChange(value)}
            >
              {label}
            </button>
          ))}
        </div>
        <p className="sg-setting-hint">
          Passes HiGHS <code>user_objective_scale=-1</code> so a wide-ranging
          objective (costs spanning many orders of magnitude) is auto-scaled.
          <b>Results-neutral</b> — the reported objective is unscaled — and a
          no-op when already well-scaled, but it can markedly speed up simplex
          and PDLP on badly-scaled LPs. Recommended on.
        </p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Fixed limits as bounds</label>
        <div className="sg-btn-row" role="group" aria-label="Fixed limits as bounds">
          {[
            { value: false, label: 'Off' },
            { value: true, label: 'On' },
          ].map(({ value, label }) => (
            <button
              key={label}
              aria-pressed={!!props.advancedSolve?.fixedLimitsAsBounds === value}
              className={`tb-btn sg-solver-btn${!!props.advancedSolve?.fixedLimitsAsBounds === value ? '' : ' tb-btn--muted'}`}
              onClick={() => props.onAdvancedSolveChange({ ...props.advancedSolve, fixedLimitsAsBounds: value })}
            >
              {label}
            </button>
          ))}
        </div>
        <p className="sg-setting-hint">
          Saves solver memory on large models. The minimum and maximum output of
          units with a fixed capacity go to HiGHS as simple bounds instead of
          separate constraints. On one full-year model peak memory fell from
          19.2 to 10.7 GB with the same results; the solve is not faster. Where
          several solutions cost the same, the solver may return a different
          one. It applies to a single LP solve: rolling, pathway, stochastic,
          N-1, two-stage, iterative expansion and unit-commitment (integer) runs
          ignore it.
        </p>
      </div>
      <div className="sg-setting-row">
        <label className="sg-setting-label">Queue poll interval</label>
        <div className="sg-btn-row">
          <NumberDraftInput
            min={0.5}
            step={0.5}
            value={props.queuePollSeconds}
            emptyValue={props.queuePollSeconds}
            onCommit={(v) => props.onQueuePollSecondsChange(v)}
            style={{ width: 90 }}
          />
          <span className="sg-setting-hint" style={{ alignSelf: 'center' }}>seconds</span>
        </div>
        <p className="sg-setting-hint">
          How often the Queue tab refreshes <b>while a run is active</b> (live
          status + the "finished" notification). When the queue is idle it backs
          off automatically. Lower = snappier updates, more backend requests.
        </p>
      </div>
      <SolverAdvanced value={props.advancedSolve} onChange={props.onAdvancedSolveChange} />
      {props.onSessionSync && props.onSessionReload && (
        <div className="sg-setting-row">
          <label className="sg-setting-label">Relax maintenance (Force LP companion)</label>
          <p className="sg-setting-hint">
            Force LP and linearised unit commitment are refused for units that carry maintenance windows. This visible step sets
            maintainable to false on those generators, links and processes. Preview lists the rows; nothing is written until you apply.
          </p>
          <RelaxMaintenancePanel onSessionSync={props.onSessionSync} onSessionReload={props.onSessionReload} />
        </div>
      )}
    </section>
  );
}
