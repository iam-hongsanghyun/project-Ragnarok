/**
 * A card with a result of a run. The function that makes the result exports it as `resultCards` in its `offers.tsx`; the dashboard draws it, names it, offers
 * it in an empty cell and puts it on the Result tab, and knows none of them itself.
 */
import React from 'react';
import { allOf } from 'app/register/register';
import type { RunResults, WorkbookModel } from 'app/types';
import type { ResultTotals } from './api/resultsDerived';

/** The card in a saved dashboard. */
export interface PlacedCard { id: string; kind: string; title?: string }

export interface ResultCardProps {
  card: PlacedCard;
  results: RunResults;
  model: WorkbookModel;
  currencySymbol: string;
  /** Null: the run is not stored. */
  runName: string | null;
  /** The investment period that is shown; null without a pathway. */
  period: number | null;
  /** Sums over the rows of the results, for a card that asks for them (`totals`); null until they are there. */
  totals: ResultTotals | null;
}

/** The layouts of the Result tab: an optimised run, a market simulation, a study of the network. */
export type ResultLayout = 'run' | 'market' | 'network';

export interface ResultPlace {
  /** Where its row stands among the others. */
  order: number;
  /** Whether the run has something for it. Not stated: always. */
  shows?: (results: RunResults, model?: WorkbookModel | null) => boolean;
  height?: (results: RunResults, model?: WorkbookModel | null) => { height: number; autoHeight?: boolean };
}

export interface ResultCard {
  /** Saved dashboards hold it: it does not change. */
  kind: string;
  title: string | ((card: PlacedCard) => string);
  /** It shows `totals`. */
  totals?: boolean;
  /** An empty cell of the dashboard offers it. */
  addable?: { label: string; order: number; experimental?: boolean };
  places?: Partial<Record<ResultLayout, ResultPlace>>;
  render: (p: ResultCardProps) => React.ReactNode;
}

export const resultCards = (): ResultCard[] => allOf('resultCards');
export const resultCard = (kind: string): ResultCard | undefined => resultCards().find((c) => c.kind === kind);

/** What a card says when the run has no such result. */
export function Missing({ children }: { children: React.ReactNode }) {
  return <p className="dashboard-cell-missing">{children}</p>;
}
