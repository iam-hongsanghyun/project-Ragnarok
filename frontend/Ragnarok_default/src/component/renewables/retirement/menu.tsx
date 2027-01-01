import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { RenewablesRetirement } from './RenewablesRetirement';

export const menu: FunctionMenu = {
  id: 'renewables/retirement',
  folder: 'component/renewables/retirement',
  order: 30,
  label: 'Retirement',
  hint: 'Which renewable plants may close when they no longer pay their fixed cost',
  icon: lineIcon(<path d="M4 5h12v10H4ZM7.5 7.5l5 5M12.5 7.5l-5 5" />),
  items: [
    { id: 'retirement', label: 'Economic retirement', render: (p) => <RenewablesRetirement {...p} /> },
  ],
};
