import React from 'react';
import type { SectionItem } from 'app/shell/tabs/types';
import type { PartOutagesProps } from './PartOutages';

/** The Outages item of a part, drawn by the screen of that part. It reads and writes the session, so it needs both ways to it. */
export const outagesItem = (id: string, label: string, Screen: React.ComponentType<PartOutagesProps>): SectionItem => ({
  id,
  label,
  render: ({ onSessionSync, onSessionReload }) => onSessionSync && onSessionReload && <Screen onSessionSync={onSessionSync} onSessionReload={onSessionReload} />,
});
