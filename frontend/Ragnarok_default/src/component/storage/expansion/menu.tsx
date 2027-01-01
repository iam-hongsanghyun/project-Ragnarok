import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { StorageExpansion } from './StorageExpansion';

export const menu: FunctionMenu = {
  id: 'storage/expansion',
  folder: 'component/storage/expansion',
  order: 40,
  label: 'Expansion',
  hint: 'Which storage may grow, how much room is left, and the limits on it',
  icon: lineIcon(<path d="M3 17h14M5 17v-5h3v5M12 17V8h3v9M13.5 5V2M12 3.5h3" />),
  items: [
    { id: 'storageExpansion', label: 'Expansion of storage', render: (p) => <StorageExpansion {...p} /> },
  ],
};
