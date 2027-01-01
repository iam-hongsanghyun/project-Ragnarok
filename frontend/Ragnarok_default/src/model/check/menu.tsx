import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { forgeTool } from 'app/shell/tabs/forgeTool';

export const menu: FunctionMenu = {
  id: 'model/check',
  folder: 'model/check',
  order: 20,
  label: 'Check',
  hint: 'Check the model and repair what a run would refuse',
  icon: lineIcon(<path d="M4 10.5l4 4 8-9" />),
  items: [
    forgeTool('placeholderBounds'),
  ],
};
