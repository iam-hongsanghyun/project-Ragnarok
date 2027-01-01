/** The price of a merchant study is the user's choice: nothing is chosen until they do. */
import React from 'react';
import { afterEach, expect, it, jest } from '@jest/globals';
import type { PowerFlowConfig, StochasticConfig } from 'app/types';
import { button, click, mount, type Mounted } from 'app/testing/dom';
import { defaultBlock } from 'app/run_settings/logic/blocks';
import { defaultMerchantConfig } from 'results/analysis/bidding/logic/settings';
import { MerchantSection } from './Merchant';

let mounted: Mounted | null = null;
afterEach(async () => { await mounted?.unmount(); mounted = null; });

it('shows the price signal as needed and empty, and takes the choice', async () => {
  const change = jest.fn();
  mounted = await mount(
    <MerchantSection
      merchantConfig={{ ...defaultMerchantConfig(), enabled: true, owner: 'me' }}
      onMerchantConfigChange={change}
      merchantOwners={['me']}
      ownerColumn="owner"
      stochasticConfig={{ enabled: false } as StochasticConfig}
      powerFlowConfig={{ enabled: false } as PowerFlowConfig}
      contingencyConfig={defaultBlock('contingencyConfig')}
    />,
  );
  const lmp = button(mounted.container, 'System price (LMP)');
  const fixed = button(mounted.container, 'Fixed price');
  expect([lmp, fixed].every((b) => b?.className.includes('tb-btn--muted'))).toBe(true);
  expect(mounted.container.textContent).toContain('Needed: choose where the price comes from.');
  await click(lmp);
  expect(change).toHaveBeenCalledWith(expect.objectContaining({ priceSource: 'lmp' }));
});
