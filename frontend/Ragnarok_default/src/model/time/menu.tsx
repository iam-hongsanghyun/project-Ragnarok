import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';

export const menu: FunctionMenu = {
  id: 'model/time',
  folder: 'model/time',
  order: 40,
  label: 'Time',
  hint: 'Snapshot window, clustering of the hours, written samples',
  icon: lineIcon(<path d="M4 5h12v11H4ZM4 8.5h12M7.5 3.5v3M12.5 3.5v3M7 12h2M11 12h2" />),
  items: [
    forgeTool('retarget'),
    forgeTool('temporalCluster'),
    forgeTool('writeSample'),
  ],
};
