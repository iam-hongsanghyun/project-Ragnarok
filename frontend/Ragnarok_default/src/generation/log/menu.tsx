import React from 'react';
import { PartLog } from 'app/log/PartLog';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';

export const menu: FunctionMenu = {
  id: 'generation/log',
  label: 'Log',
  hint: 'What is applied to generation: take an entry out, or go back to the original values',
  icon: lineIcon(<path d="M5 4h10M5 8h10M5 12h6M5 16h4" />),
  items: [
    {
      id: 'generationLog',
      label: 'What is applied',
      render: ({ onSessionSync, onSessionReload }) => onSessionSync && onSessionReload && (
        <PartLog part="generation" title="Applied to generation" onSessionSync={onSessionSync} onSessionReload={onSessionReload} />
      ),
    },
  ],
};
