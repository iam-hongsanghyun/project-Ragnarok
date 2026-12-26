/** The Forge tools a part of the power system owns, with the function that shows them; the rest is in Tools, Forge. Old links to the
 *  Forge open there (`savedPlace.ts`). A file of its own: Forge reads it while `registry.ts`, which `savedPlace.ts` needs, still loads. */
export const MOVED_TOOLS = {
  snap: 'model/build',
  mergeNetwork: 'model/build',
  costcurve: 'model/editor',
  retarget: 'model/time',
  temporalCluster: 'model/time',
  writeSample: 'model/time',
  placeholderBounds: 'model/check',
  cluster: 'network/reduction',
  sliceNetwork: 'network/reduction',
  seasonalRating: 'network/line_rating',
  renewable: 'renewables/siting',
  hydroInflow: 'storage/plants',
  forecast: 'demand/forecast',
  driverForecast: 'demand/forecast',
  evDemand: 'demand/ev',
} as const;
