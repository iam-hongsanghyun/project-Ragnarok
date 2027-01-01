import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { IterativeExpansionSection } from './sections/IterativeExpansion';
import { NetworkExpansion } from './sections/NetworkExpansion';

export const menu: FunctionMenu = {
  id: 'network/expansion',
  folder: 'component/network/expansion',
  order: 50,
  label: 'Expansion',
  hint: 'Which lines may grow and how much room is left, and a solve in rounds until the impedances fit',
  hintWithoutExperimental: 'Solve in rounds until the impedances of the lines fit their new size',
  icon: lineIcon(<path d="M3 10h14M13 6l4 4-4 4M7 6l-4 4 4 4" />),
  items: [
    { id: 'iterativeExpansion', label: 'Iterative expansion', render: (p) => <IterativeExpansionSection {...p} /> },
    { id: 'networkExpansion', label: 'Lines, transformers and links', render: (p) => <NetworkExpansion {...p} /> },
  ],
};
