import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { SclopfSection } from './sections/Sclopf';
import { PowerFlowSection } from './sections/PowerFlow';
import { ContingencySection } from './sections/Contingency';

export const menu: FunctionMenu = {
  id: 'network/security',
  folder: 'component/network/security',
  order: 30,
  label: 'Security',
  hint: 'Power flow, N-1 outages of lines, security-constrained dispatch',
  icon: lineIcon(<path d="M10 3l6 2.5v4.5c0 3.5-2.5 6-6 7-3.5-1-6-3.5-6-7V5.5Z" />),
  items: [
    { id: 'sclopf', label: 'Security-constrained (SCLOPF)', render: (p) => <SclopfSection {...p} /> },
    { id: 'powerflow', label: 'Power flow', render: (p) => <PowerFlowSection {...p} /> },
    { id: 'contingency', label: 'N-1 contingency', render: (p) => <ContingencySection {...p} /> },
  ],
};
