/** What the runs have in the app: the Running chip of the top bar, and the run box. */
import React from 'react';
import { withBlocks } from 'app/run_settings/logic/runChoice';
import type { AppParts, AppPiece } from 'app/shell/tabs/appParts';
import { workbookResolution } from 'app/workbook/resolution';
import { RunDialog } from './RunDialog';
import { RunningMenu } from './RunningMenu';

function Running({ app }: { app: AppParts }) {
  return (
    <RunningMenu
      jobs={app.runQueue.activeQueueJobs}
      companies={app.companyRuns.runs}
      onCancel={app.runQueue.handleCancelQueueItem}
      onCompaniesChanged={() => void app.companyRuns.refresh()}
      onOpenQueue={() => app.views.openItem('queue')}
    />
  );
}

function RunBoxDialog({ app }: { app: AppParts }) {
  const { runBox, runSubmit } = app;
  const { constraints, snapshotStart, snapshotEnd, pathwayConfig, rollingConfig, samplingConfig } = app.runControls;
  return (
    <RunDialog
      box={runBox}
      conditions={{
        activeScenarioLabel: app.scenarios.activeScenario?.label ?? null,
        activeConstraintCount: constraints.filter((row) => row.enabled).length,
        snapshotStart,
        snapshotEnd,
        ...withBlocks({ pathwayConfig, rollingConfig, samplingConfig }, runBox.list?.options ?? {}),
      }}
      resolution={workbookResolution(app.workingModel.model.snapshots)}
      onApplyResolution={app.timeAxis.handleApplyResolution}
      onOpenItem={app.views.openItem}
      onRun={(start) => void runSubmit.handleRunModel(start)}
      onQueueNext={(start) => void runSubmit.handleRunModel(start, true)}
      onAddScenario={(start) => void app.scenarios.handleAddScenarioFromConsole(start).then((added) => { if (added) runBox.close(); })}
      onExportLp={(start) => void runSubmit.handleExportLp(start)}
      exportLpBusy={runSubmit.exportLpBusy}
    />
  );
}

export const appPieces: readonly AppPiece[] = [
  { id: 'running', order: 10, place: 'bar', render: (app) => <Running app={app} /> },
  { id: 'run-box', order: 10, place: 'over', render: (app) => <RunBoxDialog app={app} /> },
];
