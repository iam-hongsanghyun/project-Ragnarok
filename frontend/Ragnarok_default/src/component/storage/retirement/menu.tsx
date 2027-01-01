import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { StorageRetirement } from './StorageRetirement';

export const menu: FunctionMenu = {
  id: 'storage/retirement',
  folder: 'component/storage/retirement',
  order: 30,
  label: 'Retirement',
  hint: 'Which storage units may close when they no longer pay their fixed cost',
  icon: lineIcon(<path d="M4 5h12v10H4ZM7.5 7.5l5 5M12.5 7.5l-5 5" />),
  items: [
    { id: 'retirement', label: 'Economic retirement', render: (p) => <StorageRetirement {...p} /> },
  ],
};
