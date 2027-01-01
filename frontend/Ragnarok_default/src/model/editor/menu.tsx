import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';
import { ModelView } from './ModelView';

export const menu: FunctionMenu = {
  id: 'model/editor',
  folder: 'model/editor',
  order: 30,
  label: 'Editor',
  hint: 'Edit every sheet of the model in tables, on the map and as a diagram; cost curves',
  icon: lineIcon(<>
    <rect x="3.5" y="3.5" width="13" height="13" rx="1.5" />
    <path d="M3.5 8.5h13M3.5 13h13M8.5 3.5v13" />
  </>),
  items: [
    { id: 'Model', label: 'Components', tab: 'Model', view: (app) => (
        <ModelView
          model={app.workingModel.model}
          bounds={app.facts.bounds}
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
          onApplyPlantChange={app.composites.handleApplyPlantChange}
          onEditComposite={app.openComposites && app.composites.setCompositePopup}
          onOpenComposite={app.openComposites}
          onTsSheetChanged={app.workingModel.refreshSeriesCounts}
          jumpTo={app.jumpTo}
          seriesSheetCounts={app.workingModel.sessionSeriesCounts}
          {...app.sections.files}
        />
      ) },
    forgeTool('costcurve'),
  ],
};
