/** Reporting tab-module — perspective-based report documents from stored runs. */
import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { TabModuleDefinition } from 'app/shell/tabs/types';

export const reportingModule: TabModuleDefinition = {
  id: 'Reporting',
  label: 'Reporting',
  hint: 'Perspective-based reports from stored runs',
  // A report page: sheet with a headline and text lines.
  icon: lineIcon(<>
    <path d="M5.5 3h6.5l2.5 2.5V17h-9z" />
    <path d="M12 3v2.5h2.5" />
    <path d="M8 9h4.5" />
    <path d="M8 11.8h4.5" />
    <path d="M8 14.6h3" />
  </>),
  area: 'results',
  order: 95,
};
