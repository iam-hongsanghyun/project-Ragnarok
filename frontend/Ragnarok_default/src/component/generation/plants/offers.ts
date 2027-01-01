/** What this function offers to the others (docs/screen-register.md). */
import type { CompositePart } from 'app/composites/CompositesTabs';
import { CofiringRules } from './CofiringRules';

export const compositeParts: readonly CompositePart[] = [{ order: 10, part: 'generation', tab: 'generation/plants/composites', rules: [CofiringRules] }];

export { runBlocks } from './logic/settings';
