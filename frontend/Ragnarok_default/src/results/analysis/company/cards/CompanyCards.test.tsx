/** The cards of the company results print the server's values: the Unassigned rows, the system total and the transition-risk summary. */
import React from 'react';
import { renderToStaticMarkup as toMarkup } from 'react-dom/server';
import { describe, expect, jest, test } from '@jest/globals';
import type { CompanyBreakdownResult, CompanyStatementResult } from 'app/types';
import { CompanyBreakdownCard } from './CompanyBreakdownCard';
import { CompanyStatementCard } from './CompanyStatementCard';
import { TransitionRiskCard } from './TransitionRiskCard';

const mockAsyncState: { current: { data: unknown; loading: boolean; error: string | null } } = {
  current: { data: null, loading: false, error: null },
};
jest.mock('app/hooks/useAsync', () => ({ useAsync: () => mockAsyncState.current }));
// echarts ships ESM that jest does not transform; the bar chart is irrelevant here.
jest.mock('app/charts/echarts/useEChart', () => ({ useEChart: () => ({ current: null }) }));
const respond = (data: unknown): void => { mockAsyncState.current = { data, loading: false, error: null }; };

describe('transition risk', () => {
  test('transition risk prints the server summary and every company row', () => {
    respond({
      baseYear: 2030, strandedThreshold: 0, currency: '$',
      trajectory: [{ year: 2030, price: 50 }, { year: 2031, price: 100 }],
      companies: [
        { company: 'Acme', baseNetMargin: 350, emissionsTonnes: 2, strandedYear: 2031, marginErosion: 400,
          byYear: [{ year: 2030, price: 50, carbonCost: 100, netMargin: 350, stranded: false }, { year: 2031, price: 100, carbonCost: 200, netMargin: -50, stranded: true }] },
      ],
      summary: { companyCount: 1, strandedCount: 1, earliestStrandedYear: 2031, totalMarginAtRisk: 400 },
    });
    const statement = { currency: '$', carbonPrice: 50, companies: [] } as unknown as CompanyStatementResult;
    expect(toMarkup(<TransitionRiskCard data={statement} runName="r" />)).toContain('Not given: horizon, base year');
    localStorage.setItem('ui:card:transition-risk:default:params', JSON.stringify({ years: 2, baseYear: 2030 }));
    const html = toMarkup(<TransitionRiskCard data={statement} runName="r" />);
    expect(html).toContain('1 / 1');
    expect(html).toContain('2031');
    expect(html).toContain('$400');
    expect(html).toContain('Acme');
  });
});

describe('company views show unassigned emissions', () => {
  test('breakdown: Unassigned row and a system total = owners + unassigned (kt)', () => {
    const data = {
      ownerColumn: 'owner', currency: '$', untaggedCount: 2, unassignedEmissionsTonnes: 3000,
      companies: [{ company: 'A', capacityMW: 10, energyMWh: 1000, revenue: null, emissionsTonnes: 7000, generatorCount: 1, storageCount: 0 }],
    } as CompanyBreakdownResult;
    const html = toMarkup(<CompanyBreakdownCard data={data} systemEmissionsTonnes={10000} />);
    expect(html).toContain('Unassigned');
    expect(html).toContain('System total');
    expect(html).toContain('>10<'); // the server's 10,000 t system total, printed in kt
  });
  test('statement: unassigned and system emissions rows', () => {
    const zero = { revenue: 0, energyMWh: 0, carbonCost: 0, fuelVomCost: 0, variableCost: 0, grossMargin: 0, capexAnnual: 0, ebit: 0, interest: 0, netMargin: 0 };
    const data = {
      ownerColumn: 'owner', currency: '$', carbonPrice: 50, unassignedEmissionsTonnes: 250,
      companies: [{ company: 'A', ...zero, emissionsTonnes: 750 }],
      totals: { ...zero, emissionsTonnes: 750 },
    } as CompanyStatementResult;
    const html = toMarkup(<CompanyStatementCard data={data} systemEmissionsTonnes={1000} />);
    expect(html).toContain('Unassigned emissions');
    expect(html).toContain('System emissions');
    expect(html).toContain('1,000');
  });
});
