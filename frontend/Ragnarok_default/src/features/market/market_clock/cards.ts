/**
 * The cards of the market screen. A part of the market adds its card here with one line; the screen draws them in this order.
 *
 * `inputs`: shown with the settings, before any run. `run`: shown for the run that is open, and gets its name and what it has done
 * (`done` changes while the run works, so a card that reads results reads them again).
 */
import type React from 'react';
import { StatementCard } from '../market_ledger/StatementCard';
import { DecisionsCard } from './DecisionsCard';
import { PricesCard } from './PricesCard';
import type { MarketRunDetail } from './api';

export interface RunCardProps { run: string; done: number; detail: MarketRunDetail }

export type MarketCard =
  | { id: string; title: string; place: 'inputs'; Card: React.ComponentType }
  | { id: string; title: string; place: 'run'; Card: React.ComponentType<RunCardProps> };

export const MARKET_CARDS: readonly MarketCard[] = [
  { id: 'prices', title: 'Prices', place: 'run', Card: PricesCard },
  { id: 'decisions', title: 'Decisions and reasons', place: 'run', Card: DecisionsCard },
  { id: 'statement', title: 'Statements', place: 'run', Card: StatementCard },
];
