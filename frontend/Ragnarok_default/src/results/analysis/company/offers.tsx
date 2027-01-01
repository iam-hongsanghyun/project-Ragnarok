/** What this function offers to the others (docs/screen-register.md). */
import React from 'react';
import { Missing, type ResultCard } from 'app/runs/resultCards';
import { AssetSwapCard } from './cards/AssetSwapCard';
import { CompanyBreakdownCard } from './cards/CompanyBreakdownCard';
import { CompanyComparisonCard } from './cards/CompanyComparisonCard';
import { CompanyFinanceCard } from './cards/CompanyFinanceCard';
import { CompanyStatementCard } from './cards/CompanyStatementCard';
import { EssCard } from './cards/EssCard';
import { TransitionRiskCard } from './cards/TransitionRiskCard';

export const resultCards: readonly ResultCard[] = [
  {
    kind: 'company-breakdown',
    title: 'Company breakdown (per-owner KPIs)',
    totals: true,
    places: { run: { order: 500, shows: (r) => !!r.companies && r.companies.companies.length > 0 } },
    render: (p) => (
      p.results.companies
      ? <CompanyBreakdownCard data={p.results.companies} systemEmissionsTonnes={p.totals?.companies?.systemEmissionsTonnes ?? null} />
      : <Missing>No owner-tagged assets in this run.</Missing>
    ),
  },
  {
    kind: 'company-finance',
    title: 'Company finance (NPV / IRR / payback)',
    totals: true,
    places: { run: { order: 510, shows: (r) => !!r.companyFinance && r.companyFinance.companies.length > 0 } },
    render: (p) => (
      p.results.companyFinance
      ? <CompanyFinanceCard data={p.results.companyFinance} totalNpv={p.totals?.companies?.totalNpv ?? null} />
      : <Missing>No company finance for this run (needs owner tags and an LP run).</Missing>
    ),
  },
  {
    kind: 'company-statement',
    title: 'Company P&L (per-owner annual statement)',
    totals: true,
    places: { run: { order: 520, shows: (r) => !!r.companyStatement && r.companyStatement.companies.length > 0 } },
    render: (p) => (
      p.results.companyStatement
      ? <CompanyStatementCard data={p.results.companyStatement} systemEmissionsTonnes={p.totals?.statement?.systemEmissionsTonnes ?? null} />
      : <Missing>No company P&amp;L for this run (needs owner tags and an LP run).</Missing>
    ),
  },
  {
    kind: 'company-comparison',
    title: 'Company comparison (rank owners side by side)',
    places: { run: { order: 530, shows: (r) => [r.companies, r.companyFinance, r.companyStatement].some((x) => !!x && x.companies.length > 0) } },
    render: (p) => (
      (p.results.companies || p.results.companyFinance || p.results.companyStatement)
      ? <CompanyComparisonCard runName={p.runName} period={p.period} instanceId={p.card.id} />
      : <Missing>No owner-tagged companies to compare.</Missing>
    ),
  },
  {
    kind: 'transition-risk',
    title: 'Transition risk (carbon-price margin erosion)',
    places: { run: { order: 540, shows: (r) => !!r.companyStatement && r.companyStatement.companies.length > 0 } },
    render: (p) => (
      p.results.companyStatement
      ? <TransitionRiskCard data={p.results.companyStatement} runName={p.runName} period={p.period} instanceId={p.card.id} />
      : <Missing>No company P&amp;L for this run (needs owner tags and an LP run).</Missing>
    ),
  },
  {
    kind: 'asset-swap',
    title: 'Asset swap (repowering what-if)',
    places: { run: { order: 420, shows: (r) => !!r.assetSwap } },
    render: (p) => (
      p.results.assetSwap
      ? <AssetSwapCard data={p.results.assetSwap} />
      : <Missing>This run did not include an asset-swap what-if.</Missing>
    ),
  },
  {
    kind: 'ess-business-case',
    title: 'ESS business case (size sweep)',
    places: { run: { order: 430, shows: (r) => !!r.essBusinessCase && r.essBusinessCase.sizes.length > 0 } },
    render: (p) => (
      p.results.essBusinessCase
      ? <EssCard data={p.results.essBusinessCase} />
      : <Missing>This run did not include an ESS business case.</Missing>
    ),
  },
];

export { runBlocks } from './logic/settings';
