/** What a place asks of every function at once: `allOf(<kind>)` gives what the functions export under that name in their `offers.ts`. */
import type { ExpansionPlace } from 'app/expansion/places';
import type { MarketCard } from 'app/market_cards/cards';
import type { RunBlock } from 'app/run_settings/logic/blocks';
import type { ModelSetting } from 'app/run_settings/logic/modelSettings';
import type { ResultCard } from 'app/runs/resultCards';

export interface Kinds {
  /** Cards with a result of a run: the dashboard. */
  resultCards: ResultCard;
  /** Cards of the actor market: the page of the stages. */
  marketCards: MarketCard;
  /** Where the expansion of a part is: buttons that lead there. */
  expansionPlaces: ExpansionPlace;
  /** Settings of a run: scenarios, the payload, the live settings. */
  runBlocks: RunBlock;
  /** Settings that a model carries in a sheet of its own. */
  modelSettings: ModelSetting;
}
