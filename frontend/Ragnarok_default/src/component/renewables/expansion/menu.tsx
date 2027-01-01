import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { RenewablesExpansion } from './RenewablesExpansion';

export const menu: FunctionMenu = {
  id: 'renewables/expansion',
  folder: 'component/renewables/expansion',
  order: 40,
  label: 'Expansion',
  hint: 'Which wind and solar plants may grow, how much room is left, and the limits on it',
  icon: lineIcon(<path d="M3 17h14M5 17v-5h3v5M12 17V8h3v9M13.5 5V2M12 3.5h3" />),
  items: [
    { id: 'renewablesExpansion', label: 'Expansion of wind and solar', render: (p) => <RenewablesExpansion {...p} /> },
  ],
};
