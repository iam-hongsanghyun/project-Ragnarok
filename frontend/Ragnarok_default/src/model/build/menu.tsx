import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'tools/forge/forgeTool';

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
    { id: 'Build', label: 'Build', tab: 'Build' },
    forgeTool('snap'),
    forgeTool('mergeNetwork'),
  ],
};
