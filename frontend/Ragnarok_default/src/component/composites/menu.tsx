import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { compositesItem } from 'app/composites/menuItem';

export const menu: FunctionMenu = {
  id: 'model/composites',
  folder: 'component/composites',
  order: 10,
  label: 'All composites',
  hint: 'Composite plants of every kind, those from a file without a type too',
  icon: lineIcon(<path d="M4 4h5v5H4ZM11 4h5v5h-5ZM4 11h5v5H4ZM13.5 11v5M11 13.5h5" />),
  items: [
    compositesItem('Composites'),
  ],
};
