import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { DataView } from './DataView';

export const menu: FunctionMenu = {
  id: 'tools/data',
  folder: 'tools/data',
  order: 10,
  label: 'Data',
  hint: 'Import external data',
  icon: lineIcon(<>
    <ellipse cx="10" cy="5" rx="6" ry="2.4" />
    <path d="M4 5v10c0 1.3 2.7 2.4 6 2.4s6-1.1 6-2.4V5" />
    <path d="M4 10c0 1.3 2.7 2.4 6 2.4s6-1.1 6-2.4" />
  </>),
  items: [
    { id: 'Data', label: 'Data', tab: 'Data', view: (app) => (
        <DataView
          onApplyFragment={app.importedFragments.handleApplyImportedFragment!}
          model={app.workingModel.model}
          onSessionSync={app.workingModel.handleSessionSync}
          onSessionReload={app.modelLoad.refreshStaticFromSession}
          onSetWeightingsFromSpacing={app.timeAxis.handleSetWeightingsFromSpacing}
        />
      ) },
  ],
};
