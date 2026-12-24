import React from 'react';
import { PartLog } from 'app/log/PartLog';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';

export const menu: FunctionMenu = {
  id: 'network/log',
  label: 'Log',
  hint: 'What is applied to the network: take an entry out, or go back to the original values',
  icon: lineIcon(<path d="M5 4h10M5 8h10M5 12h6M5 16h4" />),
  items: [
    {
      id: 'networkLog',
      label: 'What is applied',
      render: ({ onSessionSync, onSessionReload }) => onSessionSync && onSessionReload && (
        <PartLog part="network" title="Applied to the network" onSessionSync={onSessionSync} onSessionReload={onSessionReload} />
      ),
    },
  ],
};
