import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { IterativeExpansionSection } from './sections/IterativeExpansion';

export const menu: FunctionMenu = {
  id: 'network/expansion',
  label: 'Expansion',
  hint: 'New line capacity, solved again until the impedances fit',
  icon: lineIcon(<path d="M3 10h14M13 6l4 4-4 4M7 6l-4 4 4 4" />),
  items: [
    { id: 'iterativeExpansion', label: 'Iterative expansion', render: (p) => <IterativeExpansionSection {...p} /> },
  ],
};
