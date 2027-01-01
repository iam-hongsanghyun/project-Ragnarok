import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { DecisionsSection } from './sections/Decisions';
import { CompanySection } from './sections/Company';
import { AssetSwapSection } from './sections/AssetSwap';
import { EssSection } from './sections/Ess';

export const menu: FunctionMenu = {
  id: 'analysis/company',
  folder: 'results/analysis/company',
  order: 30,
  label: 'Company',
  hint: 'Decisions, owners, asset swap, business case of storage',
  hintWithoutExperimental: 'Decisions and owners',
  icon: lineIcon(<path d="M10 3a5 5 0 0 0-3 9v2h6v-2a5 5 0 0 0-3-9ZM8 17h4" />),
  items: [
    { id: 'decisions', label: 'Decisions (use cases)', render: (p) => <DecisionsSection {...p} /> },
    { id: 'company', label: 'Company / ownership', render: (p) => <CompanySection {...p} /> },
    { id: 'assetSwap', label: 'Asset swap (repowering)', withNextRun: true, render: (p) => <AssetSwapSection {...p} /> },
    { id: 'ess', label: 'ESS business case', withNextRun: true, render: (p) => <EssSection {...p} /> },
  ],
};
