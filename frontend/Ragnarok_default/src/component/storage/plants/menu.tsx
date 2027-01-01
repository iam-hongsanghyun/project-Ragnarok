import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { compositesItem } from 'app/composites/menuItem';
import { forgeTool } from 'app/shell/tabs/forgeTool';

export const menu: FunctionMenu = {
  id: 'storage/plants',
  folder: 'component/storage/plants',
  order: 10,
  label: 'Plants',
  hint: 'Batteries as composite plants; inflow of hydro reservoirs',
  icon: lineIcon(<path d="M3.5 7h11v7h-11ZM14.5 9h2v3h-2M9.5 8l-2 3h3l-2 3" />),
  items: [
    compositesItem('storage/plants/composites'),
    forgeTool('hydroInflow'),
  ],
};
