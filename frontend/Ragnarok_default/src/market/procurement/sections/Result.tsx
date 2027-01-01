/** The plan of the shown run. The same card is in Results → Analytics. */
import React from 'react';
import type { ProcurementConfig, ProcurementPlanResult } from 'app/types';
import { SectionTab, SectionTabs } from 'app/components/primitives';
import { ProcurementCard } from '../cards/ProcurementCard';
import { RiskCard } from '../cards/RiskCard';
import { Comparison } from './Comparison';
import { Header } from './Parts';

interface Props {
  procurementResult: ProcurementPlanResult | null;
  procurementConfig: ProcurementConfig;
  currencySymbol: string;
  onNavigate: (section: string) => void;
}

export function ResultSection({ procurementResult, procurementConfig, currencySymbol, onNavigate }: Props) {
  return (
    <section className="constraints-workspace-section" data-tour="procurement-result">
      <Header title="Result">What the shown run signs, what it costs line by line, and the own equipment it uses. Several runs are put side by side under Comparison.</Header>
      <SectionTabs id="procurementResult" label="Result">
        <SectionTab id="plan" label="Plan">
          {procurementResult ? <ProcurementCard data={procurementResult} currencySymbol={currencySymbol} withRisk={false} /> : (
            <>
              <p className="sg-setting-hint">
                {procurementConfig.enabled ? 'The shown run did not solve a site. Start a run, or open one from Results → History.' : 'A run solves the whole model at present. Choose "The site" on the page Site, then start a run.'}
              </p>
              {!procurementConfig.enabled && <div className="forge-actions"><button type="button" className="tb-btn" onClick={() => onNavigate('procurementSite')}>Open Site</button></div>}
            </>
          )}
        </SectionTab>
        {procurementResult && (
          <SectionTab id="risk" label="Risk">
            {procurementResult.risk ? <RiskCard risk={procurementResult.risk} currencySymbol={currencySymbol} /> : <p className="sg-setting-hint">This run did not look at risk. Enter it on the page Risk.</p>}
          </SectionTab>
        )}
        <SectionTab id="compare" label="Comparison"><Comparison /></SectionTab>
      </SectionTabs>
    </section>
  );
}
