/** Written by scripts/generate-register.mjs from the folders. Do not edit it. */
import type { FunctionMenu } from 'app/shell/tabs/types';
import { menu as m0 } from 'component/composites/menu';
import { menu as m1 } from 'component/demand/ev/menu';
import { menu as m2 } from 'component/demand/flexible/menu';
import { menu as m3 } from 'component/demand/forecast/menu';
import { menu as m4 } from 'component/demand/p2x/menu';
import { menu as m5 } from 'component/generation/expansion/menu';
import { menu as m6 } from 'component/generation/outages/menu';
import { menu as m7 } from 'component/generation/plants/menu';
import { menu as m8 } from 'component/generation/retirement/menu';
import { menu as m9 } from 'component/network/expansion/menu';
import { menu as m10 } from 'component/network/line_rating/menu';
import { menu as m11 } from 'component/network/outages/menu';
import { menu as m12 } from 'component/network/reduction/menu';
import { menu as m13 } from 'component/network/security/menu';
import { menu as m14 } from 'component/renewables/expansion/menu';
import { menu as m15 } from 'component/renewables/outages/menu';
import { menu as m16 } from 'component/renewables/retirement/menu';
import { menu as m17 } from 'component/renewables/siting/menu';
import { menu as m18 } from 'component/storage/expansion/menu';
import { menu as m19 } from 'component/storage/outages/menu';
import { menu as m20 } from 'component/storage/plants/menu';
import { menu as m21 } from 'component/storage/retirement/menu';
import { menu as m22 } from 'file/files/menu';
import { menu as m23 } from 'file/log/menu';
import { menu as m24 } from 'market/market/capacity/menu';
import { menu as m25 } from 'market/market/companies/menu';
import { menu as m26 } from 'market/market/contracts/menu';
import { menu as m27 } from 'market/market/day_ahead/menu';
import { menu as m28 } from 'market/market/fuel/menu';
import { menu as m29 } from 'market/market/reserves/menu';
import { menu as m30 } from 'market/market/rules/menu';
import { menu as m31 } from 'market/policy/carbon/menu';
import { menu as m32 } from 'market/policy/constraints/menu';
import { menu as m33 } from 'market/policy/limits/menu';
import { menu as m34 } from 'market/policy/support/menu';
import { menu as m35 } from 'market/procurement/menu';
import { menu as m36 } from 'model/build/menu';
import { menu as m37 } from 'model/check/menu';
import { menu as m38 } from 'model/editor/menu';
import { menu as m39 } from 'model/time/menu';
import { menu as m40 } from 'plugins/menu';
import { menu as m41 } from 'results/analysis/bidding/menu';
import { menu as m42 } from 'results/analysis/climate_risk/menu';
import { menu as m43 } from 'results/analysis/company/menu';
import { menu as m44 } from 'results/analysis/contracts/menu';
import { menu as m45 } from 'results/analysis/prices/menu';
import { menu as m46 } from 'results/analysis/reliability/menu';
import { menu as m47 } from 'results/results/analytics/menu';
import { menu as m48 } from 'results/results/history/menu';
import { menu as m49 } from 'results/results/reporting/menu';
import { menu as m50 } from 'run/flow/menu';
import { menu as m51 } from 'run/queue/menu';
import { menu as m52 } from 'run/scenarios/menu';
import { menu as m53 } from 'settings/menu';
import { menu as m54 } from 'structure/horizon/menu';
import { menu as m55 } from 'structure/stages/menu';
import { menu as m56 } from 'tools/data/menu';
import { menu as m57 } from 'tools/forge/menu';
import { menu as m58 } from 'tools/master/menu';
import { menu as m59 } from 'training/menu';
import * as ev from 'component/demand/ev/offers';
import * as flexible from 'component/demand/flexible/offers';
import * as p2x from 'component/demand/p2x/offers';
import * as expansion_generation from 'component/generation/expansion/offers';
import * as outages_generation from 'component/generation/outages/offers';
import * as plants_generation from 'component/generation/plants/offers';
import * as expansion_network from 'component/network/expansion/offers';
import * as line_rating from 'component/network/line_rating/offers';
import * as reduction from 'component/network/reduction/offers';
import * as security from 'component/network/security/offers';
import * as expansion_renewables from 'component/renewables/expansion/offers';
import * as expansion_storage from 'component/storage/expansion/offers';
import * as plants_storage from 'component/storage/plants/offers';
import * as files from 'file/files/offers';
import * as capacity from 'market/market/capacity/offers';
import * as companies from 'market/market/companies/offers';
import * as contracts_market from 'market/market/contracts/offers';
import * as day_ahead from 'market/market/day_ahead/offers';
import * as fuel from 'market/market/fuel/offers';
import * as reserves from 'market/market/reserves/offers';
import * as rules from 'market/market/rules/offers';
import * as carbon from 'market/policy/carbon/offers';
import * as constraints from 'market/policy/constraints/offers';
import * as limits from 'market/policy/limits/offers';
import * as support from 'market/policy/support/offers';
import * as procurement from 'market/procurement/offers';
import * as build from 'model/build/offers';
import * as check from 'model/check/offers';
import * as editor from 'model/editor/offers';
import * as time from 'model/time/offers';
import * as plugins from 'plugins/offers';
import * as bidding from 'results/analysis/bidding/offers';
import * as company from 'results/analysis/company/offers';
import * as contracts_analysis from 'results/analysis/contracts/offers';
import * as prices from 'results/analysis/prices/offers';
import * as reliability from 'results/analysis/reliability/offers';
import * as analytics from 'results/results/analytics/offers';
import * as history from 'results/results/history/offers';
import * as flow from 'run/flow/offers';
import * as queue from 'run/queue/offers';
import * as horizon from 'structure/horizon/offers';
import * as stages from 'structure/stages/offers';
import * as data from 'tools/data/offers';
import * as forge from 'tools/forge/offers';
import * as master from 'tools/master/offers';
import * as training from 'training/offers';

/** The menu entry of every function, by folder; `app/shell/tabs/registry.ts` puts them in the order of the menus. */
export const MENUS: readonly FunctionMenu[] = [m0, m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11, m12, m13, m14, m15, m16, m17, m18, m19, m20, m21, m22, m23, m24, m25, m26, m27, m28, m29, m30, m31, m32, m33, m34, m35, m36, m37, m38, m39, m40, m41, m42, m43, m44, m45, m46, m47, m48, m49, m50, m51, m52, m53, m54, m55, m56, m57, m58, m59];

/** What each function offers, by its name in the table. */
export const OFFERS = {
  ev,
  flexible,
  p2x,
  expansion_generation,
  outages_generation,
  plants_generation,
  expansion_network,
  line_rating,
  reduction,
  security,
  expansion_renewables,
  expansion_storage,
  plants_storage,
  files,
  capacity,
  companies,
  contracts_market,
  day_ahead,
  fuel,
  reserves,
  rules,
  carbon,
  constraints,
  limits,
  support,
  procurement,
  build,
  check,
  editor,
  time,
  plugins,
  bidding,
  company,
  contracts_analysis,
  prices,
  reliability,
  analytics,
  history,
  flow,
  queue,
  horizon,
  stages,
  data,
  forge,
  master,
  training,
};
