/** The expansion card renders the server's P28 columns rather than recomputing them. */
import React from 'react';
import { renderToStaticMarkup as staticMarkup } from 'react-dom/server';
import { describe, test, expect, jest } from '@jest/globals';
import type { ExpansionAsset } from 'app/types';
import { CapacityExpansionCard } from './CapacityExpansionCard';

const toMarkup = (el: React.ReactElement): string => staticMarkup(el);

// echarts ships ESM that jest does not transform; the bar chart is irrelevant here.
jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));

describe('expansion card reads server values', () => {
  test('expansion table adds the n.statistics columns only when present', () => {
    const base = { name: 'g', component: 'Generator', carrier: 'gas', bus: 'b', p_nom_mw: 0, p_nom_opt_mw: 5, delta_mw: 5, capital_cost: 1, capex_annual: 100 } as ExpansionAsset;
    expect(toMarkup(<CapacityExpansionCard currencySymbol="$" assets={[base]} />)).not.toContain('Expanded CAPEX');
    const html = toMarkup(
      <CapacityExpansionCard currencySymbol="$" assets={[{ ...base, capex_expanded: 60, capex_installed: 40, overnight_total: 900, fom_total: 7 }]} />,
    );
    for (const label of ['of which new build', 'of which already built (sunk)', 'Overnight cost', 'Fixed O&amp;M']) expect(html).toContain(label);
    expect(html).toContain('$900');
  });
});
