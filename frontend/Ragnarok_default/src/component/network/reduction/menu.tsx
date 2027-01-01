import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';

export const menu: FunctionMenu = {
  id: 'network/reduction',
  folder: 'component/network/reduction',
  order: 10,
  label: 'Reduction',
  hint: 'Cluster the network, or cut out a window or some buses',
  hintWithoutExperimental: 'Cluster the network',
  icon: lineIcon(<path d="M4 4l5 5M16 4l-5 5M4 16l5-5M16 16l-5-5M8 10h4" />),
  items: [
    forgeTool('cluster'),
    forgeTool('sliceNetwork'),
  ],
};
