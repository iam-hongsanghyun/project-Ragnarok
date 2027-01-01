import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'tools/forge/forgeTool';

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
    { id: 'Model', label: 'Components', tab: 'Model' },
    forgeTool('costcurve'),
  ],
};
