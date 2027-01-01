/** Where the expansion of each part is, for buttons on other screens that lead there. Each part states its own as `expansionPlaces` in its `offers.ts`. */
import { allOf } from 'app/register/register';
import { FUNCTIONS, functionLabel } from 'app/shell/tabs/registry';
import type { FunctionId } from 'app/shell/tabs/types';

export interface ExpansionPlace {
  fn: FunctionId;
  /** The item of the function. */
  item: string;
  order: number;
  /** It shows the limits on new capacity of the actor market. */
  marketLimits?: boolean;
}

/** The places in order, with the name the menus give them. */
export const expansionPlaces = (): (ExpansionPlace & { label: string })[] => allOf('expansionPlaces')
  .sort((a, b) => a.order - b.order)
  .flatMap((p) => FUNCTIONS.filter((f) => f.id === p.fn).map((f) => ({ ...p, label: functionLabel(f) })));
