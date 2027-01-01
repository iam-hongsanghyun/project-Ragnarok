import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';
import { BuildView } from './BuildView';
import { SETTINGS_DEFAULTS } from 'app/constants';

export const menu: FunctionMenu = {
  id: 'model/build',
  folder: 'model/build',
  order: 10,
  label: 'Build',
  hint: 'Assemble a model step by step; snap to buses; merge another network',
  icon: lineIcon(<>
    <rect x="3.5" y="3.5" width="13" height="13" rx="1.5" />
    <path d="M10 7v6M7 10h6" />
  </>),
  items: [
    { id: 'Build', label: 'Build', tab: 'Build', view: (app) => (
        <BuildView
          model={app.workingModel.model}
          busIndex={app.facts.busIndex}
          onUpdateRow={app.edits.updateRowValue}
          onAddRow={app.edits.addRow}
          onDeleteRow={app.edits.deleteRow}
          onAddColumn={app.edits.addColumn}
          onDeleteColumn={app.edits.deleteColumn}
          onRenameColumn={app.edits.renameColumn}
          onClearTable={app.edits.clearSheet}
          onImportTsSheet={app.edits.handleImportTsSheet}
          onBulkPaste={app.edits.bulkPaste}
          modelIssues={app.modelIssues}
          currencySymbol={app.settings.currencySymbol}
          dateFormat={app.settings.dateFormat}
          onSessionSync={app.workingModel.handleSessionSync}
          onSessionReload={app.modelLoad.refreshStaticFromSession}
          onOpenRunSetup={() => app.runBox.openBox({ dryRun: false })}
          onOpenConstraintsWorkspace={() => app.views.openItem('constraints')}
          onApplyConversion={app.composites.handleApplyConversion}
          onOpenComposites={app.openComposites}
          discountRate={app.settings.discountRate ?? SETTINGS_DEFAULTS.discountRate}
          requestedStep={app.training.guide?.stops[app.training.guide.index]?.buildStep ?? null}
          snapshotWeight={app.runControls.snapshotWeight}
          onSnapshotWeightChange={app.runControls.setSnapshotWeight}
          onSetWeightingsFromSpacing={app.timeAxis.handleSetWeightingsFromSpacing}
          onGenerateSnapshots={app.timeAxis.handleGenerateSnapshots}
        />
      ) },
    forgeTool('snap'),
    forgeTool('mergeNetwork'),
  ],
};
