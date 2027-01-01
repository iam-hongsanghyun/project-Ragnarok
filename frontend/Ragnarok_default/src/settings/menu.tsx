import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { ProjectDefaultsSection } from './sections/ProjectDefaults';
import { AppearanceSection } from './sections/Appearance';
import { LimitsSection } from './sections/Limits';
import { CalculationSection } from './sections/Calculation';
import { ThresholdsSection } from './sections/Thresholds';
import { ApiKeysSection } from './sections/ApiKeys';
import { SessionsSection } from 'app/session/sections/Sessions';

export const menu: FunctionMenu = {
  id: 'settings',
  folder: 'settings',
  order: 10,
  label: 'Settings',
  hint: 'Settings of the app: project defaults, limits, thresholds, keys, sessions',
  icon: lineIcon(<>
    <circle cx="10" cy="10" r="2.4" />
    <path d="M10 3v2.2M10 14.8V17M3 10h2.2M14.8 10H17M5 5l1.6 1.6M13.4 13.4 15 15M15 5l-1.6 1.6M6.6 13.4 5 15" />
  </>),
  storageKey: 'ui:settings-section',
  items: [
    { id: 'projectDefaults', label: 'Project defaults', render: (p) => <ProjectDefaultsSection {...p} /> },
    { id: 'appearance', label: 'Appearance', render: (p) => <AppearanceSection {...p} /> },
    { id: 'limits', label: 'Limits', render: (p) => <LimitsSection {...p} /> },
    { id: 'calculation', label: 'Calculation', render: (p) => <CalculationSection {...p} /> },
    { id: 'thresholds', label: 'Thresholds', render: (p) => <ThresholdsSection {...p} /> },
    { id: 'apiKeys', label: 'API keys', render: () => <ApiKeysSection /> },
    { id: 'sessions', label: 'Sessions', render: () => <SessionsSection /> },
  ],
};
