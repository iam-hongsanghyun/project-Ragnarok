import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { DayAheadSection } from './sections/DayAhead';

export const menu: FunctionMenu = {
  id: 'market/day_ahead',
  folder: 'market/market/day_ahead',
  order: 70,
  label: 'Day-ahead',
  hint: 'Day-ahead and real time',
  icon: lineIcon(<path d="M10 6.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7ZM10 3v1M10 16v1M3 10h1M16 10h1" />),
  items: [
    { id: 'dayAhead', label: 'Day-ahead and real time', render: (p) => <DayAheadSection {...p} /> },
  ],
};
