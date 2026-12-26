/** The parts that keep a log, in the order of the menus, and where the chosen one is kept in the project. */
import type { LogPart } from './api';

export const LOG_PARTS: readonly { id: LogPart; label: string; title: string }[] = [
  { id: 'model', label: 'Model', title: 'Applied to the model as a whole' },
  { id: 'network', label: 'Network', title: 'Applied to the network' },
  { id: 'generation', label: 'Generation', title: 'Applied to generation' },
  { id: 'renewables', label: 'Renewables', title: 'Applied to wind and solar' },
  { id: 'storage', label: 'Storage', title: 'Applied to storage' },
  { id: 'demand', label: 'Demand', title: 'Applied to demand' },
  { id: 'policy', label: 'Policy', title: 'Applied to policy' },
];
/** `all`, one of the parts, or `edits` (the journal). */
export type LogChoice = 'all' | LogPart | 'edits';
export const LOG_PART_KEY = 'ui:log:part';
