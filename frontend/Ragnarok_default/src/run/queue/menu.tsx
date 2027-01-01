import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { QueueView } from './QueueView';
import { SolverSection } from './options/sections/Solver';

export const menu: FunctionMenu = {
  id: 'run/queue',
  folder: 'run/queue',
  order: 10,
  label: 'Queue',
  hint: 'Runs that wait or work, and the solver',
  icon: lineIcon(<path d="M4 5.5h12M4 10h12M4 14.5h7" />),
  items: [
    { id: 'queue', label: 'Queue', plain: true, render: (p) => <QueueView {...p.queue} /> },
    { id: 'solver', label: 'Solver', render: (p) => <SolverSection {...p} /> },
  ],
};
