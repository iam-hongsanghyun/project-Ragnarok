/** What this function offers to the others (docs/screen-register.md). */
import type { CompositePart } from 'app/composites/CompositesTabs';
import { P2XRules } from './P2XRules';
import { P2XRunResults } from './P2XRunResults';

export const compositeParts: readonly CompositePart[] = [{ order: 30, part: 'demand', tab: 'demand/p2x/composites', rules: [P2XRules], runResults: [P2XRunResults] }];
