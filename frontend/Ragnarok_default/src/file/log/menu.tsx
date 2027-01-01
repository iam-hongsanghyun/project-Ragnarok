import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { LogPage } from './LogPage';

export const menu: FunctionMenu = {
  id: 'file/log',
  folder: 'file/log',
  order: 20,
  label: 'Log',
  hint: 'What is applied to each part, and every edit: take an entry out, or go back to the original values',
  icon: lineIcon(<path d="M5 4h10M5 8h10M5 12h6M5 16h4" />),
  items: [
    { id: 'log', label: 'Log', render: (p) => <LogPage onSessionSync={p.onSessionSync} onSessionReload={p.onSessionReload} /> },
  ],
};
