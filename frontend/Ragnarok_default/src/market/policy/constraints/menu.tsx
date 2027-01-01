import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { StandardConstraintsSection, AdvancedConstraintsSection } from './sections/Constraints';
import { ControlPanelView } from './control_panel/ControlPanelView';

export const menu: FunctionMenu = {
  id: 'policy/constraints',
  folder: 'market/policy/constraints',
  order: 40,
  label: 'Constraints',
  hint: 'User constraints, the constraint language, and switches for constraints',
  hintWithoutExperimental: 'User constraints and the constraint language',
  icon: lineIcon(<>
    <rect x="3" y="4.5" width="14" height="4" rx="2" />
    <circle cx="13" cy="6.5" r="1.4" />
    <rect x="3" y="11.5" width="14" height="4" rx="2" />
    <circle cx="7" cy="13.5" r="1.4" />
  </>),
  items: [
    { id: 'constraints', label: 'Standard Constraints', render: (p) => <StandardConstraintsSection {...p} /> },
    { id: 'constraintsAdvanced', label: 'Advanced Constraints', render: (p) => <AdvancedConstraintsSection {...p} /> },
    { id: 'ControlPanel', label: 'Control Panel', tab: 'ControlPanel', view: () => <ControlPanelView /> },
  ],
};
