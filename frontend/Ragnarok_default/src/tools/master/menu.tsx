import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';

export const menu: FunctionMenu = {
  id: 'tools/master',
  folder: 'tools/master',
  order: 30,
  label: 'Master model',
  hint: 'Import a model of several years and derive one from it',
  icon: lineIcon(<path d="M4 4h12v4H4ZM10 8v3M5 16v-2.5h10V16M10 11v5" />),
  action: 'masterModel',
  items: [],
};
