/**
 * The run box. First page: the one thing the run solves (`ChoicePage`). Second page: the conditions of that solve, and the buttons that start it.
 * Both have Cancel, which starts nothing and changes no setting: what is set here is a draft (`useRunBox`) until a run is started, queued
 * or stored as a scenario, and what it switches on holds for that run only. The values of the ways and studies are entered on their own pages.
 */
import React from 'react';
import type { PathwayConfig, RollingHorizonConfig, SamplingConfig } from 'app/types';
import { computeSamplingPreview } from 'app/run_settings/logic/sampling';
import { RESOLUTION_CHOICES_HOURS, type WorkbookResolution } from 'app/workbook/resolution';
import { ChoicePage } from './ChoicePage';
import { ConditionRows } from './ConditionRows';
import { FlowConditions } from './FlowConditions';
import { hasOwnSettings, type RunAction, type RunStart } from 'app/run_settings/logic/runChoice';
import type { RunBox } from './useRunBox';

/** The settings of the project that the second page sums up, with the choice over them. */
export interface RunConditions {
  activeScenarioLabel: string | null;
  activeConstraintCount: number;
  snapshotStart: number;
  snapshotEnd: number;
  pathwayConfig: PathwayConfig;
  rollingConfig: RollingHorizonConfig;
  samplingConfig: SamplingConfig;
}

export interface RunDialogProps {
  box: RunBox;
  conditions: RunConditions;
  /** The workbook's resolution (weighting of its snapshots); changed only by the visible Resample transform. */
  resolution?: WorkbookResolution;
  /** Resample the working workbook to `hours` (writes snapshots, weightings and series; Model → Time → Temporal clustering). */
  onApplyResolution?: (hours: number) => Promise<void> | void;
  /** Open the page that holds an item. */
  onOpenItem: (item: string) => void;
  /** Start the run by the way its choice has. */
  onRun: (start: RunStart) => void;
  /** Park the run as staged; the user activates it later. */
  onQueueNext: (start: RunStart) => void;
  /** Save the run as a named scenario (compare and batch-run them from Run → Scenarios → Scenarios). */
  onAddScenario: (start: RunStart) => void;
  /** Write the problem this run would hand the solver to an LP file and download it, without solving. */
  onExportLp: (start: RunStart) => void;
  /** An export is in progress (the button is disabled). */
  exportLpBusy?: boolean;
}

/** The windows of a rolling run in a few words. */
function rollingLabel(config: RollingHorizonConfig): string {
  if (config.window === 'month') return 'Rolling by calendar month';
  if (config.horizonSnapshots === null || config.overlapSnapshots === null) return 'Rolling: enter the window and the overlap';
  return config.horizonHours != null ? `Rolling ${config.horizonHours}h / ${config.overlapHours ?? 0}h overlap` : `Rolling ${config.horizonSnapshots}/${config.overlapSnapshots} snapshots`;
}

const ACTION_NAMES: Record<RunAction, string> = {
  dryRun: 'Dry run', forceLp: 'Force LP', exportLp: 'Export LP', queueNext: 'Queue next Run', scenario: 'Add as Scenario',
};

export function RunDialog(props: RunDialogProps) {
  const { box, onOpenItem } = props;
  if (!box.open) return null;
  const choice = box.row?.label ?? 'Run configuration';
  /** A page of the app is opened instead; the draft is dropped as with Cancel. */
  const openItem = (item: string) => { box.close(); onOpenItem(item); };
  return (
    <div className="modal-backdrop" onClick={box.close}>
      <div className="modal-card run-config" role="dialog" aria-label={box.page === 'choice' ? 'What to run' : choice} onClick={(e) => e.stopPropagation()}>
        <div className="validation-report">
          <div className="validation-report-header">
            <div>
              <p className="eyebrow">{box.page === 'choice' ? 'Run: 1 of 2' : 'Run: 2 of 2'}</p>
              <h2>{box.page === 'choice' ? 'What to run' : choice}</h2>
            </div>
          </div>
          {box.page === 'choice' ? <ChoicePage box={box} onOpenItem={openItem} /> : <Conditions {...props} onOpenItem={openItem} />}
        </div>
        {box.page === 'choice' ? (
          <div className="modal-actions">
            <button className="secondary-button" onClick={box.close}>Cancel</button>
            <button className="run-button" data-tour="run-next" disabled={!box.canGoOn} onClick={() => box.setPage('conditions')}>Next</button>
          </div>
        ) : <Actions {...props} />}
      </div>
    </div>
  );
}

function Conditions({ box, conditions, resolution, onApplyResolution, onOpenItem }: RunDialogProps) {
  const { activeScenarioLabel, activeConstraintCount, snapshotStart, snapshotEnd, pathwayConfig, rollingConfig, samplingConfig } = conditions;
  const without = box.row?.without ?? {};
  const pathwayEnabled = pathwayConfig.enabled;
  const rollingEnabled = rollingConfig.enabled;
  const samplingPreview = samplingConfig.enabled && !pathwayEnabled && !rollingEnabled
    ? computeSamplingPreview(Math.max(0, snapshotEnd - snapshotStart), samplingConfig)
    : null;
  const absent = (Object.entries(without) as [RunAction, string][]);
  const { list } = box;
  // What no row below says.
  const said = new Set(list ? [...list.how, ...list.add].filter((r) => box.chosen.includes(r.id)).flatMap((r) => r.reasons) : []);
  const problems = box.error ? [box.error] : list && !box.pending && !list.ok ? list.reasons.filter((r) => !said.has(r)) : [];
  // Said where the button is that it holds back: the row that says why may be out of sight.
  const held = !box.error && list && !box.pending && !list.ok && problems.length === 0;
  return (
    <>
      {problems.map((reason) => <p key={reason} className="run-choice-problem" role="alert">{reason}</p>)}
      {held && <p className="run-choice-problem" role="alert">A condition that is on does not go with this solve. Take it back below.</p>}
      {box.row?.way === 'flow' ? <FlowConditions place={box.row.place} onOpen={() => onOpenItem(box.row!.item)} /> : box.row?.way === 'companies' ? (
        <div className="validation-section">
          <p className="validation-section-title">Planning</p>
          <p className="run-config-hint">
            Its years, days, stages and rules are set on its own page.{' '}
            <button type="button" className="link-button" onClick={() => onOpenItem(box.row!.item)}>Open {box.row.place}</button>
          </p>
        </div>
      ) : (
        <>
          <div className="validation-section">
            <p className="validation-section-title">Planning</p>
            <div className="sg-scenario-summary">
              <span>{activeScenarioLabel ? `Scenario: ${activeScenarioLabel}` : 'Scenario: ad hoc'}</span>
              <span>{pathwayEnabled ? `${pathwayConfig.periods.length} pathway periods` : 'Single-period solve'}</span>
              {box.row?.way !== 'chain' && <span>{rollingEnabled ? rollingLabel(rollingConfig) : 'Full-horizon solve'}</span>}
              <span>{pathwayEnabled ? 'Window comes from sidebar pathway settings' : `Window ${snapshotStart} → ${snapshotEnd}`}</span>
              <span>{resolution ? `${resolution.weightingHours}h resolution (workbook)` : 'Workbook resolution'}</span>
              {samplingPreview && samplingConfig.mode === 'average' && (
                <span>
                  Averaged test run: {samplingPreview.blockCount} periods → one {samplingConfig.blockSize}-step
                  {' '}profile (weight ×{samplingPreview.scale.toFixed(2)})
                </span>
              )}
              {samplingPreview && samplingConfig.mode !== 'average' && (
                <span>
                  Sampled test run: {samplingPreview.blockCount}×{samplingConfig.blockSize} blocks,
                  {' '}{samplingPreview.sampledSnapshots} snapshots solved (weight ×{samplingPreview.scale.toFixed(2)})
                </span>
              )}
              <span>{activeConstraintCount} active constraints</span>
            </div>
          </div>
          <div className="validation-section">
            <p className="validation-section-title">Resolution</p>
            <div className="sg-btn-row">
              {RESOLUTION_CHOICES_HOURS.map((n) => (
                <button
                  key={n}
                  data-tour="resolution"
                  disabled={!onApplyResolution}
                  className={`tb-btn${resolution && resolution.weightingHours === n ? '' : ' tb-btn--muted'}`}
                  title={`Resample the workbook to ${n}h now (block means; weights ${n})`}
                  onClick={async () => { await onApplyResolution?.(n); box.refresh(); }}
                >
                  {n}h
                </button>
              ))}
            </div>
            <p className="run-config-hint">
              This changes the workbook at once, not only this run, and Cancel does not undo it: a visible Resample transform (Model → Time →
              Temporal clustering) writes reduced snapshots, their weightings and block-mean series. The run does not stride the snapshots itself.
            </p>
          </div>
          <ConditionRows box={box} onOpenItem={onOpenItem} />
        </>
      )}
      {(!without.forceLp || !without.dryRun) && (
        <div className="validation-section">
          <p className="validation-section-title">Optimisation settings</p>
          <div className="sg-btn-row">
            {/* `data-tour` is the stable hook the Training walkthrough rings. */}
            {!without.forceLp && (
              <button data-tour="force-lp" aria-pressed={box.forceLp} className={`tb-btn${box.forceLp ? '' : ' tb-btn--muted'}`} onClick={() => box.setForceLp(!box.forceLp)}>
                Force LP
              </button>
            )}
            {!without.dryRun && (
              <button data-tour="dry-run" aria-pressed={box.dryRun} className={`tb-btn${box.dryRun ? '' : ' tb-btn--muted'}`} onClick={() => box.setDryRun(!box.dryRun)}>
                Dry run
              </button>
            )}
          </div>
          <p className="run-config-hint">
            Every run is saved automatically on the server — reopen it from History without re-running.
          </p>
        </div>
      )}
      {list && list.left.length > 0 && !hasOwnSettings(box.row) && (
        <p className="run-config-hint">
          On in the project, but experimental, and experimental functions are off in Settings: {list.left.join(', ')}. This run is without them, and
          starting it switches them off.
        </p>
      )}
      {absent.length > 0 && (
        <div className="validation-section">
          <p className="validation-section-title">Not with this choice</p>
          {absent.map(([action, why]) => <p key={action} className="run-config-hint"><b>{ACTION_NAMES[action]}</b>: {why}</p>)}
        </div>
      )}
    </>
  );
}

function Actions({ box, onRun, onQueueNext, onAddScenario, onExportLp, exportLpBusy }: RunDialogProps) {
  const without = box.row?.without ?? {};
  const { start } = box;
  const dry = box.dryRun && !without.dryRun;
  const press = (act: (s: RunStart) => void) => () => { if (start) act(start); };
  return (
    <div className="modal-actions">
      <button className="secondary-button" onClick={box.close}>Cancel</button>
      <button className="secondary-button" onClick={() => box.setPage('choice')}>Back</button>
      {!without.exportLp && (
        <button
          className="secondary-button" data-tour="export-lp" disabled={exportLpBusy || !start} onClick={press(onExportLp)}
          title="Build the model exactly as a run would and download its LP file, without solving"
        >
          Export LP
        </button>
      )}
      {!dry && !without.scenario && (
        <button className="secondary-button" disabled={!start} onClick={press(onAddScenario)} title="Save this run configuration as a named scenario — compare and batch-run them in Run → Scenarios → Scenarios">
          Add as Scenario
        </button>
      )}
      {!dry && !without.queueNext && (
        <button className="secondary-button" disabled={!start} onClick={press(onQueueNext)} title="Stage this run; activate it later from Run → Queue">
          Queue next Run
        </button>
      )}
      <button className="run-button" data-tour="run-submit" disabled={!start} onClick={press(onRun)}>
        {dry ? 'Validate' : box.row?.way === 'flow' ? 'Run Flow' : 'Run model'}
      </button>
    </div>
  );
}
