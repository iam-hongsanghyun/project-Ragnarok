import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { ScenariosSection } from './sections/Scenarios';

export const menu: FunctionMenu = {
  id: 'run/scenarios',
  folder: 'run/scenarios',
  order: 20,
  label: 'Scenarios',
  hint: 'Save the settings of a run by name, compare them, run several',
  icon: lineIcon(<path d="M4 4h9v9H4ZM7 13v3h9V7h-3" />),
  items: [
    { id: 'scenarios', label: 'Scenarios', render: (p) => <ScenariosSection {...p} /> },
  ],
};
