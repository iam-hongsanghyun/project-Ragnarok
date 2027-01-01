import React from 'react';
import { lineIcon } from 'app/components/lineIcon';
import type { FunctionMenu } from 'app/shell/tabs/types';
import { WindowSection } from './sections/Window';
import { snapshotTimestamps } from './logic/snapshotWindow';
import { workbookResolution } from 'model/time/logic/resolution';
import { PlanningSection } from './sections/Planning';
import { RollingSection } from './sections/Rolling';
import { StochasticSection } from './stochastic/sections/Stochastic';
import { RiskSection } from './sections/Risk';
import { SamplingSection } from './sections/Sampling';
import { TwoStageSection } from './sections/TwoStage';
import { MgaSection } from './sections/Mga';

export const menu: FunctionMenu = {
  id: 'structure/horizon',
  folder: 'structure/horizon',
  order: 10,
  label: 'Horizon',
  hint: 'Window, multi-year planning, rolling horizon, uncertainty, near-optimal',
  icon: lineIcon(<path d="M3 13h14M5.5 13a4.5 4.5 0 0 1 9 0M10 4.5v2M4 7l1.4 1.4M16 7l-1.4 1.4M3 16h14" />),
  items: [
    { id: 'window', label: 'Simulation window', render: (p) => <WindowSection {...p} snapshotTimestamps={snapshotTimestamps(p.model.snapshots)} resolution={workbookResolution(p.model.snapshots)} /> },
    { id: 'sampling', label: 'Sampled blocks', render: (p) => <SamplingSection {...p} /> },
    { id: 'planning', label: 'Multi-year planning', render: (p) => <PlanningSection {...p} /> },
    { id: 'rolling', label: 'Rolling horizon', render: (p) => <RollingSection {...p} /> },
    { id: 'stochastic', label: 'Stochastic', render: (p) => <StochasticSection {...p} /> },
    { id: 'riskTwoStage', label: 'Risk (CVaR)', render: (p) => <RiskSection {...p} /> },
    { id: 'twoStage', label: 'Two-stage sizing', render: (p) => <TwoStageSection {...p} /> },
    { id: 'mga', label: 'Near-optimal (MGA)', render: (p) => <MgaSection {...p} /> },
  ],
};
