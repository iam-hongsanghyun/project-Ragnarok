import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { TrainingPage } from './appPieces';

export const menu: FunctionMenu = {
  id: 'training',
  folder: 'training',
  order: 10,
  label: 'Training',
  hint: 'Guided step-by-step tutorials',
  icon: lineIcon(<>
    <path d="M10 6.2C8.6 5 6.8 4.5 4 4.5v9.6c2.8 0 4.6.5 6 1.7 1.4-1.2 3.2-1.7 6-1.7V4.5c-2.8 0-4.6.5-6 1.7Z" />
    <path d="M10 6.2v9.6" />
  </>),
  items: [
    { id: 'Training', label: 'Training', tab: 'Training', view: (app) => <TrainingPage app={app} /> },
  ],
};
