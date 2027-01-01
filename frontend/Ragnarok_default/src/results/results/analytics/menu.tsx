import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';

export const menu: FunctionMenu = {
  id: 'results/analytics',
  folder: 'results/results/analytics',
  order: 20,
  label: 'Analytics',
  hint: 'Results dashboard, validation and comparison',
  icon: lineIcon(<>
    <path d="M4 16V4" />
    <path d="M4 16h12" />
    <rect x="6.5" y="10" width="2.4" height="4" />
    <rect x="10.3" y="7" width="2.4" height="7" />
    <rect x="14.1" y="11.5" width="2.4" height="2.5" />
  </>),
  items: [
    { id: 'Analytics', label: 'Analytics', tab: 'Analytics' },
  ],
};
