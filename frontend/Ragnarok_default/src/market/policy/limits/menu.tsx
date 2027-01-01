import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { AnnualBudgetsSection } from './annual_budgets/sections/AnnualBudgets';

export const menu: FunctionMenu = {
  id: 'policy/limits',
  folder: 'market/policy/limits',
  order: 20,
  label: 'Limits',
  hint: 'Yearly budgets of energy and emissions',
  icon: lineIcon(<path d="M3.5 6h13M3.5 16h13M7 13V9M10 13V8M13 13v-3" />),
  items: [
    { id: 'annualBudgets', label: 'Annual budgets', render: () => <AnnualBudgetsSection /> },
  ],
};
