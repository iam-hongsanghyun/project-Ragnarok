/**
 * A card of the actor market, and where it stands. A function that has one exports it as `marketCards` in its `offers.ts`; the page of the stages draws them
 * in their `order`.
 *
 * `tabs`: where the card belongs. It is drawn on the first of them that is there: a stage that is off has no tab. An `inputs` card with none of its tabs
 * there is not drawn, and its values stay in the project. A `run` card is drawn on the first screen then, so the results of a stored run are always there.
 *
 * `inputs`: what the user states or tries before a run; it gets the stored runs, how often to ask about work, the project's sheets and a way to edit one.
 * `run`: a result of the run that is open; it gets its name and what it has done (`done` changes while the run works, so a card that reads results reads
 * them again). `asks`: a card about what companies do in that stage; it is there only while the stage is simulated. `stages`: the stages that give what a `run` card shows; it is there only for a run in which one of them ran.
 */
import type React from 'react';
import { allOf } from 'app/register/register';
import type { FunctionId } from 'app/shell/tabs/types';
import { STAGES, wayOf, type MarketRun, type MarketRunDetail, type MarketSettings, type Stage } from './api';
import type { OnEdit, Sheets } from './sheetRows';

export interface InputCardProps {
  runs: readonly MarketRun[];
  /** The runs to be compared side by side. */
  compared: readonly string[];
  onCompared: (runs: string[]) => void;
  pollSeconds: number;
  model: Sheets;
  onEdit: OnEdit;
  settings: MarketSettings;
  onSettings: (settings: MarketSettings) => void;
  /** Done when every edit has reached the session, which the server reads. */
  saved: () => Promise<unknown>;
}
export interface RunCardProps { run: string; done: number; detail: MarketRunDetail }

/** What `App` gives the pages of the actor market. */
export interface MarketHost {
  /** The browser's workbook: names of policies, and a check that no longer fits is dropped when it changes. */
  model: Record<string, unknown>;
  /** Edit a sheet of the workbook: undoable, and sent to the session. */
  onEdit: OnEdit;
  /** How often a run at work is asked how far it is (s). */
  pollSeconds: number;
  /** Opens the Chain tab, where the settings of the chain are. */
  onOpenChain: () => void;
  /** Opens a function of the menu: where the cards about rules, companies, contracts and policies are. */
  onOpenFunction: (id: FunctionId) => void;
}

/** `run`: the first screen. */
export type MarketTab = 'run' | Stage;
export const TAB_LABEL: Record<MarketTab, string> = { run: 'Set up and runs', LT: 'LT (years)', PASA: 'PASA (adequacy)', MT: 'MT (months)', ST: 'ST (days)' };
/** The tabs that are there: each stage that is not off has one. */
export const tabsOf = (settings: MarketSettings): MarketTab[] => ['run', ...STAGES.filter((s) => wayOf(settings.stages, s) !== 'off')];

/** `home`: the function outside the stages that shows the card, by its id. */
interface Placed { id: string; order: number; title: string; tabs: readonly MarketTab[]; home?: FunctionId }
export type InputCard = Placed & { place: 'inputs'; asks?: Stage; Card: React.ComponentType<InputCardProps> };
export type ResultCard = Placed & { place: 'run'; stages: readonly Stage[]; Card: React.ComponentType<RunCardProps> };
export type MarketCard = InputCard | ResultCard;

/** Every card there is, in order. */
export const marketCards = (): MarketCard[] => allOf('marketCards').sort((a, b) => a.order - b.order);

/** The cards a tab is about when `there` are the tabs of the screen, those with a home elsewhere too. */
export function cardsOf(tab: MarketTab, there: readonly MarketTab[]): MarketCard[] {
  return marketCards().filter((c) => (c.tabs.find((t) => there.includes(t)) ?? (c.place === 'run' ? 'run' : null)) === tab);
}
/** Whether what an `inputs` card states is used: one of its stages is there and, for what companies do, simulated. */
export const isUsed = (card: InputCard, settings: MarketSettings): boolean => (
  card.tabs.some((t) => tabsOf(settings).includes(t)) && (!card.asks || wayOf(settings.stages, card.asks) === 'simulate')
);
