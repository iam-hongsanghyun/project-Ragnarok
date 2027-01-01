import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { DemandResponseSection } from './sections/DemandResponse';
import { FlexibilityValue } from './sections/FlexibilityValue';

export const menu: FunctionMenu = {
  id: 'demand/flexible',
  folder: 'component/demand/flexible',
  order: 20,
  label: 'Flexible demand',
  hint: 'Demand response, and what flexibility is worth',
  icon: lineIcon(<path d="M3 10c2-5 4-5 6 0s5 5 8 0M3 16h14" />),
  items: [
    { id: 'demandResponse', label: 'Demand response', render: (p) => <DemandResponseSection {...p} /> },
    { id: 'flexibilityValue', label: 'Value of flexibility', render: () => <FlexibilityValue /> },
  ],
};
