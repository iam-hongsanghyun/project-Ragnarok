import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { HistoryTab } from './HistoryTab';

export const menu: FunctionMenu = {
  id: 'results/history',
  folder: 'results/results/history',
  order: 10,
  label: 'History',
  hint: 'Stored runs and the edits of the model',
  icon: lineIcon(<>
    <path d="M3.5 10a6.5 6.5 0 1 1 2 4.6" />
    <path d="M3.5 14v-3.2h3.2" />
    <path d="M10 6.5V10l2.5 1.6" />
  </>),
  items: [
    { id: 'History', label: 'History', tab: 'History', view: (app) => (
        <HistoryTab
          storedRuns={app.storedRuns}
          openRun={app.openRun}
          onSessionChanged={app.modelLoad.reloadSessionModel}
        />
      ) },
  ],
};
