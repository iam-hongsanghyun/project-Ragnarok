/**
 * Sampling section — a test run of N blocks of B snapshots whose weightings represent the whole window.
 */
import React from 'react';
import type { PathwayConfig, SamplingConfig } from 'app/types';
import { NumberDraftInput } from 'app/components/NumberDraftInput';
import { computeSamplingPreview, missingSampling } from 'market/structure/horizon/logic/sampling';

export interface SamplingSectionProps {
  pathwayConfig: PathwayConfig;
  snapshotStart: number;
  snapshotEnd: number;
  samplingConfig: SamplingConfig;
  onSamplingConfigChange: (config: SamplingConfig) => void;
}

export function SamplingSection(props: SamplingSectionProps) {
  return (
    <section className="constraints-workspace-section">
      <header className="constraints-workspace-section-header">
        <h3>Sampled blocks</h3>
        <p>A test run on a part of the simulation window, weighted to represent all of it.</p>
      </header>
      <SamplingRow {...props} windowSteps={props.snapshotEnd - props.snapshotStart} />
    </section>
  );
}

/** Sampled-blocks test run: solve N disjoint blocks of B snapshots, weighted
 *  so totals represent the full window. Disabled under pathway mode (the
 *  backend also rejects the combination). */
function SamplingRow(props: SamplingSectionProps & { windowSteps: number }) {
  const cfg = props.samplingConfig;
  const patch = (next: Partial<SamplingConfig>) =>
    props.onSamplingConfigChange({ ...cfg, ...next });
  const preview = computeSamplingPreview(props.windowSteps, cfg);
  const summary = !cfg.enabled
    ? 'off — the full window is solved contiguously'
    : !preview
      ? `enter ${missingSampling(cfg).join(', ')}`
    : cfg.mode === 'average'
      ? `${preview.blockCount} period(s) averaged into one ${cfg.blockSize}-step profile · ${preview.sampledSnapshots} steps solved · weight ×${preview.scale.toFixed(2)}`
      : `${preview.blockCount} block(s) · ${preview.sampledSnapshots} of ${props.windowSteps} steps solved · weight ×${preview.scale.toFixed(2)}`;

  if (props.pathwayConfig.enabled) {
    return (
      <div className="sg-setting-row">
        <label className="sg-setting-label">Sampling (test run)</label>
        <div className="rolling-summary">Not available in pathway mode — periods already define the horizon.</div>
      </div>
    );
  }

  return (
    <div className="sg-setting-row">
      <label className="sg-setting-label">Sampling (test run) — {summary}</label>
      <div className="sg-btn-row">
        <button
          className={`tb-btn sg-solver-btn${!cfg.enabled ? '' : ' tb-btn--muted'}`}
          onClick={() => patch({ enabled: false })}
        >
          Contiguous window
        </button>
        <button
          className={`tb-btn sg-solver-btn${cfg.enabled ? '' : ' tb-btn--muted'}`}
          onClick={() => patch({ enabled: true })}
        >
          Sampled blocks
        </button>
      </div>
      {cfg.enabled && (
        <>
          <div className="sg-btn-row">
            <button
              className={`tb-btn sg-solver-btn${cfg.mode === 'count' ? '' : ' tb-btn--muted'}`}
              onClick={() => patch({ mode: 'count' })}
            >
              N equal blocks
            </button>
            <button
              className={`tb-btn sg-solver-btn${cfg.mode === 'gap' ? '' : ' tb-btn--muted'}`}
              onClick={() => patch({ mode: 'gap' })}
            >
              Block + gap
            </button>
            <button
              className={`tb-btn sg-solver-btn${cfg.mode === 'average' ? '' : ' tb-btn--muted'}`}
              onClick={() => patch({ mode: 'average' })}
            >
              Averaged profile
            </button>
          </div>
          <div className="sg-window-inputs">
            <label>
              Block size (snapshots)
              <NumberDraftInput
                min={1}
                max={props.windowSteps}
                value={cfg.blockSize}
                integer
                onCommit={(blockSize) => patch({ blockSize })}
              />
            </label>
            {cfg.mode === 'count' && (
              <label>
                Blocks
                <NumberDraftInput
                  min={1}
                  max={Math.max(1, Math.floor(props.windowSteps / Math.max(1, cfg.blockSize ?? 1)))}
                  value={cfg.blockCount}
                  integer
                  onCommit={(blockCount) => patch({ blockCount })}
                />
              </label>
            )}
            {cfg.mode === 'gap' && (
              <label>
                Gap (snapshots)
                <NumberDraftInput
                  min={0}
                  max={props.windowSteps}
                  value={cfg.gapSnapshots}
                  integer
                  onCommit={(gapSnapshots) => patch({ gapSnapshots })}
                />
              </label>
            )}
          </div>
          <label className="sg-setting-label">Start-up and shut-down costs</label>
          <div className="sg-btn-row">
            <button
              className={`tb-btn sg-solver-btn${cfg.scaleStartUpCosts !== false ? '' : ' tb-btn--muted'}`}
              onClick={() => patch({ scaleStartUpCosts: undefined })}
            >
              Scaled to the window
            </button>
            <button
              className={`tb-btn sg-solver-btn${cfg.scaleStartUpCosts === false ? '' : ' tb-btn--muted'}`}
              onClick={() => patch({ scaleStartUpCosts: false })}
            >
              As written
            </button>
          </div>
          <p className="sg-setting-hint">
            PyPSA charges start_up_cost and shut_down_cost of committable units once per event, unweighted. Scaled (the default)
            multiplies them by the factor that makes the sampled blocks represent the full window, like every other cost; the run
            notes declare it. As written charges only the events inside the sampled blocks.
          </p>
          {preview && <div className="rolling-summary">
            {cfg.mode === 'average'
              ? 'Every period of the window is averaged into one synthetic profile: annual '
                + 'energy totals are exact, but averaging smooths peaks — curtailment, storage '
                + 'value and scarcity prices will be underestimated. Screening tool only.'
              : 'Totals (energy, cost, emissions, constraint budgets) are scaled to represent '
                + 'the full window. Storage and ramping stitch across block boundaries — use as '
                + 'a fast preview, not for storage sizing or peak adequacy.'}
          </div>}
        </>
      )}
    </div>
  );
}
