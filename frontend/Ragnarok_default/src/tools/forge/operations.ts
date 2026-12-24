/** The tools of the Forge: their names, and the function of the menu that shows each of them. */
import type { NetworkTool } from 'network/reduction/NetworkToolsView';

/** The tools this view shows itself; every other one is shown by `NetworkToolsView`. */
export const OWN_TOOLS = ['round', 'adjust', 'costcurve', 'capacityTarget', 'renewable', 'hydroInflow', 'retarget', 'forecast', 'driverForecast', 'evDemand', 'placeholderBounds'] as const;
type OwnTool = (typeof OWN_TOOLS)[number];
export type Operation = OwnTool | NetworkTool;
export const isNetworkTool = (op: Operation): op is NetworkTool => !(OWN_TOOLS as readonly string[]).includes(op);
type OpGroup = 'Numeric' | 'Economics' | 'Geospatial' | 'Topology' | 'Temporal';

/** Catalog of Forge tools, grouped. Add a new tool by adding an entry here
 *  (and its panel + findings wiring) — the rail renders groups from this, without the tools in `MOVED_TOOLS`. */
export const OPERATIONS: Array<{ id: Operation; label: string; group: OpGroup }> = [
  { id: 'round', label: 'Round / Ceil / Floor', group: 'Numeric' },
  { id: 'adjust', label: 'Adjust values', group: 'Numeric' },
  { id: 'placeholderBounds', label: 'Clean placeholder bounds', group: 'Numeric' },
  { id: 'costcurve', label: 'Marginal cost curve', group: 'Economics' },
  { id: 'snap', label: 'Snap to nearest bus', group: 'Geospatial' },
  { id: 'renewable', label: 'Attach renewable profiles', group: 'Geospatial' },
  { id: 'hydroInflow', label: 'Attach hydro inflow', group: 'Geospatial' },
  { id: 'cluster', label: 'Reduce / cluster network', group: 'Topology' },
  { id: 'capacityTarget', label: 'Set carrier capacity target', group: 'Topology' },
  { id: 'seasonalRating', label: 'Seasonal line ratings', group: 'Topology' },
  { id: 'sliceNetwork', label: 'Slice window / buses', group: 'Topology' },
  { id: 'mergeNetwork', label: 'Merge another network', group: 'Topology' },
  { id: 'retarget', label: 'Retarget snapshot window', group: 'Temporal' },
  { id: 'temporalCluster', label: 'Temporal clustering', group: 'Temporal' },
  { id: 'writeSample', label: 'Write sample', group: 'Temporal' },
  { id: 'forecast', label: 'Forecast to future year', group: 'Temporal' },
  { id: 'driverForecast', label: 'Driver-based demand forecast', group: 'Temporal' },
  { id: 'evDemand', label: 'EV fleet demand', group: 'Temporal' },
];
export const OP_GROUPS: OpGroup[] = ['Numeric', 'Economics', 'Geospatial', 'Topology', 'Temporal'];

/** The tools a part of the power system owns, with the function that shows them. The rest is in Tools, Forge. */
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
} as const satisfies Partial<Record<Operation, string>>;
