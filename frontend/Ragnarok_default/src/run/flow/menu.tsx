import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { FlowView } from './FlowView';

export const menu: FunctionMenu = {
  id: 'run/flow',
  folder: 'run/flow',
  order: 30,
  label: 'Flow',
  hint: 'Graphical project process, layered scenario tree, yearly feedback loops, and Import / Export',
  icon: lineIcon(<>
    <rect x="3" y="3" width="5" height="3.5" rx="1" />
    <rect x="12" y="3" width="5" height="3.5" rx="1" />
    <rect x="3" y="13.5" width="5" height="3.5" rx="1" />
    <rect x="12" y="13.5" width="5" height="3.5" rx="1" />
    <path d="M5.5 6.5V13.5M14.5 6.5V13.5M8 4.75h4M5.5 10h9" />
  </>),
  items: [
    { id: 'Flow', label: 'Flow', tab: 'Flow', view: (app) => (
        <FlowView
          onModelReload={app.modelLoad.reloadSessionModel}
          onQueueChanged={app.runQueue.refreshQueue}
          menus={app.menus}
          sections={app.sections}
          finishedJobs={app.runQueue.queueJobs.filter((j) => j.finishedAt).length}
        />
      ) },
  ],
};
