import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { ReportingView } from './ReportingView';

export const menu: FunctionMenu = {
  id: 'results/reporting',
  folder: 'results/results/reporting',
  order: 30,
  label: 'Reporting',
  hint: 'Perspective-based reports from stored runs',
  icon: lineIcon(<>
    <path d="M5.5 3h6.5l2.5 2.5V17h-9z" />
    <path d="M12 3v2.5h2.5" />
    <path d="M8 9h4.5" />
    <path d="M8 11.8h4.5" />
    <path d="M8 14.6h3" />
  </>),
  items: [
    { id: 'Reporting', label: 'Reporting', tab: 'Reporting', view: () => <ReportingView /> },
  ],
};
