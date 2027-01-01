import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { OutageMcSection } from './sections/OutageMc';
import { CorrelatedSamplingSection } from './sections/CorrelatedSampling';
import { ElccSection } from './sections/Elcc';
import { ConvergenceSection } from './sections/Convergence';

export const menu: FunctionMenu = {
  id: 'analysis/reliability',
  folder: 'results/analysis/reliability',
  order: 10,
  label: 'Reliability',
  hint: 'Outage Monte Carlo, capacity credit, convergence',
  icon: lineIcon(<path d="M3 11h3l2-5 3.5 9 2-4H17" />),
  items: [
    { id: 'outageMc', label: 'Outage Monte Carlo', withNextRun: true, render: (p) => <OutageMcSection {...p} /> },
    { id: 'correlatedSampling', label: 'Correlated sampling', withNextRun: true, render: (p) => <CorrelatedSamplingSection {...p} /> },
    { id: 'elcc', label: 'ELCC / capacity credit', withNextRun: true, render: (p) => <ElccSection {...p} /> },
    { id: 'convergence', label: 'Convergence sampling', withNextRun: true, render: (p) => <ConvergenceSection {...p} /> },
  ],
};
