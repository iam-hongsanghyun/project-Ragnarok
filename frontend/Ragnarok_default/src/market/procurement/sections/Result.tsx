/** The plan of the shown run. The same card is in Results → Analytics. */
import React from 'react';
import type { ProcurementConfig, ProcurementPlanResult } from 'app/types';
import { ProcurementCard } from '../cards/ProcurementCard';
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
      <Header title="Result">What the shown run signs, what it costs line by line, and the own equipment it uses.</Header>
      {procurementResult ? <ProcurementCard data={procurementResult} currencySymbol={currencySymbol} /> : (
        <>
          <p className="sg-setting-hint">
            {procurementConfig.enabled ? 'The shown run did not solve a site. Start a run, or open one from Results → History.' : 'A run solves the whole model at present. Choose "The site" on the page Site, then start a run.'}
          </p>
          {!procurementConfig.enabled && <div className="forge-actions"><button type="button" className="tb-btn" onClick={() => onNavigate('procurementSite')}>Open Site</button></div>}
        </>
      )}
    </section>
  );
}
