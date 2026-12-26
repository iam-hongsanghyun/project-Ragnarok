import React from 'react';
import { afterEach, describe, expect, jest, test } from '@jest/globals';
import { button, click, mount, setValue, settle, stubFetch } from 'app/testing/dom';
import { WelcomeView } from 'file/files/WelcomeView';
import { GuidedModelWizard, type WizardBuildResult } from './GuidedModelWizard';
import {
  applyQuestionPreset,
  buildWizardRunPlan,
  computeWizardProvenance,
  defaultWizardState,
  toggleWizardTechnology,
  validateWizardStep,
} from './logic/guidedWizardLogic';

describe('guidedWizardLogic (pure logic)', () => {
  test('defaultWizardState starts with every field marked wizard-default', () => {
    const state = defaultWizardState();
    expect(state.iso3).toBe('KOR');
    expect(state.year).toBe(2024);
    expect(state.question).toBe('dispatch');
    expect(state.horizon).toBe('week');
    expect(state.snapshotWeight).toBe(1);

    const provenance = computeWizardProvenance(state);
    expect(provenance.length).toBeGreaterThanOrEqual(10);
    expect(provenance.every((entry) => entry.source === 'wizard-default')).toBe(true);
  });

  test('applyQuestionPreset updates horizon and policy defaults while keeping region & year', () => {
    const customRegion = { ...defaultWizardState(), iso3: 'DEU', year: 2025 };

    const decarb = applyQuestionPreset(customRegion, 'decarbonisation');
    expect(decarb.iso3).toBe('DEU');
    expect(decarb.year).toBe(2025);
    expect(decarb.horizon).toBe('year');
    expect(decarb.snapshotWeight).toBe(4);
    expect(decarb.carbonPrice).toBe(100);
    expect(decarb.co2CapEnabled).toBe(true);
    expect(decarb.co2CapValue).toBeCloseTo(0.2);

    const expansion = applyQuestionPreset(customRegion, 'expansion');
    expect(expansion.horizon).toBe('month');
    expect(expansion.snapshotWeight).toBe(3);
    expect(expansion.renewableFloorEnabled).toBe(true);
    expect(expansion.renewableFloorPct).toBe(40);

    const storage = applyQuestionPreset(customRegion, 'storage');
    expect(storage.horizon).toBe('week');
    expect(storage.snapshotWeight).toBe(1);
    expect(storage.technologies).toContain('battery');
  });

  test('computeWizardProvenance distinguishes wizard-default from user-edited fields', () => {
    const base = applyQuestionPreset(defaultWizardState(), 'decarbonisation');
    const edited = {
      ...toggleWizardTechnology(base, 'transmission'),
      carbonPrice: 145,
      iso3: 'AUS',
    };

    const byKey = Object.fromEntries(
      computeWizardProvenance(edited).map((entry) => [entry.key, entry.source]),
    );
    expect(byKey.iso3).toBe('user-edited');
    expect(byKey.question).toBe('user-edited');
    expect(byKey.carbonPrice).toBe('user-edited');
    expect(byKey.technologies).toBe('user-edited');
    // Unchanged decarbonisation preset defaults stay wizard-default
    expect(byKey.year).toBe('wizard-default');
    expect(byKey.horizon).toBe('wizard-default');
    expect(byKey.discountRatePct).toBe('wizard-default');
    expect(byKey.co2Cap).toBe('wizard-default');
  });

  test('buildWizardRunPlan selects starter-pack when matched and location-model otherwise', () => {
    const packs = [{ iso3: 'KOR', year: 2024, label: 'Korea 2024 pack' }];
    const base = defaultWizardState();

    const packPlan = buildWizardRunPlan(base, packs);
    expect(packPlan.sourceKind).toBe('starter-pack');
    expect(packPlan.apiPath).toBe('/api/import/starter-packs/KOR/2024/build');
    expect(packPlan.payload).toEqual({ secrets: {} });
    expect(packPlan.runControlsPatch.snapshotEnd).toBe(168);
    expect(packPlan.runControlsPatch.snapshotWeight).toBe(1);
    expect(packPlan.runControlsPatch.discountRate).toBeCloseTo(0.07);
    expect(packPlan.runControlsPatch.constraints).toEqual([]);
    expect(packPlan.summaryChips.length).toBeGreaterThanOrEqual(4);

    const pathwayState = applyQuestionPreset({ ...base, iso3: 'AUS', year: 2024 }, 'pathway');
    const locPlan = buildWizardRunPlan(pathwayState, packs);
    expect(locPlan.sourceKind).toBe('location-model');
    expect(locPlan.apiPath).toBe('/api/import/location-model/AUS');
    expect(locPlan.runControlsPatch.pathwayConfig.enabled).toBe(true);
    expect(locPlan.runControlsPatch.pathwayConfig.planningMode).toBe('pathway');
    expect(locPlan.runControlsPatch.pathwayConfig.periods.map((p) => p.period)).toEqual([2025, 2030, 2040]);
    expect(locPlan.runControlsPatch.constraints).toEqual([
      expect.objectContaining({ metric: 'co2_cap', value: 0.15, unit: 'tCO₂/MWh', enabled: true }),
    ]);
  });

  test('validateWizardStep guards invalid region, empty generation scope, and bad policy inputs', () => {
    const base = defaultWizardState();
    expect(validateWizardStep(0, { ...base, iso3: 'K' })).toMatch(/ISO3/i);
    expect(validateWizardStep(0, { ...base, year: 1999 })).toMatch(/year/i);
    expect(validateWizardStep(3, { ...base, technologies: ['battery', 'transmission'] })).toMatch(/generation/i);
    expect(validateWizardStep(4, { ...base, carbonPrice: -10 })).toMatch(/Carbon price/i);
    expect(validateWizardStep(0, base)).toBeNull();
  });
});

describe('GuidedModelWizard UI', () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  test('steps 1..6, flags customized fields as User edited, builds location model, and invokes onComplete', async () => {
    const calls = stubFetch((url) => {
      if (url.endsWith('/api/import/starter-packs')) {
        return { json: { packs: [{ iso3: 'KOR', year: 2024, label: 'Korea 2024', description: '', slots: [] }] } };
      }
      if (url.endsWith('/api/import/location-model/AUS')) {
        return {
          json: {
            iso3: 'AUS',
            label: 'Australia open model',
            dataset_ids: ['osm_network', 'wri_gppd'],
            country_iso: 'AUS',
            fragment: { sheets: { buses: [{ name: 'AUS_0' }], snapshots: [{ snapshot: '2024-01-01 00:00' }] } },
          },
        };
      }
      return { status: 404, json: { detail: `Unexpected ${url}` } };
    });

    const completed: WizardBuildResult[] = [];
    const mounted = await mount(
      <GuidedModelWizard onComplete={(res) => { completed.push(res); }} />,
    );
    await settle();

    // Step 1: pick AUS (no starter pack -> location-model)
    expect(mounted.container.textContent).toContain('Step 1 of 6: Region & Year');
    await click(button(mounted.container, /AUS/));
    await click(button(mounted.container, 'Next'));

    // Step 2: pick Decarbonisation / CO₂ cap
    expect(mounted.container.textContent).toContain('Step 2 of 6: Modelling Question');
    await click(button(mounted.container, /Decarbonisation/));
    await click(button(mounted.container, 'Next'));

    // Step 3: Time Horizon & Resolution (verify preset 8760h / 4h)
    expect(mounted.container.textContent).toContain('Step 3 of 6: Time Horizon & Resolution');
    await click(button(mounted.container, 'Next'));

    // Step 4: Scope & Technology Focus
    expect(mounted.container.textContent).toContain('Step 4 of 6: Scope & Technology Focus');
    await click(button(mounted.container, 'Next'));

    // Step 5: Policy & Economics Defaults — customize carbon price to 135
    expect(mounted.container.textContent).toContain('Step 5 of 6: Policy & Economics Defaults');
    const carbonInput = mounted.container.querySelector('#wizard-carbon-price') as HTMLInputElement;
    await setValue(carbonInput, '135');
    await click(button(mounted.container, 'Next'));

    // Step 6: Review & Provenance Summary
    expect(mounted.container.textContent).toContain('Step 6 of 6: Review & Provenance Summary');
    const carbonRow = mounted.container.querySelector('tr[data-field="carbonPrice"]');
    expect(carbonRow?.getAttribute('data-provenance')).toBe('user-edited');
    expect(carbonRow?.textContent).toContain('User edited');
    expect(carbonRow?.textContent).toContain('$135/tCO₂');

    const discountRow = mounted.container.querySelector('tr[data-field="discountRatePct"]');
    expect(discountRow?.getAttribute('data-provenance')).toBe('wizard-default');
    expect(discountRow?.textContent).toContain('Wizard default');

    // Click Build Runnable Model
    await click(button(mounted.container, 'Build Runnable Model'));

    const buildCall = calls.find((c) => c.url.includes('/api/import/location-model/AUS'));
    expect(buildCall).toBeDefined();
    expect(buildCall?.body).toEqual({ secrets: {} });
    expect(completed).toHaveLength(1);
    expect(completed[0].build.iso3).toBe('AUS');
    expect(completed[0].plan.runControlsPatch.carbonPrice).toBe(135);
    expect(completed[0].plan.runControlsPatch.constraints[0].metric).toBe('co2_cap');

    await mounted.unmount();
  });

  test('calls starter-pack build endpoint when region + year match an available starter pack', async () => {
    const calls = stubFetch((url) => {
      if (url.endsWith('/api/import/starter-packs/KOR/2024/build')) {
        return {
          json: {
            iso3: 'KOR',
            year: 2024,
            label: 'Korea 2024 starter pack',
            dataset_ids: ['kr_pack'],
            country_iso: 'KOR',
            fragment: { sheets: { buses: [{ name: 'KR_0' }] } },
          },
        };
      }
      return { status: 404, json: { detail: 'not found' } };
    });

    const completed: WizardBuildResult[] = [];
    const mounted = await mount(
      <GuidedModelWizard
        initialPacks={[{ iso3: 'KOR', year: 2024, label: 'Korea 2024 starter pack', description: '', slots: [] }]}
        onComplete={(res) => { completed.push(res); }}
      />,
    );

    // Jump straight to step 6 via progress rail
    await click(button(mounted.container, /Review/));
    expect(mounted.container.textContent).toContain('POST /api/import/starter-packs/KOR/2024/build');

    await click(button(mounted.container, 'Build Runnable Model'));
    expect(calls.some((c) => c.url.endsWith('/api/import/starter-packs/KOR/2024/build'))).toBe(true);
    expect(completed).toHaveLength(1);
    expect(completed[0].plan.sourceKind).toBe('starter-pack');

    await mounted.unmount();
  });

  test('shows graceful inline error when backend build fails', async () => {
    stubFetch(() => ({ status: 502, json: { detail: 'upstream OSM timeout' } }));
    const onComplete = jest.fn<(result: WizardBuildResult) => void>();

    const mounted = await mount(
      <GuidedModelWizard initialPacks={[]} onComplete={onComplete} />,
    );

    await click(button(mounted.container, /Review/));
    await click(button(mounted.container, 'Build Runnable Model'));

    const alert = mounted.container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('502');
    expect(alert?.textContent).toContain('upstream OSM timeout');
    expect(onComplete).not.toHaveBeenCalled();

    await mounted.unmount();
  });

  test('WelcomeView exposes Guided Model Wizard entry without breaking existing buttons or data-tour hooks', async () => {
    stubFetch(() => ({ json: { packs: [] } }));
    const mounted = await mount(
      <WelcomeView
        onNavigate={() => undefined}
        onStartScratch={() => undefined}
        onLoadExample={() => undefined}
        onLoadStarterPack={() => undefined}
        onCompleteWizard={() => undefined}
      />,
    );

    expect(mounted.container.querySelector('[data-tour="start-example"]')).not.toBeNull();
    expect(mounted.container.querySelector('[data-tour="start-scratch"]')).not.toBeNull();
    expect(button(mounted.container, /Start from scratch/)).not.toBeNull();
    expect(button(mounted.container, /Start with an example/)).not.toBeNull();
    expect(button(mounted.container, /Start with a country pack/)).not.toBeNull();

    const wizardBtn = button(mounted.container, /Guided Model Wizard/);
    expect(wizardBtn).not.toBeNull();
    await click(wizardBtn);

    expect(mounted.container.querySelector('[data-testid="guided-model-wizard"]')).not.toBeNull();

    await mounted.unmount();
  });
});
