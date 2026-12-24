import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import type { LogPart } from './api';
import { PartLog } from './PartLog';

/** The Log entry of a part in the menu bar. It reads and writes the session, so it needs both ways to it. */
export const logMenu = (part: LogPart, of: string): FunctionMenu => ({
  id: `${part}/log`,
  label: 'Log',
  hint: `What is applied to ${of}: take an entry out, or go back to the original values`,
  icon: lineIcon(<path d="M5 4h10M5 8h10M5 12h6M5 16h4" />),
  items: [{
    id: `${part}Log`,
    label: 'What is applied',
    render: ({ onSessionSync, onSessionReload }) => onSessionSync && onSessionReload && (
      <PartLog part={part} title={`Applied to ${of}`} onSessionSync={onSessionSync} onSessionReload={onSessionReload} />
    ),
  }],
});
